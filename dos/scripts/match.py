import csv, json, sys, re, collections
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from norm import normalize, core
from rapidfuzz import fuzz, process
owners = list(csv.DictReader(open('owners.csv')))
corps = {}
for f in ['dl/corps_two.json', 'dl/corps_one.json']:
    for r in json.load(open(f)): corps[r['dos_id']] = r
for r in corps.values():
    r['_norm'] = normalize(r.get('current_entity_name')); r['_core'] = core(r['_norm'])
by_norm = collections.defaultdict(list); by_core = collections.defaultdict(list); by_first = collections.defaultdict(list)
for r in corps.values():
    if not r['_norm']: continue
    by_norm[r['_norm']].append(r); by_core[r['_core']].append(r)
    by_first[r['_norm'].split()[0]].append(r)
ABBR = {'STREET':'ST','AVENUE':'AVE','ROAD':'RD','DRIVE':'DR','PLACE':'PL','BOULEVARD':'BLVD','TERRACE':'TER','LANE':'LN','COURT':'CT','NORTH':'N','SOUTH':'S','EAST':'E','WEST':'W','APARTMENTS':'APTS','ASSOCIATES':'ASSOC','ASSOCIATION':'ASSN','MANAGEMENT':'MGMT','PROPERTIES':'PROP','PROPERTY':'PROP','HOLDING':'HOLDINGS','TRUST':'TR','DEVELOPMENT':'DEV','ENTERPRISES':'ENT','INVESTMENTS':'INV','SAINT':'ST','MOUNT':'MT','FIRST':'1ST','SECOND':'2ND','THIRD':'3RD'}
def canon(c): return ' '.join(ABBR.get(t, t) for t in c.split())
digits = lambda s: re.findall(r'\d+', s)
def addr(r, p):
    parts = [r.get(f'{p}_address_1'), r.get(f'{p}_address_2'), r.get(f'{p}_city'), r.get(f'{p}_state'), r.get(f'{p}_zip')]
    return ', '.join(x.strip() for x in parts if x and x.strip())
matches, near = [], []
matched = set()
for o in owners:
    n = o['owner_norm']
    if n in by_norm:
        matched.add(n); hits = by_norm[n]
        for r in hits:
            matches.append({'owner_name': o['owner_raw'], 'owner_norm': n, 'owner_parcel_count': o['parcel_count'], 'owner_sources': o['sources'],
                'dos_id': r['dos_id'], 'dos_entity_name': r.get('current_entity_name',''), 'entity_type': r.get('entity_type',''),
                'initial_filing_date': (r.get('initial_dos_filing_date') or '')[:10], 'jurisdiction': r.get('jurisdiction',''), 'county': r.get('county',''),
                'process_name': r.get('dos_process_name',''), 'process_address': addr(r, 'dos_process'),
                'registered_agent_name': r.get('registered_agent_name',''), 'registered_agent_address': addr(r, 'registered_agent'),
                'ambiguous_multiple_dos_ids': 'Y' if len(hits) > 1 else ''})
        continue
    c = core(n); cc = canon(c); cands = {}
    def add(r, kind, score):
        prev = cands.get(r['dos_id'])
        if not prev or prev[1] < score: cands[r['dos_id']] = (kind, score, r)
    for r in by_core.get(c, []): add(r, 'suffix_only', round(fuzz.ratio(n, r['_norm']), 1))
    pool = by_first.get(n.split()[0], [])
    for r in pool:
        if r['dos_id'] in cands: continue
        rc = r['_core']
        if digits(rc) != digits(c): continue
        if canon(rc) == cc:
            same = canon(r['_norm']) == canon(n)
            add(r, 'abbreviation_only' if same else 'abbreviation_and_suffix', 100.0 if same else round(fuzz.ratio(canon(n), canon(r['_norm'])), 1)); continue
        if len(o['owner_raw']) >= 26 and r['_norm'].startswith(n) and len(r['_norm']) > len(n):
            add(r, 'owner_name_truncated', round(fuzz.ratio(n, r['_norm'][:len(n)]), 1)); continue
        s = fuzz.ratio(cc, canon(rc))
        if s >= 90 and abs(len(cc.split()) - len(canon(rc).split())) <= 1: add(r, 'spelling', round(s, 1))
    ranked = sorted(cands.values(), key=lambda x: (-x[1], x[0]))[:5]
    for kind, score, r in ranked:
        near.append({'owner_name': o['owner_raw'], 'owner_norm': n, 'owner_parcel_count': o['parcel_count'],
            'dos_id': r['dos_id'], 'dos_entity_name': r.get('current_entity_name',''), 'dos_norm': r['_norm'],
            'difference_type': kind, 'similarity': score, 'name_ratio_full': round(fuzz.ratio(n, r['_norm']), 1),
            'entity_type': r.get('entity_type',''), 'initial_filing_date': (r.get('initial_dos_filing_date') or '')[:10],
            'process_address': addr(r, 'dos_process'), 'candidates_for_owner': len(cands)})
json.dump({'matches': matches, 'near': near, 'n_owners': len(owners), 'n_matched': len(matched)}, open('match.json', 'w'))
print(len(owners), 'owners;', len(matched), 'exact;', len(matches), 'rows;', len({x['owner_norm'] for x in near}), 'owners w/ near-miss;', len(near), 'near rows')
print(collections.Counter(x['difference_type'] for x in near))
