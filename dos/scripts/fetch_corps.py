import csv, json, sys, time, urllib.request, urllib.parse, re
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from norm import normalize
owners = list(csv.DictReader(open(sys.argv[1])))
out = sys.argv[2]
mode = sys.argv[3] if len(sys.argv) > 3 else 'two'
prefixes = set()
for o in owners:
    n = o['owner_norm'].split(); raw = o['owner_raw'].upper().split()
    k = 1 if mode == 'one' else 2
    cands = [' '.join(n[:k])]
    if raw: cands.append(' '.join(raw[:k]).rstrip(','))
    for c in list(cands):
        cands.append('THE ' + c)
    for c in cands:
        if len(c.replace(' ', '')) >= 3: prefixes.add(c)
if mode == 'one' and len(sys.argv) > 4:
    keep = set(open(sys.argv[4]).read().split('\n')); prefixes &= keep
prefixes = sorted(prefixes)
print(len(prefixes), 'prefixes', file=sys.stderr)
URL = 'https://data.ny.gov/resource/n9v6-gdp6.json'
seen = {}
def get(params):
    q = URL + '?' + urllib.parse.urlencode(params)
    for a in range(5):
        try:
            return json.load(urllib.request.urlopen(q, timeout=120))
        except Exception as e:
            print('retry', a, e, file=sys.stderr); time.sleep(3 * (a + 1))
    raise SystemExit('failed ' + q[:300])
B = 40
for i in range(0, len(prefixes), B):
    batch = prefixes[i:i+B]
    where = ' OR '.join("starts_with(current_entity_name,'%s')" % p.replace("'", "''") for p in batch)
    off = 0
    while True:
        rows = get({'$where': where, '$limit': 50000, '$offset': off, '$order': 'dos_id'})
        for r in rows: seen[r['dos_id']] = r
        if len(rows) < 50000: break
        off += 50000
    if i % 400 == 0: print(i, len(seen), file=sys.stderr)
json.dump(list(seen.values()), open(out, 'w'))
print('total', len(seen), file=sys.stderr)
