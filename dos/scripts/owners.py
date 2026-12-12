import csv, sys, collections
sys.path.insert(0, '' + __import__('os').path.dirname(__import__('os').path.abspath(__file__)) + '')
from norm import normalize, is_business
R='data/'
names = collections.defaultdict(lambda: {'raw': collections.Counter(), 'parcels': set(), 'src': set()})
for r in csv.DictReader(open(R+'tolemi-export1683908475899.csv', encoding='utf-8-sig')):
    for i in range(1,5):
        v = r.get(f'Owner_{i}') or ''
        n = normalize(v)
        if n and is_business(n):
            d = names[n]; d['raw'][v.strip()] += 1; d['parcels'].add(r['Parcel ID']); d['src'].add('tolemi')
for r in csv.DictReader(open(R+'albany_owner_groups_with_properties_2023_03_23.csv', encoding='utf-8-sig')):
    v = r['name']; n = normalize(v)
    if n and is_business(n):
        d = names[n]; d['raw'][v.strip()] += 1; d['parcels'].add(r['parcel_id']); d['src'].add('groups')
print(len(names), file=sys.stderr)
w = csv.writer(open(sys.argv[1], 'w', newline=''))
w.writerow(['owner_norm','owner_raw','parcel_count','sources'])
for n, d in sorted(names.items()):
    w.writerow([n, d['raw'].most_common(1)[0][0], len(d['parcels']), ';'.join(sorted(d['src']))])
