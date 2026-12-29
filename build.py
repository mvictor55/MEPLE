"""Builds the legislator site from MEPLE's own page and the 132nd Legislature's record.
   site/            what Netlify serves: MEPLE's page with the office added. Bill data is read from MEPLE through a proxy.
   netlify/functions/ask   Piney, copied from MEPLE with three changes (see below)."""
import json,os,re,shutil,datetime
H=os.path.dirname(os.path.abspath(__file__)); M=os.path.join(H,'..','meple'); P=M+'/site/data/'; O=H+'/site/'
j=lambda p:json.load(open(P+p))
os.makedirs(O+'office',exist_ok=True)
def put(p,o): json.dump(o,open(O+p,'w'),ensure_ascii=False,separators=(',',':'))
idx=j('bills/index.json'); coms={c['code']:c['name'] for c in j('committees.json')}
day=lambda s:(lambda d:f"{d:%B} {d.day}, {d.year}")(datetime.date.fromisoformat(s)) if s else ''
low=lambda r:r.replace('Ought To Pass As Amended','Ought to Pass as Amended').replace('Ought To Pass','Ought to Pass').replace('Ought Not To Pass','Ought Not to Pass')

def ending(b,d):
    """One or two plain sentences on how a bill that didn't pass ended, from its own record. No guesses."""
    lab=b['status_label']; acts=d.get('chamber_actions') or []; com=coms.get(b['committee_code'],b['committee_code'])
    def last(rx):
        for a in reversed(acts):
            if re.search(rx,a['action'],re.I): return a
    fin=day(b.get('final_date'))
    if re.search('Joint Rule 310',lab):
        v=[a for a in d.get('committee_actions') or [] if a['action']=='Voted']
        return f"The {com} Committee voted Ought Not to Pass{' on '+day(v[-1]['date'])+',' if v else ''} and reported it out unanimously."
    if re.search('ONTP',lab): return f"The Legislature accepted an Ought Not to Pass report on {fin}."
    if lab=='Died On Adjournment':
        a=last('SPECIAL APPROPRIATIONS TABLE')
        if a: return f"Placed on the Special Appropriations Table on {day(a['date'])}, where bills that cost money wait for funding. It died there when the Legislature adjourned."
        a=last('SPECIAL STUDY TABLE')
        if a: return f"Placed on the Special Study Table on {day(a['date'])}, where proposed studies wait for approval. It died there when the Legislature adjourned."
        a=last('SPECIAL HIGHWAY TABLE')
        if a: return f"Placed on the Special Highway Table on {day(a['date'])}. It died there when the Legislature adjourned."
        a=acts[-1]['action'] if acts else ''
        if re.search('possession of the Committee',a,re.I): return f"Still in the {com} Committee when the Legislature adjourned. The committee never reported it out."
        m=re.search('in possession of the (House|Senate)',a,re.I) or re.search('in the possession of the (House|Senate)',a,re.I)
        if m: return f"It was still in the {m[1].title()} when the Legislature adjourned."
        return "Died when the Legislature adjourned."
    if lab=='Died Between Houses': return f"The House and Senate took different positions and neither gave way. It died between them on {fin}."
    if re.search('Veto',lab): return f"Vetoed by the Governor. The veto was sustained on {fin}."
    if lab=='Leave to Withdraw': return f"Withdrawn. The committee granted leave to withdraw, reported {fin}."
    if re.search('Automatic Withdrawal',lab): return "Withdrawn automatically under Joint Rule 305.6."
    if re.search('Indefinitely',lab): return f"Indefinitely postponed on {fin}."
    if re.search('Failed',lab): return f"Failed its enactment vote on {fin}."
    return ''

ends={}; summ={}
for b in idx:
    d=j(f"bills/LD{b['ld']}.json"); summ[b['ld']]=((d.get('summary') or {}).get('text') or '').strip()
    if b['status']=='enacted': continue
    reps=[r for r in d.get('committee_reports') or [] if r.get('signer_count')]
    rc={}
    for r in d.get('roll_calls') or []:
        if r.get('yea') is None or re.search(r'^Reference\b',r['motion']): continue
        big=bool(re.search(r'\bAcc(ept)?\b|Enact|Passage|Veto|Indefinite|Recede|Insist|Adhere',r['motion'],re.I))
        if big or not rc.get(r['chamber'],[0]*7)[6]: rc[r['chamber']]=[r['date'],r['chamber'],r['motion'],r['yea'],r['nay'],r.get('result') or '',big]
    ends[b['ld']]={'e':ending(b,d),'c':', '.join(f"{r['signer_count']} {low(r['recommendation'])} ({r['label'].replace(' report','').lower() if 'ority' in r['label'] else r['label']})" for r in reps) if len(reps)>1 else '','v':[v[:6] for v in sorted(rc.values())]}
    assert ends[b['ld']]['e'],b
put('office/ends.json',ends); put('office/summaries.json',summ)
# Members and joint standing committee seats of the 133rd Legislature (rosters133.py reads the pages saved in raw133/)
import sys; sys.path.insert(0,H); import rosters133 as R
put('office/session.json',{'fetched':'2026-12-29','members':R.out,'committees':R.coms})

s=open(M+'/site/index.html',encoding='utf-8').read()
def rep(a,b,n=1):
    global s; assert s.count(a)==n,(a[:60],s.count(a)); s=s.replace(a,b)
rep('<title>MEPLE — The Maine Platform for Legislative Engagement</title>','<title>MEPLE for legislators</title>\n<meta name="robots" content="noindex">')
s=re.sub(r'<meta (property="og:|name="twitter:)[^>]*>\n','',s)
s=re.sub(r'<form name="transcript-correction".*?</form>\n','',s,flags=re.S)     # that form belongs to the public site
rep('else if(seg[0]==="about"){ html = viewAbout(); nav="about"; }','else if(seg[0]==="about"){ html = viewAbout(); nav="about"; }\n    else if(OFFICE.routes[seg[0]]){ html = await OFFICE.routes[seg[0]](params, seg); }')
rep('window.addEventListener("hashchange", ()=>render());\nloadCore().then(()=>{ setChrome(); render(); })','window.addEventListener("hashchange", ()=>render());\nloadCore().then(OFFICE.load).then(()=>{ setChrome(); OFFICE.chrome(); render(); })')
rep('<script>\n/* =====','<link rel="stylesheet" href="office.css">\n<script src="office.js"></script>\n<script>\n/* =====')
open(O+'index.html','w',encoding='utf-8').write(s)
for f in('office.js','office.css'): shutil.copy(H+'/src/'+f,O+f)

# Piney: MEPLE's server code with three changes. 1) It reads bill records from MEPLE instead of this site.
# 2) Vote counts: the data says yea and nay. 3) It checks every quoted passage against what the model was sent.
F=H+'/netlify/functions/ask/'; os.makedirs(F,exist_ok=True)
px=open(M+'/netlify/functions/ask/context.mjs',encoding='utf-8').read()
old='yes ${r.yeas ?? r.yes ?? "?"}, no ${r.nays ?? r.no ?? "?"}'; assert px.count(old)==1
open(F+'context.mjs','w',encoding='utf-8').write(px.replace(old,'yes ${r.yeas ?? r.yes ?? r.yea ?? "?"}, no ${r.nays ?? r.no ?? r.nay ?? "?"}'))
a=open(M+'/netlify/functions/ask/ask.mjs',encoding='utf-8').read()
def ar(x,y):
    global a; assert a.count(x)==1,(x[:50],a.count(x)); a=a.replace(x,y)
ar('// MEPLE "Ask about a bill" (pilot, open to everyone).','// MEPLE for legislators: "Ask about a bill". A copy of MEPLE\'s own function (github.com/mvictor55/MEPLE), made by build.py.\n// It reads bill records from MEPLE (ASK_DATA_ORIGIN, default https://me-ple.netlify.app) and keeps its own daily counts.')
ar('const origin = new URL(req.url).origin;','const origin = process.env.ASK_DATA_ORIGIN || "https://me-ple.netlify.app";')
ar('if (!ctx) { ctx = { stats }; send(','sent = messages.map(m => typeof m.content === "string" ? m.content : JSON.stringify(m.content)).join("\\n");\n          if (!ctx) { ctx = { stats }; send(')
ar('let out, used, ctx, why = "";','let out, used, ctx, why = "", sent = "";')
ar('cached: out.usage.prompt_tokens_details?.cached_tokens || 0 });','cached: out.usage.prompt_tokens_details?.cached_tokens || 0, quotes: quoteCheck(out.text, sent) });')
ar('async function getJson(url, optional = false) {','''// Every quoted passage of 25 characters or more in an answer should appear word for word in what the model was sent.
const flat = t => String(t || "").toLowerCase().replace(/[\\u2018\\u2019]/g, "'").replace(/[^a-z0-9']+/g, " ").trim();
export function quoteCheck(text, sent) {
  const q = [...String(text).matchAll(/[\\u201c"]([^\\u201d"\\n]{25,})[\\u201d"]/g)].map(m => m[1]), h = flat(sent);
  return { found: q.length, missing: q.filter(x => !h.includes(flat(x.replace(/\\s*\\[[^\\]]*\\]\\s*/g, " ")))).length };
}

async function getJson(url, optional = false) {''')
open(F+'ask.mjs','w',encoding='utf-8').write(a)
print('built',len(ends),'endings',os.path.getsize(O+'office/ends.json'),os.path.getsize(O+'office/summaries.json'))
