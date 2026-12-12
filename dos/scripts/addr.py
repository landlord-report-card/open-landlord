import re
A = {'STREET':'ST','AVENUE':'AVE','ROAD':'RD','DRIVE':'DR','PLACE':'PL','BOULEVARD':'BLVD','TERRACE':'TER','LANE':'LN','COURT':'CT','PLAZA':'PLZ','PARKWAY':'PKWY','HIGHWAY':'HWY','SUITE':'STE','FLOOR':'FL','NORTH':'N','SOUTH':'S','EAST':'E','WEST':'W','FIRST':'1ST','SECOND':'2ND','THIRD':'3RD','FOURTH':'4TH','FIFTH':'5TH'}
def naddr(a):
    a = (a or '').upper().replace('&', ' AND ')
    a = re.sub(r"[.'#,]", ' ', a); a = re.sub(r'[^A-Z0-9 /-]', ' ', a)
    a = ' '.join(A.get(t, t) for t in a.split())
    a = re.sub(r'\b(STE|SUITE|FL|RM|ROOM|UNIT|APT)\b.*$', '', a).strip()  # building-level key
    return a
