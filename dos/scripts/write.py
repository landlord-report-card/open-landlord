import json, csv, sys, re, os, collections
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from addr import naddr
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
d = json.load(open('match.json')); sh = json.load(open('shared.json')); fil = json.load(open('dl/filings.json'))
THRESH = 25
from norm import normalize
FIRM = re.compile(r'\b(ESQ|ESQUIRE|LAW|LAWYERS|ATTORNEYS?|LLP|PC|PA|PLLC|CPA|CPAS|ACCOUNTANTS?|LEGAL|LEGALINC|LEGALCORP|CORP SERVICE|CORPORATION SERVICE|CORPORATE SERVICES?|CORPORATE CREATIONS|SERVICE BUREAU|CSC|C T CORP|CT CORP|REGISTERED AGENTS?|AGENTS?|INCORP|INCORP SERVICES|NORTHWEST|UNITED STATES CORP|USACORP|COGENCY|BUSINESS FILINGS?|FILING|FILINGS|ZENBUSINESS|VCORP|LEXIS|MATTHEW BENDER|CAPITOL SERVICES|ACCUMERA|DOCUMENT SERVICES)\b')
HIGH = 500
rows = []
for k, v in sh.items():
    a, z = k.split('|'); sw = max(v['proc_sw'] or 0, v['ra_sw'] or 0)
    names = '; '.join(f'{n} ({c})' for n, c in v['names'])
    flag = 'Y' if any(FIRM.search(normalize(n)) for n, _ in v['names']) else ''
    tier = 'exclude' if (sw >= HIGH or flag) else 'review_not_excluded'
    if sw >= THRESH:
        rows.append({'address_key': a, 'zip5': z, 'example_address_line': v['raw'], 'statewide_active_entities_as_process_address': v['proc_sw'],
            'statewide_active_entities_as_registered_agent_address': v['ra_sw'], 'albany_matched_entities_at_address': len(v['ids']),
            'albany_matched_owners_at_address': len(v['owners']), 'address_roles_seen': ';'.join(v['roles']), 'top_addressee_names': names, 'agent_or_law_firm_name_flag': flag, 'tier': tier})
rows.sort(key=lambda r: (r['tier'] != 'exclude', -max(r['statewide_active_entities_as_process_address'] or 0, r['statewide_active_entities_as_registered_agent_address'] or 0)))
with open(f'{OUT}/shared-agent-addresses.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
shared = {(r['address_key'], r['zip5']) for r in rows if r['tier'] == 'exclude'}
def iskey(addrstr, z):
    return 'Y' if (naddr(addrstr), (z or '')[:5]) in shared else ''
corps = {}
for fn in ['dl/corps_two.json', 'dl/corps_one.json']:
    for r in json.load(open(fn)): corps[r['dos_id']] = r
fby = collections.defaultdict(list)
for x in fil: fby[x['corpid_num']].append(x)
out = []
for m in d['matches']:
    r = corps[m['dos_id']]; fl = fby.get(m['dos_id'], [])
    m = dict(m)
    m['process_address_is_shared_agent'] = iskey(r.get('dos_process_address_1'), r.get('dos_process_zip'))
    m['registered_agent_address_is_shared_agent'] = iskey(r.get('registered_agent_address_1'), r.get('registered_agent_zip')) if r.get('registered_agent_address_1') else ''
    hist = {}
    for x in sorted(fl, key=lambda x: x.get('date_filed', '')):
        if x.get('addr_type') in ('1', '2'):
            s = ', '.join(t for t in [x.get('name'), x.get('addr1'), x.get('addr2'), x.get('city'), x.get('state'), x.get('zip5')] if t)
            hist[('SOP' if x['addr_type'] == '1' else 'RA') + ': ' + s] = x.get('date_filed', '')[:10]
    m['filings_address_rows'] = len(fl)
    m['latest_filing_date'] = max((x.get('date_filed', '') for x in fl), default='')[:10]
    m['filed_process_and_agent_addresses_history'] = ' | '.join(f'{k} [{v}]' for k, v in hist.items())
    out.append(m)
out.sort(key=lambda x: (-int(x['owner_parcel_count']), x['owner_norm']))
with open(f'{OUT}/owner-dos-matches.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
near = sorted(d['near'], key=lambda x: (x['owner_norm'], -x['similarity']))
with open(f'{OUT}/near-misses.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(near[0]) + ['review_decision']); w.writeheader()
    for x in near: w.writerow({**x, 'review_decision': ''})
print(len(out), len(near), len(rows))
