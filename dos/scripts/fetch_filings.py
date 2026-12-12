import json, sys, time, urllib.request, urllib.parse
ids = sorted({m['dos_id'] for m in json.load(open('match.json'))['matches']})
URL = 'https://data.ny.gov/resource/2tms-hftb.json'
out = []
for i in range(0, len(ids), 100):
    b = ids[i:i+100]
    q = URL + '?' + urllib.parse.urlencode({'$where': 'corpid_num in (%s)' % ','.join("'%s'" % x for x in b), '$limit': 50000})
    for a in range(5):
        try: rows = json.load(urllib.request.urlopen(q, timeout=180)); break
        except Exception as e: print('retry', e, file=sys.stderr); time.sleep(5 * (a + 1))
    out += rows
json.dump(out, open('dl/filings.json', 'w')); print(len(ids), 'ids', len(out), 'filing address rows')
