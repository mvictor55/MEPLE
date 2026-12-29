from playwright.sync_api import sync_playwright
import sys
U='http://127.0.0.1:8130/'
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/google-chrome',args=['--no-sandbox']); cx=b.new_context(viewport={'width':1280,'height':860}); cx.grant_permissions(['clipboard-read','clipboard-write']); pg=cx.new_page(); errs=[]
    pg.on('pageerror',lambda e:errs.append('PAGE '+str(e)[:300])); pg.on('response',lambda r:r.status>=400 and errs.append(f'{r.status} {r.url}')); pg.on('console',lambda m:m.type=='error' and errs.append(m.text[:200]))
    sh=lambda n,f=True:(pg.wait_for_timeout(400),pg.screenshot(path=f'dev/s/{n}.png',full_page=f))
    pg.goto(U); pg.wait_for_timeout(2500); print('hash',pg.evaluate('location.hash'),'|',pg.inner_text('#ribbon'),'|',pg.inner_text('#hdr-cta')); sh('1pick')
    pg.fill('#o-name','zzz'); print(pg.inner_text('#o-names')); pg.fill('#o-name','sayre'); print(pg.inner_text('#o-names').replace('\n',' ')); pg.click('#o-names button')
    pg.wait_for_timeout(800); print(pg.inner_text('.d-offhead').replace('\n',' | ')); print(pg.inner_text('#o-mine > p'))
    print('rows',len(pg.query_selector_all('#o-mine > .o-bill')),'| co:',pg.inner_text('.o-co summary'))
    for t in pg.query_selector_all('#o-mine > .o-bill'): print('  ',t.query_selector('.ld').inner_text(),'::',t.query_selector('.o-why').inner_text())
    pg.click('#o-mine > .o-bill:has-text("LD 1740") button'); pg.click('#o-mine > .o-bill:has-text("LD 1942") button'); pg.fill('#o-notes','Ask Appropriations early.')
    print(pg.inner_text('#o-list ol').replace('\n',' | ')); pg.click('text=Copy the list'); pg.wait_for_timeout(300); print('CLIP>>',pg.evaluate('navigator.clipboard.readText()')); print('mailto len',len(pg.evaluate('OFFICE.mailto()')))
    sh('2file')
    pg.click('.d-chips button:has-text("Net energy billing")'); pg.wait_for_timeout(1500); print(pg.inner_text('#o-res > p')); print('res rows',len(pg.query_selector_all('#o-res .o-bill')))
    pg.click('text=Show 15 more'); pg.wait_for_timeout(300); print('after more',len(pg.query_selector_all('#o-res .o-bill')))
    pg.fill('#o-find',''); pg.select_option('.o-find select','TAX'); pg.wait_for_timeout(600); print(pg.inner_text('#o-res > p'))
    pg.fill('#o-find','open space'); pg.wait_for_timeout(800); print(pg.inner_text('#o-res > p')); sh('3search')
    pg.fill('#o-find','qqqq'); pg.wait_for_timeout(600); print(pg.inner_text('#o-res'))
    pg.click('nav.tabs >> text=Brief me on a bill'); pg.wait_for_timeout(500); print(pg.inner_text('#o-picks').replace('\n',' | ')[:300]); pg.fill('#o-pick','810'); print(pg.inner_text('#o-picks').replace('\n',' | ')[:200]); pg.fill('#o-pick','heat pump'); print(pg.inner_text('#o-picks').replace('\n',' | ')[:200]); sh('4picker')
    pg.fill('#o-pick','1740'); pg.press('#o-pick','Enter'); pg.wait_for_timeout(1500); print(pg.inner_text('#o-rec').replace('\n',' | ')); print('GEN:',pg.inner_text('#o-gen').replace('\n',' | ')); sh('5brief0')
    pg.click('text=Write the briefing'); pg.wait_for_timeout(1300); print('WAIT:',pg.inner_text('#o-gen')); pg.wait_for_selector('#o-gen h4',timeout=20000); print('GEN:',pg.inner_text('#o-gen').replace('\n',' | ')); print('META:',pg.inner_text('#o-genmeta')); print('cites',[a.get_attribute('href')[:60] for a in pg.query_selector_all('#o-gen a.cite')])
    pg.fill('#o-fuq','Who opposed it?'); pg.click('#o-fuform button'); pg.wait_for_timeout(4500); print('FU:',pg.inner_text('#o-fu').replace('\n',' | ')); sh('6brief')
    pg.reload(); pg.wait_for_timeout(2500); print('after reload GEN kept:',pg.inner_text('#o-gen')[:60].replace('\n',' '),'| META:',pg.inner_text('#o-genmeta')[:80]); print('ACTS:',pg.inner_text('#o-genacts'))
    pg.click('text=Write it again'); pg.wait_for_timeout(600); pg.wait_for_selector('#o-genacts button',timeout=20000); pg.wait_for_timeout(500); print('ACTS after 3rd q:',pg.inner_html('#o-genacts')[:200],'| META:',pg.inner_text('#o-genmeta')[-90:],'| form hidden',pg.evaluate("document.getElementById('o-fuform').hidden"))
    pg.goto(U+'#/office?tab=brief&ld=926'); pg.wait_for_timeout(1500); print('LIMIT:',pg.inner_text('#o-gen').replace('\n',' | '))
    pg.goto(U+'#/office?tab=brief&ld=99999'); pg.wait_for_timeout(600); print(pg.inner_text('.empty'))
    pg.goto(U+'#/bill/1740'); pg.wait_for_timeout(2000); print('bill page h1:',pg.inner_text('h1')[:80]); sh('7bill',False)
    pg.goto(U+'#/office'); pg.wait_for_timeout(800); print('list kept:',pg.inner_text('#o-list ol').replace('\n',' | ')[:160],'| notes:',pg.input_value('#o-notes'))
    pg.click('text=Not you? Change'); pg.wait_for_timeout(400); pg.click("text=I'm new this session"); pg.wait_for_timeout(600); print(pg.inner_text('.d-offhead').replace('\n',' | ')); print(pg.inner_text('#o-mine')); print(pg.inner_text('#o-list')); sh('8new')
    pg.click('nav.tabs >> text=Brief me on a bill'); pg.wait_for_timeout(400); print('new picks:',pg.inner_text('#o-picks').replace('\n',' | ')[:200])
    pg.click('nav.tabs >> text=Before you file'); pg.click('text=Not you? Change'); pg.fill('#o-name','baldacci'); pg.click('#o-names button'); pg.wait_for_timeout(800); print(pg.inner_text('.d-offhead').replace('\n',' | ')); print(pg.inner_text('#o-mine > p')); print('his list empty:',pg.inner_text('#o-list')[:60])
    pg.set_viewport_size({'width':390,'height':800})
    for n,h in [('m1','#/office'),('m2','#/office?tab=brief'),('m3','#/office?tab=brief&ld=1740')]:
        pg.goto(U+h); pg.wait_for_timeout(1200); sh(n); print(n,'overflow',pg.evaluate('document.documentElement.scrollWidth-innerWidth'))
    pg.click('text=Not you? Change') if pg.query_selector('text=Not you? Change') else None
    pg.wait_for_timeout(600); sh('m0'); print('m0 overflow',pg.evaluate('document.documentElement.scrollWidth-innerWidth'))
    print('errors',errs)
