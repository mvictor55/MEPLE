from playwright.sync_api import sync_playwright
U='http://127.0.0.1:8130/'
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/google-chrome',args=['--no-sandbox']); cx=b.new_context(viewport={'width':1280,'height':900}); cx.grant_permissions(['clipboard-read','clipboard-write']); pg=cx.new_page(); errs=[]
    pg.on('pageerror',lambda e:errs.append('PAGE '+str(e)[:300])); pg.on('response',lambda r:r.status>=400 and errs.append(f'{r.status} {r.url}')); pg.on('console',lambda m:m.type=='error' and errs.append(m.text[:200]))
    sh=lambda n,f=False:(pg.wait_for_timeout(400),pg.screenshot(path=f'dev/s/{n}.png',full_page=f))
    def pick(q,i=0):
        if pg.query_selector('text=Not you? Change'): pg.click('text=Not you? Change'); pg.wait_for_timeout(300)
        pg.fill('#o-name',q); print('  names:',pg.inner_text('#o-names').replace('\n',' | ')[:260]); pg.click(f'#o-names button >> nth={i}'); pg.wait_for_timeout(700)
        print('  HEAD:',pg.inner_text('.d-offhead > div').replace('\n',' | ')); print('  SUB:',pg.inner_text('.o-sub').replace('\n',' | '))
    pg.goto(U); pg.wait_for_timeout(2500); print(pg.inner_text('.d-form .src')[:120])
    pick('sayre'); print('  mine:',pg.inner_text('#o-mine > p')); print('  notes box present:',bool(pg.query_selector('#o-notes')))
    pg.click('#o-mine .o-bill:has-text("LD 1740") button'); pg.click('text=Copy the list'); pg.wait_for_timeout(300); print('CLIP>>',pg.evaluate('navigator.clipboard.readText()')[:330].replace('\n',' / ')); print('  side:',pg.inner_text('#o-side').replace('\n',' | ')[:330])
    pg.click('.o-sub button:has-text("Criminal")'); pg.wait_for_timeout(700); print('  CJPS:',pg.inner_text('#o-res > p')[:120])
    pick('boyer')
    pg.click('.o-sub button:has-text("Governance")'); pg.wait_for_timeout(900); print('  GE h2:',pg.inner_text('#o-pane h2'),'| note:',pg.inner_text('.o-note')[:150]); print('  GE:',pg.inner_text('#o-res > p')[:230]); print('  foot:',pg.inner_text('#o-pane .panel > .src')[:140]); sh('c1')
    pg.fill('#o-find','ranked choice'); pg.wait_for_timeout(900); print('  rcv:',pg.inner_text('#o-res > p')[:160])
    pick('orestis'); print('  mine:',pg.inner_text('#o-mine')[:200]); pg.click('text=Change my committees'); print('  coms list:',len(pg.query_selector_all('.o-coms input')),'checked',len(pg.query_selector_all('.o-coms input:checked')))
    pg.click('nav.tabs >> text=Brief me on a bill'); pg.wait_for_timeout(400); print('  new picks:',pg.inner_text('#o-picks')[:80].replace('\n',' | '))
    pick('fecteau'); print('  mine:',pg.inner_text('#o-mine > p')[:90])
    pick('newell'); 
    pg.click('text=Not you? Change'); pg.click('text=Continue without a name'); pg.wait_for_timeout(500); print('anon HEAD:',pg.inner_text('.d-offhead > div').replace('\n',' | '),'| SUB:',pg.inner_text('.o-sub').replace('\n',' | '),'| mine:',pg.inner_text('#o-mine')[:60])
    pg.set_viewport_size({'width':390,'height':800}); pg.goto(U+'#/office'); pg.wait_for_timeout(1000); print('m overflow',pg.evaluate('document.documentElement.scrollWidth-innerWidth'))
    print('errors',errs)
