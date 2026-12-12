import json, sys, csv, collections, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from addr import naddr
d = json.load(open('match.json')); fil = json.load(open('dl/filings.json'))
corps = {}
for f in ['dl/corps_two.json', 'dl/corps_one.json']:
    for r in json.load(open(f)): corps[r['dos_id']] = r
ids = {m['dos_id'] for m in d['matches']}
owner_of = collections.defaultdict(set)
for m in d['matches']: owner_of[m['dos_id']].add(m['owner_norm'])
local = collections.defaultdict(lambda: {'ids': set(), 'names': collections.Counter(), 'raw': collections.Counter(), 'roles': set()})
def reg(i, a1, z, name, role):
    k = naddr(a1); z = (z or '')[:5]
    if not k or not z: return
    e = local[(k, z)]; e['ids'].add(i); e['raw'][a1.strip().upper()] += 1; e['roles'].add(role)
    if name: e['names'][name.strip().upper()] += 1
for i in ids:
    r = corps[i]
    reg(i, r.get('dos_process_address_1'), r.get('dos_process_zip'), r.get('dos_process_name'), 'process')
    reg(i, r.get('registered_agent_address_1'), r.get('registered_agent_zip'), r.get('registered_agent_name'), 'registered_agent')
for f in fil:
    if f.get('addr_type') in ('1', '2'):
        reg(f['corpid_num'], f.get('addr1'), f.get('zip5'), f.get('name'), 'process' if f['addr_type'] == '1' else 'registered_agent')
print(len(local), 'distinct building addresses', file=sys.stderr)
URL = 'https://data.ny.gov/resource/n9v6-gdp6.json'
def get(params):
    q = URL + '?' + urllib.parse.urlencode(params)
    for a in range(5):
        try: return json.load(urllib.request.urlopen(q, timeout=180))
        except Exception as e: time.sleep(3 * (a + 1))
    return None
def statewide(key):
    k, z = key; toks = k.split(); pref = ' '.join(toks[:2]) if len(toks) > 1 else toks[0]
    tot = 0; ok = True
    for p in ('dos_process', 'registered_agent'):
        rows = get({'$select': f'{p}_address_1 as a, count(*) as n', '$where': f"starts_with({p}_zip,'{z}') AND starts_with(upper({p}_address_1),'{pref.replace(chr(39), chr(39)*2)}')", '$group': f'{p}_address_1', '$limit': 50000})
        if rows is None: ok = False; continue
        tot_p = sum(int(r['n']) for r in rows if naddr(r.get('a')) == k)
        tot = max(tot, tot_p) if p == 'registered_agent' else tot_p if not tot else tot
        if p == 'dos_process': proc = tot_p
        else: ra = tot_p
    return key, (proc if ok else None), (ra if ok else None)
keys = sorted(local)
res = {}
with ThreadPoolExecutor(6) as ex:
    for i, (key, p, r) in enumerate(ex.map(statewide, keys)):
        res[key] = (p, r)
json.dump({'|'.join(k): {'proc_sw': v[0], 'ra_sw': v[1], 'ids': sorted(local[k]['ids']), 'owners': sorted({o for i in local[k]['ids'] for o in owner_of[i]}), 'names': local[k]['names'].most_common(5), 'raw': local[k]['raw'].most_common(1)[0][0], 'roles': sorted(local[k]['roles'])} for k, v in res.items()}, open('shared.json', 'w'))
print('done', file=sys.stderr)
