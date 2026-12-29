"""The 133rd Legislature's members and joint standing committee seats, from legislature.maine.gov (fetched Dec 29, 2026):
   raw133/house.csv    /house/Home/ExportActiveMembers?format=csv
   raw133/senate.html  /senate/district-listing/9526
   raw133/joint.html   /house/Committees/CommitteeMembersJoint
Each member is matched to their 132nd record in MEPLE where they have one, so returning members keep their bills."""
import csv,json,re,html,os,unicodedata
H=os.path.dirname(os.path.abspath(__file__)); P=os.path.join(H,'..','meple','site','data')
old=json.load(open(P+'/legislators.json')); oldcoms={c['name']:c['code'] for c in json.load(open(P+'/committees.json'))}
# The 133rd renamed three committees and moved subjects between them (Joint Rules of the 133rd; House "Committee Subject Matter" page).
NEW={'Governance and Elections':('GE',['SLG','VLA'],"New in 2027. It takes State and Local Government's subjects and election law from Veterans and Legal Affairs, so both committees' 2025–26 bills are shown. Veterans and Legal Affairs' alcohol, cannabis, gambling and veterans bills now belong to Veterans and Business Affairs."),
     'Housing and Community Planning':('HCP',['HED'],"New in 2027. It keeps the housing and land use subjects of Housing and Economic Development, whose 2025–26 bills are shown. That committee's economic development bills now belong to Veterans and Business Affairs."),
     'Veterans and Business Affairs':('VBA',['VLA','HED'],"New in 2027. It takes alcohol, cannabis, gambling and veterans from Veterans and Legal Affairs and economic development from Housing and Economic Development, so both committees' 2025–26 bills are shown. Election bills now belong to Governance and Elections, and housing bills to Housing and Community Planning.")}
def plain(s): return ''.join(c for c in unicodedata.normalize('NFKD',s) if not unicodedata.combining(c)).lower()
SUF=re.compile(r',?\s+(jr|sr|ii|iii|iv)\.?$',re.I)
def parts(name):          # "First M. Last Jr." -> (last, first)
    n=SUF.sub('',re.sub(r'"[^"]*"|\([^)]*\)','',name).strip()); t=n.split()
    return plain(t[-1]),plain(t[0])
def txt(x): return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',x))).strip()
members=[]
for r in csv.DictReader(open(H+'/raw133/house.csv',encoding='utf-8-sig')):
    members.append({'name':r['Name'].strip(),'chamber':'House','district':r['District'].strip(),'party':r['Party'][:1],'place':r['Residence'].strip(),'position':'' if r['Position'].strip()=='Ex Officio' else r['Position'].strip()})
s=open(H+'/raw133/senate.html',encoding='utf-8',errors='replace').read()
for d,name,pc in re.findall(r'District\s+(\d+)\s*<a[^>]*>\(Map\)</a>\s*-\s*<a[^>]*>\s*Senator(?:\s|&nbsp;)+(.*?)</a>(.*?)</p>',s,flags=re.S):
    name=re.sub(r'\.(?=[A-Z])','. ',html.unescape(name).replace('\xa0',' '))
    m=re.search(r'\(([DRIU])[^-]*-\s*([^)<]+)',txt(pc)); members.append({'name':txt(name),'chamber':'Senate','district':d,'party':m[1] if m else '','place':(m[2].strip()+' County') if m else '','position':''})
key={}
for m in members: key.setdefault((m['chamber'],)+parts(m['name']),[]).append(m)
# match to the 132nd record: same last and first name; else same last name and first initial, if only one such person
oldkey={}
for L in old: oldkey.setdefault(parts(L['name'])[0],[]).append(L)
NICK={('faulkingham','billy'):'william'}
SAME={('gattine','drew'):'Andrew Gattine',('ray','michael'):'D. Ray'}      # same person, same town, name written differently
for m in members:
    last,first=parts(m['name']); first=NICK.get((last,first),first); c=oldkey.get(last,[])
    hit=[L for L in c if parts(L['name'])[1]==first] or [L for L in c if parts(L['name'])[1][:1]==first[:1]]
    if (last,first) in SAME: hit=[L for L in old if L['name']==SAME[(last,first)]]
    m['old']=hit[0]['id'] if len(hit)==1 else None; m['why']='' if len(hit)==1 else ('none' if not c else 'check: '+', '.join(L['name'] for L in c))
used={}
for m in members:
    if m['old']: used.setdefault(m['old'],[]).append(m['name'])
dups={k:v for k,v in used.items() if len(v)>1}
# committee seats
j=open(H+'/raw133/joint.html',encoding='utf-8',errors='replace').read(); cards=re.split(r'<div class="card shadow-sm mb-4" id="committee-(\d+)">',j)[1:]
coms=[]; missing=[]
for i in range(0,len(cards),2):
    body=cards[i+1]; cname=txt(re.search(r'<h3.*?</h3>',body,re.S)[0])
    if cname in NEW: code,frm,note=NEW[cname]
    elif cname in oldcoms: code,frm,note=oldcoms[cname],[oldcoms[cname]],''
    else: continue                     # joint select and oversight committees: no bills are referred to them
    coms.append({'code':code,'name':cname,'from':frm,'note':note})
    for card in re.split(r'<div class="col-12 col-md-6 col-lg-4">',body)[1:]:
        t=txt(card).replace('Back to Top','').strip(); sen=t.startswith('Senator'); t=re.sub(r'^Senator\s+','',t)
        role='Chair' if t.startswith('Chair') else 'Ranking Member' if t.startswith('Ranking Member') else ''
        t=re.sub(r'^(Chair|Ranking Member)\s+','',t); g=re.match(r'(.*?)\s+([DRIUT])\s+(.*?)\s+(?:View|Senate) Profile',t); nm=g[1]      # "Sayre, Daniel"
        last,rest=nm.split(',',1); last=plain(SUF.sub('',last).split()[-1]); first=plain(SUF.sub('',rest).split()[0])
        if g[2]=='T' and ('House',last,first) not in key:      # tribal representatives are not in the House export
            tm={'name':f"{rest.strip()} {last.title()}",'chamber':'House','district':'','party':'T','place':g[3],'position':'Tribal representative','old':None,'why':''}
            hit=[L for L in oldkey.get(last,[]) if parts(L['name'])[1]==first]; tm['old']=hit[0]['id'] if len(hit)==1 else None
            members.append(tm); key[('House',last,first)]=[tm]
        c=key.get(('Senate' if sen else 'House',last,first)) or [m for (ch,l,f),v in key.items() for m in v if ch==('Senate' if sen else 'House') and l==last and f[:1]==first[:1]]
        if len(c)!=1: missing.append((cname,nm,len(c))); continue
        ch='Senate' if sen else 'House'
        c[0].setdefault('coms',[]).append({'code':code,'role':(ch+' chair') if role=='Chair' else 'Ranking member' if role else ''})
out=[]
for m in members:
    last,first=parts(m['name']); out.append({'id':m['old'] or f"n-{m['chamber'][0].lower()}-{last}-{first}",'old':m['old'],'name':m['name'],'chamber':m['chamber'],'district':m['district'],'party':m['party'],'place':m['place'],'position':m['position'],'coms':m.get('coms',[])})
assert len({o['id'] for o in out})==len(out)
coms.sort(key=lambda c:c['name'])
if __name__=='__main__':
    print(len(members),'members:',sum(m['chamber']=='House' for m in members),'House,',sum(m['chamber']=='Senate' for m in members),'Senate')
    print('returning',sum(1 for m in members if m['old']),'new',sum(1 for m in members if not m['old']),'| committees',len(coms),'| seats',sum(len(o['coms']) for o in out),'| no joint committee:',[o['name'] for o in out if not o['coms']])
    print('seat not placed:',missing); print('one old record matched twice:',dups)
    print('to check by hand:',[(m['name'],m['chamber'],m['place'],m['why']) for m in members if m['why'].startswith('check')])
    cross=[(m['name'],m['chamber'],next(L['chamber'] for L in old if L['id']==m['old'])) for m in members if m['old'] and next(L['chamber'] for L in old if L['id']==m['old'])!=m['chamber']]
    print('changed chamber:',cross)
    print([o for o in out if 'Sayre' in o['name']])
