"""События из дополнительных каналов: dapamoga_channel, Vilnius_Belarus, zhiznvlitve, reforumspace.

Вызывается из scrape.py. Дубликаты объединяются с событиями afishavilnius.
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

PAST, AHEAD, MAX_PAGES = 0, 14, 15
MONTHS = dict(scrape.MONTHS)
MONTHS.update({'студзеня': 1, 'лютага': 2, 'сакавіка': 3, 'красавіка': 4, 'траўня': 5, 'чэрвеня': 6, 'ліпеня': 7,
               'жніўня': 8, 'верасня': 9, 'верасьня': 9, 'кастрычніка': 10, 'лістапада': 11, 'снежня': 12, 'сьнежня': 12})
MON = '|'.join(MONTHS)
WEEK = [('понедельник', 'панядзел'), ('вторник', 'аўтор'), ('сред', 'серад'), ('четверг', 'чацв', 'чацьв'),
        ('пятниц', 'пятніц'), ('суббот', 'субот'), ('воскресень', 'нядзел')]
CASTLE = 'Беларускі Замак, Naujoji Riovonių g. 10'
REFORUM = 'Reforum Space Vilnius, Užupio g. 14'
CITIES = [(r'\bKaun(?:as|e)\b|Каунас|Каўнас', 'Kaunas'), (r'Klaipėd|Клайпед', 'Klaipėda'),
          (r'\bTrakai|Trakų kultūros|Тракай', 'Trakai'), (r'Šiauli|Шяуля', 'Šiauliai'), (r'Panevėž|Паневеж', 'Panevėžys'),
          (r'Kernav|Кернав', 'Kernavė'), (r'Palang', 'Palanga')]
NOISE = r'аптэк|аптек|граф[иі]к работы|граф[іи]к працы|\bпамёр|смерць|умер|соболезн|спачуван|коворкинг будет закрыт|хотите принять участие'
# Не показываем: плетение сетей и митинги
HIDDEN = r'маскіравальн|маскировочн|м[іи]т[иы]нг'
WEAK = r'аншлаг|^друзья|^сябры|^привет|^хотите|^падарунак|^упершыню|^впервые'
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
        if dated and min(dated) < today - timedelta(days=35):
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


def price_post(t):
    lines = [l for l in t.split('\n') if re.search(r'вход|[ўу]ваход|цена|кошт|стоимост|🎟|🎫|💶|💰|взнос|узнос|донейшн|донат', l, re.I)]
    s = '\n'.join(lines)
    if re.search(r'вход свободн|[ўу]ваход вольн|вольны [ўу]ваход', s, re.I):
        return 'nemokamai'
    m = re.search(r'донейшн\D{0,15}(\d+)\D{1,6}(\d+)', s)
    if m:
        return f'auka {m[1]}–{m[2]} €'
    p = price_in(s)
    if p[:1].isdigit() and float(re.match(r'[\d.,]+', p)[0].rstrip('.,').replace(',', '.')) > 300:
        return ''
    return p or ('nemokamai' if price_in(t) == 'nemokamai' else '')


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
    pre = rf'^(?:и\s+|і\s+)?\d[\d,иі\s–-]*\s*(?:{MON})\s*,?\s*(?:[вауў]\s+)?(?:\d{{1,2}}[.:]\d\d)?\s*(?:CET)?\s*[—–-]?\s*'
    best = ''
    for l, _ in p['lines']:
        s = strip_icons(l)
        s = re.sub(r'^(?:Сегодня|Сёння|Завтра|Заўтра)[,!]?\s*', '', s, flags=re.I)
        for _i in range(3):
            s = re.sub(pre, '', s, flags=re.I)
        m = re.search(r'(?:приглаша\w+|запраша\w+)(?:\s+(?:вас|всех желающих|усіх))?\s+(?:присоединиться к|на)\s+(.{8,})', s, re.I)
        if m and (len(s) > 70 or 'Reforum' in s[:20]):
            s = m[1]
        s = re.sub(r'^(?:в\s+)?Reforum Spaces?(?: Vilnius)?\s+(?:состоится|пройд[её]т|приглашает вас посетить|проводит)\s*', '', s, flags=re.I)
        s = re.sub(r'^(?:состоится|пройд[её]т)\s+', '', s, flags=re.I)
        s = re.split(r'(?<=[^\d\s]{3})[.!?](?:\s|$)', s)[0].strip(' ,.–-')
        if len(s) <= 8:
            continue
        s = s[0].upper() + s[1:]
        s = s if len(s) <= 120 else s[:120].rsplit(' ', 1)[0] + '…'
        if not re.search(WEAK, s, re.I):
            return s
        best = best or s
        q = re.search(r'(?:спектакл\w+\s+)?«[^»]{4,}»', text_of(p))
        if q:
            return q[0][0].upper() + q[0][1:]
    return best


rows = []


def add(channel, day, tm, title, venue='', price='', link='', post='', lang='', note='', kind=''):
    if not title or not day:
        return
    if channel == 'dapamoga_channel' and re.search(HIDDEN, title, re.I):
        stats[f'{channel}: скрыто по решению'] += 1
        return
    city = next((c for k, c in CITIES if re.search(k, venue + ' ' + title)), '')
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
        if re.search(NOISE, t, re.I):
            stats[f'{channel}: не событие'] += 1
            continue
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
            same = (d, title_of(p)[:40].lower())
            if same in done:
                stats[f'{channel}: старое время'] += 1
                continue
            if k in taken or k in done:
                stats[f'{channel}: повторный анонс'] += 1
                continue
            done[k] = done[same] = 1
            own = f'https://t.me/{channel}/{pid}'
            add(channel, d, tm, title_of(p), venue_in(channel, p), price_post(t), link_in(p['lines'], own), own, lang, kind='atskiras įrašas')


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
            if re.search(r'\s+на Плошчы Вінцаса Кудзіркі$', title):
                title, venue = re.sub(r'\s+на Плошчы.+$', '', title), 'Vinco Kudirkos aikštė'
            title = re.sub(r'\s+[уў] Беларускім Замку', '', title)
            own = f'https://t.me/{ch}/{k or pid}'
            taken.add((day, tm[:5]))
            add(ch, day, tm, title[0].upper() + title[1:], venue, price_post(text_of(q)) if q else '',
                link_in(q['lines'], own) if q else own, own, 'BY', kind='dienos sąrašas')
    singles(ch, main, 'BY', taken, digests)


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
            add(ch, day, tm, title, (venue_in(ch, q) if q else '') or REFORUM, price_post(text_of(q)) if q else '',
                link_in(q['lines'], own) if q else own, own, 'RU', kind='savaitės sąrašas')
    singles(ch, main, 'RU', taken, digests)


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
            segs = re.split(r';|,\s*(?=\d{1,2}[\d.–-]*\s*/)', m[1])
            if len(segs) > 1 and not re.match(r'^\s*[\d–—-]{0,3}\d{1,2}\.\d\d', segs[1]):
                segs = [m[1]]
            tail = [x.strip() for x in re.split(r'\s+/\s*|\s*/\s+', segs[-1])]
            nxt = next(((t, u) for _, ls in L[i + 1:i + 3] for t, u in ls), None)
            own = f'https://t.me/{ch}/{pid}'
            extra = [x for x in tail[1:] if not re.search(r'разное время|(?<!\d)\d{1,2}:\d\d', x) and not re.match(r'^(?:с\s+|до\s+|по\s+)?\d{1,2}(?::\d\d)?(?:\s|$|[-–—])', x) or re.search(r'€', x)]
            venue = next((x for x in extra if not re.search(r'€|свободн|бесплатн|на (?:лит|англ|рус)|для детей|детям|оплата|билет|донат|занят|практику', x, re.I)), '')
            for seg in segs:
                parts = [x.strip() for x in re.split(r'\s+/\s*|\s*/\s+', seg)]
                ds = meta_dates(parts[0], p['posted'])
                if not ds:
                    stats[f'{ch}: дата не распознана'] += 1
                    print('  дата?', s[:120])
                tp = parts[1] if len(parts) > 1 else ''
                rngs = re.findall(r'(\d{1,2}:\d\d)(?:\s*[-–—]\s*(\d{1,2}:\d\d))?', tp) or [(None, None)]
                # «с 18:00, dj-сеты с 00:00»: ночное продолжение, а не второй сеанс
                rngs = [x for n, x in enumerate(rngs) if not n or norm_time(x[0]) > norm_time(rngs[0][0])]
                note = ''
                if len(ds) > 1 and len(rngs) > 1:
                    rngs, note = [(None, None)], 'laikai: ' + tp
                for d in ds:
                    for a, b in rngs:
                        add(ch, d, norm_time(a, b) if a else '', title, strip_icons(venue), price_in(m[1]),
                            safe_url(nxt[1]) if nxt else own, own, '', note, kind='savaitgalio sąrašas')
            block = block[:1]          # у одного события может быть несколько строк с датами


GENERIC = {'teatras', 'vilnius', 'vilniaus', 'koncertų', 'salė', 'muziejus', 'gatvė', 'centras', 'prospektas', 'kultūros',
           'namai', 'aikštė', 'parkas', 'viešoji', 'biblioteka', 'space', 'galerija', 'korpusas'}


def flat(s):
    return s.lower().translate(str.maketrans('оіўэёы', 'аиуееи'))


def place(v):
    """Место одинаково, если совпали улица с номером или собственное имя латиницей"""
    keys = {(w[:6].lower(), n) for w, n in re.findall(r'([A-ZŽŠČĖĮŲŪ][a-zžščėįųūąę]{3,})\s*(?:g\.|gatvė|pr\.|prospektas)?\s*(\d+)', v)}
    return keys | {w.lower() for w in re.findall(r'[A-Za-zŽŠČĖĮŲŪžščėįųūąę]{5,}', v) if w.lower() not in GENERIC}


def quotes(s):
    return [flat(q) for q in re.findall(r'[«"“„]([^»"”“]{4,})[»"”“]', s)]


def same_event(q, r):
    """'' - разные, иначе причина"""
    both = bool(q['time'] and r['time'])
    if q['date'] != r['date'] or (both and q['time'][:5] != r['time'][:5]):
        return ''
    if both and q['channel'] == r['channel'] and flat(q['title'])[:12] == flat(r['title'])[:12]:
        return 'повтор в канале'
    if q['channel'] == r['channel'] and not {q['kind'], r['kind']} & {'atskiras įrašas'}:
        return ''
    online = [x['venue'] and bool(re.search(r'internet|online|онлайн|анлайн|zoom', x['venue'], re.I)) for x in (q, r)]
    if q['link'] == r['link'] and 't.me/' not in q['link']:
        return 'ta pati nuoroda'
    if both and not any(online) and place(q['venue']) & place(r['venue']):
        return 'ta pati vieta ir laikas'
    if any(SequenceMatcher(None, a, b).ratio() > .8 for a in quotes(q['title']) for b in quotes(r['title'])):
        return 'tas pats pavadinimas'
    if SequenceMatcher(None, flat(q['title']), flat(r['title'])).ratio() > .6:
        return 'panašus pavadinimas'
    stems = [{w[:8] for w in re.findall(r'[а-яёіў]{8,}', flat(x['title']))} for x in (q, r)]
    if all(online) and stems[0] & stems[1]:
        return 'internetu, ta pati tema'
    return ''


def merge(items):
    done = []
    for r in items:
        r.update(also=[], why='')
        for q in done:
            why = same_event(q, r)
            if why:
                q['also'].append({k: r[k] for k in ('channel', 'title', 'post', 'kind')})
                q['why'] = q['why'] or why
                q['venue'], q['price'] = q['venue'] or r['venue'], q['price'] or r['price']
                if 't.me/' in q['link'] and 't.me/' not in r['link'] and r['link']:
                    q['link'] = r['link']
                stats['объединено'] += 1
                print('  =', r['date'], r['time'], r['channel'], '|', r['title'][:45], '=>', q['channel'], '|', q['title'][:45], '|', why)
                break
        else:
            done.append(r)
    return done


def lang_of(r):
    if r['lang']:
        return r['lang']
    t = r['title'].lower()
    for k, v in (('литовск', 'LT'), ('английск', 'EN'), ('русск', 'RU')):
        if re.search(rf'на {k}', t):
            return v
    return None


def app_row(r):
    """Строка в формате приложения"""
    p = r['price']
    num = re.match(r'\d+(?:[.,]\d+)?', p)
    price = 0 if p == 'nemokamai' else (float(num[0].replace(',', '.')) if num else None)
    link = r['post'] if re.fullmatch(r'https?://t\.me/\w+/?', r['link'] or '') else r['link']
    host = scrape.urlparse(link or '').hostname or ''
    ticket = link if any(x in host for x in scrape.TICKET_HOSTS) else None
    venue = {'internetu': 'Онлайн'}.get(r['venue'], r['venue']) or 'Место — по ссылке'
    if r['city'] and r['city'] not in venue:
        venue += f", {r['city']}"
    return {'title': r['title'], 'description': '', 'category': r['category'], 'date': r['date'],
            'time': r['time'] or 'время по ссылке', 'venue': venue, 'address': None,
            'price': int(price) if price is not None and price == int(price) else price,
            'price_text': None if p in ('', 'nemokamai') else p.replace('auka', 'донат'),
            'ticket_url': ticket, 'registration_url': link or r['post'], 'source_url': r['post'],
            'event_language': lang_of(r), 'is_hot': False, 'is_active': True}


def extend(events, today):
    """Добавляет к событиям afishavilnius новые из других каналов, без повторов"""
    rows.clear()
    for part in (dapamoga, zhizn, reforum,
                 lambda t: singles('Vilnius_Belarus', load('Vilnius_Belarus', t), 'BY', set())):
        try:
            part(today)
        except Exception as e:            # один сломанный канал не должен остановить обновление
            print(f'Канал пропущен: {e!r}')
    lo, hi = today.isoformat(), (today + timedelta(days=AHEAD)).isoformat()
    keep = {}
    for r in rows:
        if lo <= r['date'] <= hi:
            keep.setdefault((r['channel'], r['date'], r['time'], r['title'][:30].lower()), r)
    main = [dict(channel='afishavilnius', date=e['date'], time='' if 'ссылке' in e['time'] else e['time'], title=e['title'],
                 category=e['category'], venue='' if 'ссылке' in e['venue'] else e['venue'], city='',
                 price='nemokamai' if e['price'] == 0 else (e['price_text'] or ''), link=e['ticket_url'] or e['registration_url'] or '',
                 post=e['source_url'] or '', lang='', note='', kind='programėlė', app=e) for e in events]
    out = []
    for r in merge(main + sorted(keep.values(), key=lambda r: (r['date'], r['time'] or '99'))):
        e = r.get('app')
        if e:                             # недостающее место и цену берём из повтора
            if 'ссылке' in e['venue'] and r['venue']:
                e['venue'] = {'internetu': 'Онлайн'}.get(r['venue'], r['venue'])
            if e['price'] is None and not e['price_text'] and r['price']:
                x = app_row(r)
                e['price'], e['price_text'] = x['price'], x['price_text']
        else:
            e = app_row(r)
            print('  +', e['date'], e['time'], r['channel'], '|', e['title'][:70])
        out.append(e)
    print(dict(stats))
    return out
