"""Finds upcoming CEO changes and merger closings in SEC's public filing search and writes events.json.
Runs once a day on GitHub Actions. No key, no personal details. It searches for exact phrases that contain the date,
such as "Chief Executive Officer effective January 1, 2027", so a match states the date itself.
CEO changes: S&P 500 companies only, and only filings that report an officer change (item 5.02).
Mergers: the same filing must also contain "merger agreement" and must not report a sale of new shares (item 3.02)."""
import csv, datetime as D, io, json, re, sys, time, urllib.parse, urllib.request

UA = {'User-Agent': 'market-news-calendar/1.0'}
SEARCH = 'https://efts.sec.gov/LATEST/search-index?'
SP500 = 'https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv'
AHEAD = 35  # days
CEO = ['Chief Executive Officer effective {}', 'Chief Executive Officer effective as of {}',
       'Chief Executive Officer of the Company effective {}', 'Chief Executive Officer of the Company effective as of {}']
CLOSE = ['expected to close on {}', 'expected to close on or about {}', 'merger to close on {}', 'merger to close on or about {}', 'merger will close on {}',
         'anticipated to close on {}', 'expected to be completed on {}', 'expected to be completed on or about {}', 'expected to occur on {}']
stats = {'asked': 0, 'failed': 0}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read().decode('utf-8', 'replace')


def search(query, start, end, **more):
    """8-K filings for one query, or None if SEC did not answer. SEC allows 10 requests a second; this stays far below."""
    url = SEARCH + urllib.parse.urlencode({'q': query, 'forms': '8-K', 'startdt': str(start), 'enddt': str(end), **more})
    stats['asked'] += 1
    for wait in (0.3, 3, 8):
        time.sleep(wait)
        try:
            return json.loads(get(url))['hits']['hits']
        except Exception as e:
            err = e
    stats['failed'] += 1
    print('failed:', query[:70], err)
    return None


def company(src):
    m = re.match(r'(.*?)\s+\(([A-Z.\-]{1,6})[,)]', src['display_names'][0])
    if not m:
        return None
    n = re.sub(r'\s*[\\/][A-Z]{2,3}[\\/]?$', '', m[1]).strip()
    n = re.sub(r',?\s+(Inc|Corp|Corporation|Co|Ltd|plc|Company|Holdings?,? Inc)\.?$', '', n, flags=re.I)
    return m[2], (n.title() if n.isupper() else n)


def is_merger(hit):
    s = hit['_source']
    if '3.02' in s.get('items', []):
        return False
    same = search('"merger agreement"', s['file_date'], s['file_date'], ciks=s['ciks'][0])
    return any(h['_source']['adsh'] == s['adsh'] for h in same or [])


def main(first=1, last=AHEAD, kinds=('ceo', 'close'), today=None, old=()):
    today = today or D.datetime.now(D.timezone.utc).date()
    big = {r['Symbol']: r['Security'] for r in csv.DictReader(io.StringIO(get(SP500)))}
    if len(big) < 400:
        sys.exit('the S&P 500 list looks wrong')
    found = {}
    for i in range(first, last + 1):
        d = today + D.timedelta(i)
        text = f'{d:%B} {d.day}, {d.year}'
        for kind, phrases, back in (('ceo', CEO, 200), ('close', CLOSE, 60)):
            if kind not in kinds or (kind == 'close' and d.weekday() > 4):
                continue
            hits = search(' OR '.join(f'"{p.format(text)}"' for p in phrases), today - D.timedelta(back), today)
            if hits is None:  # no answer for this day: keep what was known before
                for e in old:
                    if e['kind'] == kind and e['date'] == str(d):
                        found.setdefault((kind, e['ticker']), e)
                continue
            for h in hits:
                s, c = h['_source'], company(h['_source'])
                if not c or (kind == 'ceo' and ('5.02' not in s.get('items', []) or c[0] not in big)):
                    continue
                # one entry per company; a newer filing wins, since dates can be moved
                was = found.get((kind, c[0]))
                if was and (s['file_date'], str(d)) <= (was['filed'], was['date']):
                    continue
                if kind == 'close' and not is_merger(h):
                    continue
                found[(kind, c[0])] = {'kind': kind, 'date': str(d), 'ticker': c[0], 'company': big.get(c[0], c[1]), 'filed': s['file_date'], 'filing': s['adsh']}
    if stats['failed'] > stats['asked'] * 0.2:
        sys.exit(f'too many failed searches: {stats}')
    return {'read_on': str(today), 'source': 'SEC EDGAR full-text search', 'events': sorted(found.values(), key=lambda e: (e['date'], e['ticker']))}


if __name__ == '__main__':
    try:
        with open('events.json', encoding='utf-8') as f:
            before = json.load(f)['events']
    except (OSError, ValueError, KeyError):
        before = []
    out = main(old=before)
    with open('events.json', 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(len(out['events']), 'events', stats)
