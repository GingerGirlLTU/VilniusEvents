"""ТЕСТ: события из четырёх дополнительных каналов в отдельный файл channels_test.json.

Приложение этот файл не читает.
"""
import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import scrape
from scrape import clean, get, guess_year, norm_time, parse_page, safe_url

PAST, AHEAD, MAX_PAGES = 28, 45, 15
MONTHS = dict(scrape.MONTHS)
MONTHS.update({'студзеня': 1, 'лютага': 2, 'сакавіка': 3, 'красавіка': 4, 'траўня': 5, 'чэрвеня': 6, 'ліпеня': 7,
               'жніўня': 8, 'верасня': 9, 'верасьня': 9, 'кастрычніка': 10, 'лістапада': 11, 'снежня': 12, 'сьнежня': 12})
MON = '|'.join(MONTHS)
WEEK = [('понедельник', 'панядзел'), ('вторник', 'аўтор'), ('сред', 'серад'), ('четверг', 'чацв', 'чацьв'),
        ('пятниц', 'пятніц'), ('суббот', 'субот'), ('воскресень', 'нядзел')]
CASTLE = 'Беларускі Замак, Naujoji Riovonių g. 10'
REFORUM = 'Reforum Space Vilnius, Užupio g. 14'
CITIES = {'Kaun': 'Kaunas', 'Каунас': 'Kaunas', 'Klaip': 'Klaipėda', 'Клайпед': 'Klaipėda', 'Trak': 'Trakai',
          'Тракай': 'Trakai', 'Šiaul': 'Šiauliai', 'Шяуля': 'Šiauliai', 'Panev': 'Panevėžys', 'Паневеж': 'Panevėžys',
          'Kernav': 'Kernavė', 'Palang': 'Palanga'}
CATS = [('club', ['вечеринк', 'дискотэк', 'дискотек', 'party', 'dj']),
        ('theater', ['спектакл', 'тэатр', 'театр', 'балет', 'читка пьес', 'опера', 'ледовое шоу']),
        ('concert', ['концерт', 'канцэрт', 'джаз', 'jazz', 'музык', 'гурт', 'show', 'песн']),
        ('exhibition', ['выстав', 'экспозиц', 'инсталляц']),
        ('sport', ['ёзе', 'ёга', 'йог', 'поход', 'забег', 'матч', 'турнир'])]
stats = Counter()


def category(t):
    t = t.lower()
    return next((c for c, ks in CATS if any(k in t for k in ks)), 'other')


def strip_icons(s):
    return clean(re.sub(r'[^\w\s«»"“”„(),.:;!?…–—\-/|&+’\'#%€№ʼ]', '', s)).strip(' -–—|')


def load(channel, today):
    posts, before = {}, ''
    for _ in range(MAX_PAGES):
        html = get(f'https://t.me/s/{channel}{before}')
        page = {k: v for k, v in (parse_page(html) if html else {}).items() if k not in posts}
        if not page:
            break
        posts.update(page)
        before = f'?before={min(page)}'
        dated = [p['posted'] for p in page.values() if p]
        if dated and min(dated) < today - timedelta(days=PAST + 14):
            break
        time.sleep(0.6)
    print(f'{channel}: постов {len(posts)}')
    return posts


def text_of(p):
    return '\n'.join(l for l, _ in p['lines'])


def dates_in(s, posted):
    """«21, 22 і 30 снежня», «16–18 октября», «7 января»"""
    out = []
    for nums, mon in re.findall(rf'((?:\d{{1,2}}\s*(?:,|и|і|й|ды|[-–—])\s*)*\d{{1,2}})(?:-?га|-?го)?\s+({MON})', s, re.I):
        parts = re.findall(r'\d{1,2}|[-–—]', nums)
        days, rng = [], False
        for x in parts:
            if not x.isdigit():
                rng = True
            elif rng and days:
                days += range(days[-1] + 1, int(x) + 1) if 0 < int(x) - days[-1] <= 10 else [int(x)]
                rng = False
            else:
                days.append(int(x))
        for d in days:
            x = guess_year(d, MONTHS[mon.lower()], posted)
            if x and x not in out:
                out.append(x)
    return out


def time_in(s):
    m = (re.search(r'(?<![\d.])(\d{1,2}:\d\d)(?:\s*[-–—]\s*(\d{1,2}:\d\d))?', s)
         or re.search(r'(?:\bв|\bа|\bу|\bў|\bс|\bз|пачатак|начало|старт)\s+(\d{1,2}\.\d\d)(?!\.?\d)(?:\s*[-–—]\s*(\d{1,2}\.\d\d))?', s, re.I))
    if not m:
        return None
    a, b = m[1].replace('.', ':'), (m[2] or '').replace('.', ':') or None
    if int(a.split(':')[0]) > 23:
        return None
    if re.match(r'\s*CET\b', s[m.end():]):          # время Центральной Европы: в Вильнюсе на час больше
        f = lambda t: f"{(int(t.split(':')[0]) + 1) % 24}:{t.split(':')[1]}" if t else None
        a, b = f(a), f(b)
    return norm_time(a, b)


def price_in(s):
    m = re.search(r'(\d+(?:[.,]\d+)?)(?:\s*[-–—]\s*(\d+(?:[.,]\d+)?))?\s*(?:€|евро|еўра)', s, re.I)
    if m:
        return f'{m[1]}–{m[2]} €' if m[2] else f'{m[1]} €'
    if re.search(r'бесплатн|бясплатн|вход свободн|свободный вход|[ўу]ваход вольн|вольны [ўу]ваход', s, re.I):
        return 'nemokamai'
    return ''


def link_in(lines, own):
    urls = [(clean(t), safe_url(u)) for _, ls in lines for t, u in ls]
    urls = [(t, u) for t, u in urls if u and not re.search(r't\.me/|maps\.|instagram\.com|youtube|threads|tiktok|dapamoga\.org/be/don', u)]
    good = [u for t, u in urls if re.search(r'билет|квіт|квит|регистр|рэгістр|зарег|зарэг|подробн|падрабяз|заявк|forms|tickets?|bilietai|kakava|event', t + ' ' + u, re.I)]
    return good[0] if good else own


def venue_in(channel, p):
    for l, _ in p['lines']:
        m = re.search(r'📍\s*(?:М[еe]с[тц][оа]\s*:?\s*|Где\s*:\s*)?(.{3,})', l)
        if m and not re.match(r'\s*(Sajt|Сайт)', m[1]):
            return strip_icons(m[1])[:110]
    t = text_of(p)
    if re.search(r'вебинар|вэбінар|онлайн|анлайн|zoom', t, re.I):
        return 'internetu'
    if re.search(r'Беларуск\w+ Замк?[ау]?к?', t):
        return CASTLE
    if 'Reforum Space' in t:
        return REFORUM
    return ''


def title_of(p):
    for l, _ in p['lines']:
        s = strip_icons(l)
        s = re.sub(rf'^(?:Сегодня|Сёння|Завтра|Заўтра)[,!]?\s*', '', s, flags=re.I)
        s = re.sub(rf'^(?:[\d,иі\s–-]+)\s*(?:{MON})\s*,?\s*(?:[вауў]\s+)?(?:\d{{1,2}}[.:]\d\d)?\s*(?:CET)?\s*', '', s, flags=re.I)
        s = re.sub(r'^(?:в\s+)?Reforum Spaces?(?: Vilnius)?\s+(?:состоится|пройд[её]т|приглашает вас посетить|приглашает(?: вас)? на|проводит)\s*', '', s, flags=re.I)
        s = re.sub(r'^(?:состоится|пройд[её]т)\s+', '', s, flags=re.I)
        s = re.split(r'(?<=[^\d\s]{3})[.!?](?:\s|$)', s)[0].strip(' ,.–-')
        if len(s) > 8:
            s = s[0].upper() + s[1:]
            return s if len(s) <= 120 else s[:120].rsplit(' ', 1)[0] + '…'
    return ''


rows = []


def add(channel, day, tm, title, venue='', price='', link='', post='', lang='', note='', kind=''):
    if not title or not day:
        return
    city = next((c for k, c in CITIES.items() if k in venue or k in title), '')
    if 'Trakų' in venue:
        city = ''
    rows.append(dict(channel=channel, date=day.isoformat(), time=tm or '', title=title, category=category(title), venue=venue,
                     city=city, price=price, link=link or post, post=post, lang=lang, note=note, kind=kind))


def singles(channel, posts, lang, taken, skip=()):
    """Обычные посты: нужны дата, время и слова приглашения"""
    done = {}
    for pid in sorted(posts, reverse=True):
        p = posts[pid]
        if not p or pid in skip:
            continue
        t = text_of(p)
        if not re.search(r'запраша|приглаша|состоится|пройд[её]т|адбудзецца|пройдзе|присоединяйт|прыходзьце|приходите|📍|🎟|🎫|ждем|ждём', t, re.I):
            continue
        marked = '\n'.join(l for l, _ in p['lines'] if re.search(r'[📅🗓📆]|Дат[аы]\s*:|Калі\s*:|Когда\s*:', l))
        head = '\n'.join([l for l, _ in p['lines'] if l.strip()][:3])
        ds = dates_in(marked, p['posted']) or dates_in(head, p['posted'])
        if not ds:
            first = re.search(rf'[^\n]*\d\s+(?:{MON})[^\n]*', t, re.I)
            ds = dates_in(first[0], p['posted']) if first else []
        ds = [d for d in ds if d >= p['posted']]
        tm = time_in('\n'.join(l for l, _ in p['lines'] if re.search(r'[📅🗓📆⏰🕐-🕧]|Час\s*:|Время\s*:', l))) or time_in(head) or time_in(t)
        if not ds or not tm:
            continue
        for d in ds:
            k = (d, tm[:5])
            if k in taken or k in done:
                stats[f'{channel}: повторный анонс'] += 1
                continue
            done[k] = 1
            own = f'https://t.me/{channel}/{pid}'
            add(channel, d, tm, title_of(p), venue_in(channel, p), price_in(t), link_in(p['lines'], own), own, lang, kind='atskiras įrašas')


def weekly(channel, posts, lang, today, taken):
    """«Кожны аўторак і чацвер а 20:00», «каждое воскресенье в 11.00»: ближайшие две недели"""
    seen = set()
    for pid in sorted(posts, reverse=True):
        p = posts[pid]
        if not p or p['posted'] < today - timedelta(days=21):
            continue
        for l, _ in p['lines']:
            m = re.search(r'(?:кожн|кажд)\w+\s+([^.!?\n]{3,60}?)\s+(?:а|в|ў|у)\s+(\d{1,2}[.:]\d\d)', l, re.I)
            if not m:
                continue
            wd = [i for i, ws in enumerate(WEEK) if any(w in m[1].lower() for w in ws)]
            tm = norm_time(m[2].replace('.', ':'))
            for n in range(15):
                d = today + timedelta(days=n)
                if d.weekday() in wd and (d, tm[:5]) not in taken and (d, tm) not in seen:
                    seen.add((d, tm))
                    own = f'https://t.me/{channel}/{pid}'
                    add(channel, d, tm, title_of(p), venue_in(channel, p), price_in(text_of(p)), link_in(p['lines'], own), own, lang,
                        'kartojasi kas savaitę, prieš eidama patikrink', 'kas savaitę')


def linked(channel, posts, links):
    for _, u in links:
        m = re.match(rf'https?://t\.me/{channel}/(\d+)', u)
        if m:
            k = int(m[1])
            if k not in posts:
                html = get(f'https://t.me/s/{channel}?before={k + 1}')
                posts[k] = (parse_page(html) if html else {}).get(k)
            return k, posts[k]
    return None, None


def dapamoga(today):
    ch = 'dapamoga_channel'
    posts = load(ch, today)
    main, taken, digests = dict(posts), set(), set()
    for pid, p in sorted(main.items()):
        head = p and next((re.match(rf'\W*\w+,\s*(\d{{1,2}})\s+({MON})\s*$', l.strip()) for l, _ in p['lines'] if l.strip()), None)
        if not head:
            continue
        digests.add(pid)
        day = guess_year(int(head[1]), MONTHS[head[2].lower()], p['posted'])
        for l, links in p['lines']:
            m = re.match(r'^\W*(\d{1,2}[:.]\d\d)(?:\s*[-–]\s*(\d{1,2}[:.]\d\d))?\s*[–—-]\s*(.+)$', l.strip())
            if not m:
                continue
            if re.search(r'пры[её]м ', m[3]):
                stats[f'{ch}: услуги пропущены'] += 1
                continue
            k, q = linked(ch, posts, links)
            tm = norm_time(m[1].replace('.', ':'), m[2] and m[2].replace('.', ':'))
            title = strip_icons(m[3])
            venue = CASTLE if 'Замк' in m[3] else (venue_in(ch, q) if q else '')
            pl = re.search(r'\bна (Плошчы .+)$', title)
            venue = pl[1] if pl else venue
            title = re.sub(r'\s+[уў] Беларускім Замку', '', title)
            own = f'https://t.me/{ch}/{k or pid}'
            taken.add((day, tm[:5]))
            add(ch, day, tm, title[0].upper() + title[1:], venue, price_in(text_of(q)) if q else '',
                link_in(q['lines'], own) if q else own, own, 'BY', kind='dienos sąrašas')
    singles(ch, main, 'BY', taken, digests)
    weekly(ch, main, 'BY', today, taken)


def reforum(today):
    ch = 'reforumspace'
    posts = load(ch, today)
    main, taken, digests = dict(posts), set(), set()
    for pid, p in sorted(main.items()):
        if not p or sum(bool(re.match(rf'^\W*\d{{1,2}}\s+(?:{MON}),\s*\w+\W*$', l.strip(), re.I)) for l, _ in p['lines']) < 1:
            continue
        digests.add(pid)
        day = None
        for l, links in p['lines']:
            h = re.match(rf'^\W*(\d{{1,2}})\s+({MON}),\s*\w+\W*$', l.strip(), re.I)
            if h:
                day = guess_year(int(h[1]), MONTHS[h[2].lower()], p['posted'])
                continue
            m = re.match(r'^\W*(\d{1,2}[.:]\d\d)\s+(.+)$', l.strip())
            if not m or not day:
                continue
            k, q = linked(ch, posts, links)
            t = strip_icons(m[2])
            title = re.split(r'(?<=[^\d\s]{3})[.!?](?:\s|$)|(?<=»)[.!]?\s+(?=[А-ЯЁ—–])', t)[0].strip(' .,')
            title = title if len(title) <= 120 else title[:120].rsplit(' ', 1)[0] + '…'
            tm = norm_time(m[1].replace('.', ':'))
            own = f'https://t.me/{ch}/{k or pid}'
            taken.add((day, tm[:5]))
            add(ch, day, tm, title, (venue_in(ch, q) if q else '') or REFORUM, price_in(text_of(q)) if q else '',
                link_in(q['lines'], own) if q else own, own, 'RU', kind='savaitės sąrašas')
    singles(ch, main, 'RU', taken, digests)
    weekly(ch, main, 'RU', today, taken)


def meta_dates(s, posted):
    """«24–27 и 31.12», «19.12 и 20.12», «3-6.12», «27.11—24.01», «по 15 ноября»"""
    m = re.match(r'(?:по|до)\s+', s)
    if m:
        end = (dates_in(s, posted) or meta_dates(s[m.end():], posted) or [None])[-1]
        return [posted + timedelta(days=n) for n in range(min((end - posted).days, 4) + 1)] if end else []
    if re.search(MON, s):
        return dates_in(s, posted)
    out, mon = [], None
    for tok in reversed(re.split(r'\s*(?:,|\bи\b)\s*', s)):
        r = re.findall(r'(\d{1,2})(?:\.(\d\d))?', tok)
        if not r:
            continue
        r = [(int(d), int(mo) if mo else None) for d, mo in r][:2]
        mon = r[-1][1] or mon
        if not mon:
            continue
        end = guess_year(r[-1][0], mon, posted)
        start = guess_year(r[0][0], r[0][1] or mon, posted) if len(r) == 2 else end
        if not end or not start or start > end:
            continue
        span = [start + timedelta(days=n) for n in range((end - start).days + 1)]
        if len(span) > 8:
            span = [d for d in span if posted <= d <= posted + timedelta(days=4)]
        out = span + out
    return out


def zhizn(today):
    ch = 'zhiznvlitve'
    posts = load(ch, today)
    for pid, p in sorted(posts.items()):
        if not p or not re.search(r'Выходные в Литве', text_of(p)[:80]):
            continue
        stats[f'{ch}: подборок'] += 1
        block = []
        L = p['lines']
        for i, (l, _) in enumerate(L):
            s = l.strip()
            if not s:
                block = []
                continue
            m = re.match(r'^\((.*\d.*)\)\s*$', s)
            if not m or not re.match(r'^(?:с |по |до )?\d', m[1]):
                block.append(s)
                continue
            if not block:
                stats[f'{ch}: блок без названия'] += 1
                continue
            title = strip_icons(block[0])
            segs = m[1].split(';')
            if len(segs) > 1 and not re.match(r'^\s*\d{1,2}\.\d\d', segs[1]):
                segs = [m[1]]
            tail = [x.strip() for x in segs[-1].split(' / ')]
            nxt = next(((t, u) for _, ls in L[i + 1:i + 3] for t, u in ls), None)
            own = f'https://t.me/{ch}/{pid}'
            extra = [x for x in tail[1:] if not re.match(r'^(?:с\s+|до\s+|по\s+)?\d{1,2}(?::\d\d)?(?:\s|$|[-–—])', x) or re.search(r'€', x)]
            venue = next((x for x in extra if not re.search(r'€|свободн|бесплатн|на (?:лит|англ|рус)|для детей|детям|оплата|билет|донат', x, re.I)), '')
            for seg in segs:
                parts = [x.strip() for x in seg.split(' / ')]
                ds = meta_dates(parts[0], p['posted'])
                if not ds:
                    stats[f'{ch}: дата не распознана'] += 1
                    print('  дата?', s[:120])
                tp = parts[1] if len(parts) > 1 else ''
                rngs = re.findall(r'(\d{1,2}:\d\d)(?:\s*[-–—]\s*(\d{1,2}:\d\d))?', tp) or [(None, None)]
                for d in ds:
                    for a, b in rngs:
                        add(ch, d, norm_time(a, b) if a else '', title, strip_icons(venue), price_in(m[1]),
                            safe_url(nxt[1]) if nxt else own, own, '', kind='savaitgalio sąrašas')
            block = []


def main():
    today = datetime.now(ZoneInfo('Europe/Vilnius')).date()
    dapamoga(today)
    posts = load('Vilnius_Belarus', today)
    singles('Vilnius_Belarus', posts, 'BY', set())
    weekly('Vilnius_Belarus', posts, 'BY', today, set())
    zhizn(today)
    reforum(today)
    lo, hi = (today - timedelta(days=PAST)).isoformat(), (today + timedelta(days=AHEAD)).isoformat()
    keep = {}
    for r in rows:
        if lo <= r['date'] <= hi:
            keep.setdefault((r['channel'], r['date'], r['time'], r['title'][:30].lower()), r)
    out = sorted(keep.values(), key=lambda r: (r['date'], r['time'] or '99'))
    for i, r in enumerate(out):
        for q in out[:i]:
            if q['date'] == r['date'] and q['time'][:5] == r['time'][:5] and q['time'] and q['channel'] != r['channel'] and (
                    SequenceMatcher(None, q['title'].lower(), r['title'].lower()).ratio() > .55
                    or set(re.findall(r'[«"“](.{4,}?)[»"”]', q['title'].lower())) & set(re.findall(r'[«"“](.{4,}?)[»"”]', r['title'].lower()))):
                r['note'] = (r['note'] + '; ' if r['note'] else '') + f"galimas dublikatas: @{q['channel']}"
                break
    print(dict(stats))
    print(len(out), Counter(r['channel'] for r in out), 'будущих:', Counter(r['channel'] for r in out if r['date'] >= today.isoformat()))
    json.dump(out, open('channels_test.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
