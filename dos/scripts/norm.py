import re
SUFFIX_MAP = [
    (r'\bL\s+L\s+C\b', 'LLC'), (r'\bL\s+L\s+P\b', 'LLP'), (r'\bL\s+P\b', 'LP'),
    (r'\bP\s+L\s+L\s+C\b', 'PLLC'),
    (r'\bLIMITED LIABILITY COMPANY\b', 'LLC'), (r'\bLIMITED LIABILITY CO\b', 'LLC'),
    (r'\bLIMITED LIABILITY PARTNERSHIP\b', 'LLP'), (r'\bLIMITED PARTNERSHIP\b', 'LP'),
    (r'\bCORPORATION\b', 'CORP'), (r'\bCOMPANY\b', 'CO'), (r'\bINCORPORATED\b', 'INC'),
    (r'\bLIMITED\b', 'LTD'),
]
def normalize(s):
    if s is None: return ''
    s = s.upper().replace('&', ' AND ')
    s = re.sub(r"[.'’`]", '', s)
    s = re.sub(r'[^A-Z0-9 ]', ' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    s = re.sub(r'^THE ', '', s)
    for p, r in SUFFIX_MAP:
        s = re.sub(p, r, s)
    return re.sub(r'\s+', ' ', s).strip()

BIZ = re.compile(r'\b(LLC|INC|CORP|CO|LTD|LP|LLP|PLLC|TRUST|TR|REALTY|PROPERTIES|PROPERTY|HOLDINGS|HOLDING|ASSOCIATES|ASSOC|ASSN|ASSOCIATION|ENTERPRISES|PARTNERS|PARTNERSHIP|MANAGEMENT|MGMT|GROUP|INVESTMENTS|INVESTORS|VENTURES|EQUITIES)\b')
def is_business(norm):
    return bool(BIZ.search(norm))

SUFFIXES = {'LLC','INC','CORP','CO','LTD','LP','LLP','PLLC'}
def core(norm):
    t = norm.split()
    while t and t[-1] in SUFFIXES: t.pop()
    return ' '.join(t)
