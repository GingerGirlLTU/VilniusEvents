"""Собирает события из публичной страницы t.me/s/afishavilnius в events.json.

Ключи Telegram и база данных не нужны. Запускается каждый день через GitHub Actions.
"""
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

CHANNEL = 'afishavilnius'
PAGES = 30          # около 20 постов на странице
DAYS_AHEAD = 14
MIN_EVENTS = 5      # меньше - считаем сбоем и старый файл не трогаем

MONTHS = {m: i + 1 for i, m in enumerate(
    'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split())}
MONTH_RE = '|'.join(MONTHS)
LANG = r'(?:LT|RU|EN|BY|PL|UA|FR|DE|ES|IT|LV|EE)'
DIGEST_LINE = re.compile(
    rf'^\W*({LANG}(?:/{LANG})*)\W*?\s+в\s+(\d{{1,2}}(?::\d\d)?)(?:\s*[-–]\s*(\d{{1,2}}(?::\d\d)?))?\s+(\S.*)$')
DIGEST_HEAD = re.compile(rf'Ивенты на\s*#?(\d{{1,2}})\s*({MONTH_RE})', re.I)
TICKET_HOSTS = ('bilietai.lt', 'kakava.lt', 'paysera.com', 'tiketa.lt', 'ticketmarket', 'eventbrite',
                'teatrobilietai', 'piletilevi', 'ticketshop', 'zalgirioarena', 'fienta.com', 'feverup.com', 'bilietai.organum.lt')
CATEGORIES = [
    ('other', ['подкаст']),
    ('theater', ['спектакл', 'театр', 'пьес']),
    ('concert', ['концерт', 'песнопен', 'мюзикл', 'джаз', 'опер', 'живая музыка', 'оркестр']),
    ('exhibition', ['выставк', 'галере', 'экспозиц']),
    ('club', ['вечеринк', 'дискотек', 'dj', 'party']),
    ('sport', ['йог', 'марафон', 'спорт', 'пробеж', 'забег', 'матч', 'трениров']),
]


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode('utf-8')
        except Exception as e:
            if attempt == 2:
                print(f'Не загрузилось: {url}: {e}')
                return None
            time.sleep(3 * (attempt + 1))


def clean(s):
    # Текст попадает на страницу как HTML, поэтому угловые скобки убираем
    s = re.sub(r'[<>\u200b\ufeff]', '', s)
    return re.sub(r'\s+', ' ', s).strip()


def safe_url(u):
    u = html.unescape(u or '')
    if not u or not re.match(r'https?://', u):
        return None
    return u.replace('"', '%22').replace("'", '%27').replace('<', '%3C').replace('>', '%3E').replace(' ', '%20')


def to_lines(el):
    """[(текст строки, [(текст ссылки, адрес)])]"""
    lines, links, buf = [], [], []

    def flush():
        lines.append((''.join(buf), list(links)))
        buf.clear()
        links.clear()

    def walk(n):
        if isinstance(n, str):
            parts = n.split('\n')
            for i, p in enumerate(parts):
                if i:
                    flush()
                buf.append(p)
        elif n.name == 'br':
            flush()
        else:
            if n.name == 'a' and n.get('href') and not n['href'].startswith('?'):
                links.append((n.get_text(), n['href']))
            for c in n.children:
                walk(c)
            if n.name in ('p', 'h3', 'h4', 'li', 'blockquote'):
                flush()
    walk(el)
    flush()
    return lines


def parse_page(html):
    posts = {}
    for m in BeautifulSoup(html, 'html.parser').select('.tgme_widget_message[data-post]'):
        pid = int(m['data-post'].split('/')[1])
        t = m.select_one('.tgme_widget_message_text.js-message_text')
        d = m.select_one('time[datetime]')
        if t and d:
            posts[pid] = {'lines': to_lines(t), 'posted': date.fromisoformat(d['datetime'][:10])}
        else:
            posts[pid] = None
    return posts


def guess_year(day, month, posted):
    """Год в постах не пишут: берём ближайшую дату, учитывая переход через Новый год."""
    best = None
    for y in (posted.year - 1, posted.year, posted.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        # прошлое до 90 дней допустимо (длинные выставки), дальше - следующий год
        if d >= posted - timedelta(days=90) and best is None:
            best = d
    return best


def norm_time(a, b=None):
    f = lambda t: t if ':' in t else t + ':00'
    p = lambda t: f(t).zfill(5)
    return p(a) + (f'–{p(b)}' if b and p(b) != p(a) else '')


def details(lines, posted):
    text = '\n'.join(l for l, _ in lines)
    out = {'dates': [], 'time': None, 'venue': None, 'address': None,
           'price': None, 'price_text': None, 'lang': None}

    for d, mon in re.findall(rf'#(\d{{1,2}})({MONTH_RE})', text, re.I):
        x = guess_year(int(d), MONTHS[mon.lower()], posted)
        if x and x not in out['dates']:
            out['dates'].append(x)

    # «28, 29 и 30 декабря»: в хэштегах бывает только первый показ
    if out['dates']:
        for days, mon in re.findall(rf'((?:\d{{1,2}}\s*,\s*)*\d{{1,2}}\s+и\s+\d{{1,2}})\s+({MONTH_RE})', text, re.I):
            for d in re.findall(r'\d+', days):
                x = guess_year(int(d), MONTHS[mon.lower()], posted)
                if x and x not in out['dates']:
                    out['dates'].append(x)

    m = re.search(r'⏰\D{0,3}(\d{1,2}:\d\d)(?:\s*[-–]\s*(\d{1,2}:\d\d))?', text)
    if m:
        out['time'] = norm_time(m[1], m[2])

    for l, _ in lines:
        m = re.match(r'\W*(?:Адрес|Где|Место)\s*:\s*(.+)', l)
        if m:
            out['venue'] = clean(m[1]).strip(' ,')
            break
    city = None
    for _, links in lines:
        for _, u in links:
            if 'maps.google' in u and not out['address']:
                q = (parse_qs(urlparse(u).query).get('q') or [''])[0]
                m = re.search(r'(?:LT-)?\d{5}\s+([^\W\d]+)', q)
                city = m[1] if m else None
                parts = [p.strip() for p in q.split(',')]
                keep = []
                for p in parts:
                    if re.match(r'(LT-)?\d{5}', p) or p in ('Lithuania', 'Lietuva', 'Литва', 'Вильнюс', 'Vilnius'):
                        break
                    if p and p not in keep:
                        keep.append(p)
                out['address'] = clean(', '.join(keep)) or None
    # «Arena» -> «Arena Vilnius, Ozo g. 14»; просто «Vilnius» местом не считаем
    v, a = out['venue'], out['address']
    if v and a and not re.search(r'\d', v) and a.lower().startswith(v.lower()):
        out['venue'] = a
    if out['venue'] and out['venue'].lower() in ('vilnius', 'вильнюс', 'vilnius, lithuania'):
        out['venue'] = None
    if out['venue'] and city and city not in ('Vilnius', 'Вильнюс') and city.lower() not in out['venue'].lower():
        out['venue'] += f', {city}'

    rng = r'(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(\d+(?:[.,]\d+)?))?\s*(?:€|евро)'
    m = re.search(r'(?:Цена|Стоимость)[^\d\n]{0,15}' + rng, text, re.I)
    free = re.search(r'бесплатн|вход свободн|свободный вход|nemokam', text, re.I)
    if not m and not free:
        m = re.search(rng, text, re.I)
    if m:
        out['price'] = float(m[1].replace(',', '.'))
        out['price'] = int(out['price']) if out['price'].is_integer() else out['price']
        out['price_text'] = f'{m[1]}–{m[2]} €' if m[2] else f'{m[1]} €'
        if out['price'] == 0 and m[2]:
            out['price'] = None
    elif free:
        out['price'] = 0

    m = re.search(rf'На\s+({LANG})\b', text)
    out['lang'] = m[1] if m else None

    urls = [safe_url(u) for _, ls in lines for _, u in ls]
    urls = [u for u in urls if u]
    out['ticket'] = next((u for u in urls if any(h in (urlparse(u).hostname or '') for h in TICKET_HOSTS)
                          and len(urlparse(u).path) > 1), None)
    out['info'] = next((u for u in urls if 'facebook.com/events/' in u), None)
    return out


def short_title(lines):
    text = next((clean(l) for l, _ in lines if clean(l)), '')
    s = re.split(r'(?<=[^\d\s]{3})[.!?:](?:\s|$)', text)[0].strip()
    if len(s) > 110:
        s = s[:110].rsplit(' ', 1)[0].rstrip(' ,–-') + '…'
    return s


def category(t):
    t = t.lower()
    return next((c for c, ks in CATEGORIES if any(k in t for k in ks)), 'other')


def link_key(u):
    m = re.match(rf'https?://t\.me/(?:s/)?{CHANNEL}/(\d+)', u or '')
    if m:
        return int(m[1])
    m = re.match(r'https?://telegra\.ph/([^/?#]+)', u or '')
    return m[1] if m else None


def load_telegraph(slug):
    raw = get(f'https://api.telegra.ph/getPage/{slug}?return_content=true')
    if not raw:
        return None
    data = json.loads(raw)
    if not data.get('ok'):
        return None
    soup = BeautifulSoup('<div></div>', 'html.parser')

    def build(n):
        if isinstance(n, str):
            return soup.new_string(n)
        t = soup.new_tag(n['tag'], attrs=n.get('attrs') or {})
        for c in n.get('children', []):
            t.append(build(c))
        return t
    for n in data['result'].get('content', []):
        soup.div.append(build(n))
    return to_lines(soup.div)


def collect(today):
    posts, before = {}, ''
    for _ in range(PAGES):
        page_html = get(f'https://t.me/s/{CHANNEL}{before}')
        page = parse_page(page_html) if page_html else {}
        if not page:
            break
        posts.update(page)
        before = f'?before={min(page)}'
        time.sleep(0.5)
    print(f'Постов: {len(posts)}')

    last = today + timedelta(days=DAYS_AHEAD)
    digest, titles, digest_ids = [], {}, set()
    for pid in sorted(posts):
        p = posts[pid]
        if not p:
            continue
        head = next((DIGEST_HEAD.search(l) for l, _ in p['lines'] if DIGEST_HEAD.search(l)), None)
        if not head:
            continue
        digest_ids.add(pid)
        day = guess_year(int(head[1]), MONTHS[head[2].lower()], p['posted'])
        for l, links in p['lines']:
            m = DIGEST_LINE.match(l.strip())
            if not m:
                if re.match(rf'^\W*{LANG}\b', l.strip()):
                    print(f'Строка не распознана: {l[:80]}')
                continue
            key = next((k for k in (link_key(u) for _, u in links) if k), None)
            title = clean(m[4])
            if key:
                titles[key] = title
            if today <= day <= last:
                digest.append({'key': key, 'date': day, 'time': norm_time(m[2], m[3]), 'title': title,
                               'lang': m[1].split('/')[0]})

    info = {}

    def lookup(key):
        if key in info:
            return info[key]
        lines, posted = None, today
        if isinstance(key, int):
            if key not in posts:
                page_html = get(f'https://t.me/s/{CHANNEL}?before={key + 1}')
                posts.update({k: v for k, v in (parse_page(page_html) if page_html else {}).items() if k not in posts})
            if posts.get(key):
                lines, posted = posts[key]['lines'], posts[key]['posted']
        elif key:
            lines = load_telegraph(key)
        info[key] = details(lines, posted) if lines else {}
        return info[key]

    rows, seen = [], set()

    def add(key, day, tm, title, lang, d):
        source = f'https://t.me/{CHANNEL}/{key}' if isinstance(key, int) else (f'https://telegra.ph/{key}' if key else None)
        mark = (d.get('info') or source or title, day, tm)
        # Одно событие бывает в двух постах: сверяем день, начало, место и начало названия
        twin = (day, (tm or '')[:5], d.get('venue') or source, re.sub(r'\W', '', title.lower())[:14])
        if mark in seen or twin in seen or not title:
            return
        seen.update((mark, twin))
        rows.append({
            'title': title, 'description': '', 'category': category(title), 'date': day.isoformat(),
            'time': tm or 'время по ссылке', 'venue': d.get('venue') or 'Место — по ссылке',
            'address': d.get('address'), 'price': d.get('price'), 'price_text': d.get('price_text'),
            'ticket_url': d.get('ticket'), 'registration_url': d.get('info') or source, 'source_url': source,
            'event_language': lang, 'is_hot': False, 'is_active': True})

    in_digest = set()
    for e in digest:
        in_digest.add((e['key'], e['date']))
        add(e['key'], e['date'], e['time'], e['title'], e['lang'], lookup(e['key']))

    # Посты с датами, которых нет в списке дня
    for pid in sorted(posts):
        p = posts[pid]
        if not p or pid in digest_ids:
            continue
        d = lookup(pid)
        for day in d['dates']:
            if today <= day <= last and (pid, day) not in in_digest and (d['time'] or d['venue']):
                add(pid, day, d['time'], titles.get(pid) or short_title(p['lines']), d['lang'], d)

    return rows


def finish(rows):
    rows.sort(key=lambda r: (r['date'], r['time']))
    for i, r in enumerate(rows):
        # постоянный номер, чтобы избранное не сбивалось после обновления
        h = 0
        for ch in f"{r['source_url'] or r['title']}|{r['date']}|{r['time']}":
            h = (h * 31 + ord(ch)) % 2_000_000_011
        r['id'] = 1_000_000_000 + h
    return rows


if __name__ == '__main__':
    now = datetime.now(ZoneInfo('Europe/Vilnius')).date()
    events = collect(now)
    if len(events) >= MIN_EVENTS:
        import scrape_channels
        events = scrape_channels.extend(events, now)
    events = finish(events)
    print(f'Событий: {len(events)}', sorted(Counter(e['date'] for e in events).items()))
    print('Без места:', sum('по ссылке' in e['venue'] for e in events),
          'без цены:', sum(e['price'] is None and not e['price_text'] for e in events))
    if len(events) < MIN_EVENTS:
        sys.exit('Слишком мало событий, events.json не изменён')
    with open('events.json', 'w', encoding='utf-8') as f:
        json.dump(events, f, ensure_ascii=False, indent=1)
