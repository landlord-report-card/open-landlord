import csv, json, sys, time, urllib.request, urllib.parse, collections
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from norm import normalize
corps = json.load(open(sys.argv[2]))
have = {normalize(r.get('current_entity_name')) for r in corps}
owners = [o for o in csv.DictReader(open(sys.argv[1])) if o['owner_norm'] not in have]
pre = set()
for o in owners:
    t = o['owner_norm'].split()[0]
    if len(t) >= 4 and not t.isdigit(): pre.add(t)
pre = sorted(pre); print(len(pre), 'single prefixes', file=sys.stderr)
URL = 'https://data.ny.gov/resource/n9v6-gdp6.json'
CAP = 2500
def get(p):
    q = URL + '?' + urllib.parse.urlencode({'$where': "starts_with(current_entity_name,'%s ')" % p.replace("'", "''"), '$limit': CAP + 1})
    for a in range(5):
        try: return p, json.load(urllib.request.urlopen(q, timeout=120))
        except Exception as e: time.sleep(3 * (a + 1))
    return p, None
seen = {}; skipped = []
with ThreadPoolExecutor(6) as ex:
    for p, rows in ex.map(get, pre):
        if rows is None or len(rows) > CAP: skipped.append(p); continue
        for r in rows: seen[r['dos_id']] = r
json.dump(list(seen.values()), open(sys.argv[3], 'w'))
open(sys.argv[3] + '.skipped', 'w').write('\n'.join(skipped))
print('got', len(seen), 'skipped', len(skipped), skipped[:40], file=sys.stderr)
