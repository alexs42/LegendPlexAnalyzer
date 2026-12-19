"""Capture snap23 at the exact picture aperture. All times and pointers are browser observations."""
import base64, hashlib, io, json, os, re, signal, subprocess as sp, sys, time
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright
from model_check import S, _last_check
import legendplex_analyzer

v=Path.cwd()
home=v/'run/v5'
app=(v/'../snap23').resolve()
assert Path(legendplex_analyzer.__file__).resolve().is_relative_to(app)
scene=sys.argv[1]
assert scene in ('joint','opening','reason','finish','setup','plate','demo','intake','tour','gates','curves','results','split','closing','shift')
s=S.load()
assert s['provider']=='openai_compatible' and s[s['provider']]['url'].rstrip('/')=='http://127.0.0.1:18010/v1'
check=_last_check(s)
assert check and check['summary']['images']['answers']==24 and check['summary']['images']['found']>0, 'Run model_check.py first'
stamp=time.strftime('%Y%m%d_%H%M%S')+'_'+scene
out=v/'recordings'/os.getenv('TAKE5','v5_'+stamp)
assert out.parent==v/'recordings' and out.name.startswith('v5_')
out.mkdir()
sessions=home/'sessions'/stamp
downloads=home/'downloads'/stamp
downloads.mkdir(parents=True)
(out/'sessions.txt').write_text(stamp+'\n')
print('Capture',out.name, 'session',stamp)
pointer=[120,910]
# Match the model substring only, including the parts in the response metadata.
# Text ranges preserve all other words, line boxes, provider and check results.
def privacy(page):
    page.add_style_tag(content='::highlight(identifier) { color: transparent; background-color: #8495ac; }')
    page.evaluate("""model=>{
      const ids=new Set([model]);
      function mark() {
        const current=document.querySelector('.ah-model .mono')?.textContent;
        if(current && current!=='auto') ids.add(current);
        const ranges=[];
        const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
        for(let node;node=walker.nextNode();){
          for (const id of ids){
            if (!id || id==='auto') continue;
            let start=0;
            while((start=node.data.indexOf(id,start))>=0){
              const range=new Range();
              range.setStart(node,start); start+=id.length; range.setEnd(node,start);
              ranges.push(range);
            }
          }
        }
        CSS.highlights.set('identifier',new Highlight(...ranges));
      }
      new MutationObserver(mark).observe(document.body,{childList:true,subtree:true,characterData:true});
      mark()
    }""",check['model'])
def safe_text():
    txt=L('body').inner_text()
    assert not re.search(r'/home/|/mnt/|not (?:been )?checked (?:yet|this model)',txt,re.I),'unsafe slate'
    if L('.brand-words').count():
        assert L('.brand-words').inner_text()=='StanicLab · LegendPlex Analyzer'
        assert L('.brand-mark').evaluate('e=>e.complete&&e.naturalWidth>0')
    if L('.assistant').count():
        assert 'Model check:' in L('.ah-check').inner_text()
        assert p.evaluate("CSS.highlights.get('identifier').size")>0
    return txt.replace(check['model'],'[model]')
def shot(k,wait=.27):
    pause(wait)
    p.evaluate('document.fonts.ready')
    if L('#folder-path').count():assert L('#folder-path').input_value().startswith('~/data/plates/')
    text=safe_text()
    fn=out/k
    b=p.screenshot(path=str(fn)+'.png',caret='initial')
    im=Image.open(io.BytesIO(b))
    assert im.size==(3840,2032)
    im.resize((960,508),Image.Resampling.LANCZOS).save(str(fn)+'.jpg',quality=95,subsampling=0)
    items=info('.brand-words,.start-lab,.start-hero,.start-strip,.start-choices,.drop-zone,.app-version,.choice,.start-strip figure,button,input,select,textarea,summary,canvas,article,.fb-head,.fb-value,.fb-earlier,.fb-current,.fb-reading,.fb-subhead,.fb-source,.exchange>*,.sent img,.panel,.guidance,.chain,.rep-mean,.well,.map-well,.cell,.res-cell,aside,svg[role=img]')
    lines=p.evaluate("""()=>{const els=[...document.querySelectorAll('article.exchange .answer')];let rows=[];
      if(els.length){
        const w=document.createTreeWalker(els.at(-1),NodeFilter.SHOW_TEXT);
        for(let n;n=w.nextNode();){
          const r=new Range();r.selectNodeContents(n);
          for(let i=0;i<n.length;i++){
            r.setStart(n,i);r.setEnd(n,i+1);const b=r.getBoundingClientRect();
            if(!b.width)continue;
            let last=rows.at(-1);
            if(!last || Math.abs(last[1]-b.top/2)>2)rows.push(last=[b.x/2,b.y/2,0,b.bottom/2,'',[]]);
            last[2]=b.right/2; last[4]+=n.data[i]; last[5].push(+((b.x/2).toFixed(2)));
          }
        }
      }return rows}""")
    data=dict(pointer=pointer,text=text,elements=items,lines=lines)
    Path(str(fn)+'.json').write_text(json.dumps(data,ensure_ascii=False,indent=1).replace(check['model'],'[model]'))
    print(k,pointer)
def pause(t=.6): p.wait_for_timeout(t*1000)
def L(q):
    if not isinstance(q,str): return q
    return (p.get_by_text(q[1:],exact=True) if q.startswith('=') else p.locator(q)).first
def rect(q):
    return [round(y,1) for y in L(q).bounding_box().values()]
def click(q):
    global pointer
    a=L(q);a.scroll_into_view_if_needed()
    x,y,w,h=rect(a)
    pointer=[round(x+w*.5,1),round(y+h*.5,1)]
    p.mouse.move(*pointer,steps=15)
    a.click(timeout=12000)
    pause(.38)
def see(q='body',n=2800):
    print(L(q).inner_text()[:n])
def info(q='button'):
    return p.locator(q).evaluate_all('''els=>els.map(e=>{const b=e.getBoundingClientRect();return [e.getAttribute("class"),e.getAttribute("aria-label")||e.title||"", (e.innerText||e.textContent||"").slice(0,180),...[b.x,b.y,b.width,b.height].map(Math.round)]}).filter(a=>a[5]&&a[6]&&a[3]<1920&&a[4]<1016&&a[4]+a[6]>0)''')
def show(q='button',keyword=''):
    for row in info(q):
        if keyword.lower() in str(row).lower(): print(*row)
def go(q,k='',wait=.48):
    click(q)
    if k:shot(k,wait)
def answer(k):
    p.wait_for_selector('.exchange',timeout=12000)
    p.wait_for_selector('.status-line',state='hidden',timeout=480000)
    pause(.55)
    print(p.locator('.exchange').last.inner_text()[:1400].replace(check['model'],'[model]'))
    shot(k)
def new():
    if L('=New conversation').count():click('=New conversation')
def scroll(q,t=0):
    L(q).evaluate('(e,t)=>e.scrollTop=t',t);pause(.35)
def start():
    if L('a.brand-name').count():click('a.brand-name')
    p.wait_for_selector('#folder-path')
    pause(.8);L('#folder-path').fill('~/data/plates/');pause(.6)
def folder(k,record=False):
    if record:message('path','~/data/plates/'+k,5.5,'#folder-path')
    else:L('#folder-path').fill('~/data/plates/'+k);pause(.55)
    click('button[type=submit]')
    plate()
def plate():
    p.wait_for_selector('.app .topbar',timeout=90000);pause(1.25)
def nav(w,k=''):go(f'.well[aria-label^="{w},"]',k)
def step(name,k='',wait=.55):go('.step:has-text("'+name+'")',k,wait)
def toggle(k=''):go('button.switch',k)
def lastat(q,offset=0):
    p.locator(q).last.evaluate('''(e,n)=>{const a=document.querySelector('.assist-body'); a.scrollTop+=e.getBoundingClientRect().y-a.getBoundingClientRect().y-n}''',offset);pause(.38)
clock=time.monotonic
def position(q):
    if isinstance(q,tuple):return [round(c*2,2) for c in q]
    x,y,w,h=rect(q)
    return [round(x+w/2,2),round(y+h/2,2)]
def fly(q):
    global pointer
    pointer=position(q);p.mouse.move(*pointer,steps=3)
def clean():safe_text()
def roll(k,d,points=(),tap=None,keys=None,live=False,settle=.32):
    """Film a real-time browser pass, optionally across a mouse down/up or string of keystrokes."""
    global pointer
    pause(settle)
    clean()
    frames=out/'live'
    frames.mkdir(exist_ok=True)
    a=[];events=[];inputs=[]
    if tap:
        assert live
        qt=position(tap[1]); points=list(points)+[(tap[0]-.32,tap[1])]
    if keys:
        inp,phrase,start,stop=keys
        field=L(inp)
        field.fill('')
        inputs=[(start+(stop-start)*i/(len(phrase)-1),c) for i,c in enumerate(phrase)]
    path=[(0,pointer)]+sorted([(t,position(q)) for t,q in points])
    def at(t):
        t0,xy=path[0]
        for t1,end in path[1:]:
            if t<=t1:
                f=max(0,min(1,(t-t0)/max(.001,t1-t0)))
                return [round(i+(j-i)*f*f*(3-2*f),1) for i,j in zip(xy,end)]
            t0,xy=t1,end
        return xy
    speed=1 if live or keys else 3.1
    start=clock();last=-1;done=False
    while True:
        t=(clock()-start)*speed
        pointer=at(t)
        p.mouse.move(*pointer)
        if tap and not done and t>=tap[0]:
            p.mouse.move(*qt)
            p.mouse.down()
            events.append([clock()-start,'down',qt])
            pause(.085)
            p.mouse.up();done=True
            events.append([clock()-start,'up',qt])
        while inputs and inputs[0][0]<=t:
            _,ch=inputs.pop(0)
            field.press_sequentially(ch)
        tick=(clock()-start)*speed
        if tick-last>=(.01 if live or keys else .28) or tick>d:
            b=p.screenshot(type='jpeg',quality=98,caret='initial',scale='device')
            assert Image.open(io.BytesIO(b)).size==(3840,2032)
            fn=hashlib.sha256(b).hexdigest()[:24]+'.jpg'
            if not (frames/fn).exists():(frames/fn).write_bytes(b)
            a.append([round(tick,5),fn]);last=tick
        if tick>=d:break
        if not (live or keys):pause(.04)
    assert (not tap or done) and not inputs
    clean()
    if keys:assert field.input_value()==phrase
    data=dict(duration=tick,frames=a,path=path,events=events,typed=phrase if keys else '')
    (out/(k+'.time.json')).write_text(json.dumps(data,indent=1))
    print('take',k,round(tick,2),len(a),'frames',len(set(f for _,f in a)),'distinct',events,flush=True)
    shot(k,.08)
def message(k,s,d,selector='.ask-field'):
    click(selector)
    runtime=max(7,d+1.65)
    roll(k,runtime,keys=(selector,s,.18,runtime*.54),points=[(runtime*.31,(920,452) if selector=='.ask-field' else selector),(runtime*.83,'.ask-row button' if selector=='.ask-field' else 'button[type=submit]')])
def send(k):
    click('.ask-row button')
    answer(k+'_slate')
    if L('.exchange').last.locator('.error-text').count():raise RuntimeError('Check model reply '+k)
def mouth():
    """Keep complete first line and trim idle space at top of answer area."""
    lastat('article.exchange',8)
def pane():
    if not L('.one-analyte').count():click('.tab:has-text("Panel")')
    L('.one-analyte [data-field=top]').wait_for()
    L('.one-analyte').evaluate('''e=>{let c=e.closest('.insp-scroll');c.scrollTop+=e.getBoundingClientRect().top-c.getBoundingClientRect().top-91}''')
    pause(.3)
    print('fields',L('.one-analyte').evaluate('e=>[...e.querySelectorAll("input,select")].map(i=>[i.value,i.getBoundingClientRect().y])'))
def intake():
    print('Logo tile',rect('.start-lab'))
    fly((638,125))
    roll('start',8,[(2.2,(694,111)),(6.9,(694,111))])
    L('.drop-zone').evaluate("e=>e.scrollIntoView({block:'end'})");pause(.42)
    p.mouse.move(689,682);p.mouse.wheel(0,34);pause(.7)
    print('Drop area',rect('.drop-zone'))
    roll('drop',5,[(2.15,'.drop-zone'),(4.84,'#folder-path')])
    click('#folder-path')
    roll('path',11,keys=('#folder-path','~/data/plates/single',.14,4.28),points=[(4.4,'#folder-path'),(8.2,'button[type=submit]')])
    assert L('button[type=submit]').is_enabled()
    if scene=='intake':return
    click('button[type=submit]');plate()
    roll('single',7.6,[(2.33,(187,56)),(4.96,(363,63))])
    roll('map',7.6,[(1.5,(353,261)),(3.6,'button:has-text("Import")'),(6.6,'button.switch')])
    toggle()
    roll('chat',9.8,[(1.53,'.loc-badge'),(4.3,(772,468)),(7.22,(852,485)),(9.5,'.ask-field')])
def bar():
    print('BAR',L('.fill-bar').inner_text()[:1200])
    print('Rows',p.locator('.fb-value').count())
def setup():
    message('introQ','My kit is IL-6 only.',5.5)
    send('intro');pane();mouth();bar()
    roll('intro',6.6,[(1.4,(741,138)),(5.4,(662,341))])
    roll('missing',6.2,[(1.86,'.one-analyte select'),(5.2,'.ask-field')])
    message('convertQ','IL-6 top standard is 10 ng/mL. Use pg/mL.',6.8)
    send('convert');pane();mouth();bar()
    if L('.one-analyte input[data-field=top]').input_value()!='10000':
        message('clarifyQ','Set the top concentration for IL-6 to 10 ng/mL in this panel.',6.8)
        send('clarify');pane();mouth();bar()
    assert float(L('.one-analyte input[data-field=top]').input_value())==10000
    assert not L('.one-analyte select').input_value()
    roll('convert',5.9,[(1.4,(744,147)),(4.78,(555,364))])
    roll('units',5.6,[(1.5,'.one-analyte input[data-field=top]'),(3.75,'.one-analyte select'),(5.37,'.ask-field')])
    message('layoutQ','IL-6 is on bead B4. Standards in columns 1 and 2, blank in row A. Set sample types from the files.',9)
    send('layout');pane();mouth();bar()
    assert L('.one-analyte select').input_value()=='B4'
    assert float(L('.one-analyte input[data-field=top]').input_value())==10000
    assert 'Prepared before your last message' in L('.fill-bar').inner_text()
    roll('layout',6.3,[(1.3,(741,142)),(3.6,(88,293)),(5.37,(80,435))])
    roll('fields',5.6,[(1.6,'.one-analyte select'),(3.62,'.one-analyte input[data-field=top]')])
    top=p.locator('.fb-value').filter(has_text=re.compile(r'Top|10,000|10000',re.I)).first
    if top.count():top.scroll_into_view_if_needed()
    roll('sources',5,[(1.1,'.fb-subhead'),(3.42,(194,154))])
    roll('questions',5.7,[(1.26,(103,143)),(3.94,(424,165))])
    scroll('.fb-current')
    roll('replacements',4.9,[(1.33,(120,114)),(4.72,'=Accept all')])
    roll('accept',7,[(5.8,(430,81))],(2.23,'=Accept all'),live=True)
    bar()
    assert L('=Keep').count()
    sel=top if top.count() else L('.fb-value')
    sel.scroll_into_view_if_needed()
    btn=sel.get_by_role('button',name='Keep',exact=True)
    roll('earlier',5.7,[(3.8,btn)])
    roll('keep',6.5,[(4.6,(376,117))],(2.95,btn),live=True)
    bar()
    if L('=Keep all').count():
        roll('keepall',7.0,[(5.8,(445,74))],(1.96,'=Keep all'),live=True)
        bar()
    finish_panel()
def finish_panel():
    if L('=Accept all').count():
        roll('commit',7.5,[(5.8,(426,67))],(3.1,'=Accept all'),live=True)
        bar()
    p.wait_for_selector('.fb-head button:has-text("Undo")',timeout=30000)
    fly((363,53))
    roll('undo',7.5,[(5.62,(557,334))],(2.35,'.fb-head button:has-text("Undo")'),live=True)
    if L('.assistant').count():toggle()
    start()
    L('.big-btn').evaluate("e=>e.scrollIntoView({block:'end'})");pause(.42)
    p.mouse.move(689,682);p.mouse.wheel(0,42);pause(.65)
    roll('recent',5.6,[(1.5,(740,396)),(4.8,'.big-btn')])
def shoot():
    if scene=='finish':
        folder('single');toggle()
        for tag in ('intro','convert','layout'):
            typed=json.loads((v/'recordings/v5_plate'/(tag+'Q.time.json')).read_text())['typed']
            click('.ask-field');L('.ask-field').fill(typed);pause(.3)
            send(tag);pane();mouth();bar()
        assert p.locator('.fb-value').count()==5
        click('=Accept all');pause(2)
        top=p.locator('.fb-value').filter(has_text='B4 top standard').first
        top.scroll_into_view_if_needed()
        click(top.get_by_role('button',name='Keep',exact=True));pause(1)
        click('=Keep all');pause(1.8);bar()
        finish_panel()
        return
    if scene=='setup':
        folder('single')
        toggle()
        setup()
        return
    if scene in ('plate','intake'):
        intake()
        if scene=='plate':setup()
        return
    if scene=='shift':shift();return
    if os.getenv('RESUME23'):click('.recent-row:has-text("Demonstration plate")')
    else:click('.big-btn')
    plate()
    if L('.assistant').count():toggle()
    if scene=='joint':
        step('Gates');openwell('F7');toggle()
        joint()
        split();signals()
        step('Gates');openwell('G4')
        curves()
        if os.getenv('CAPTURE_SERIES'):return
        resultsteps();export();closing();shift();report()
        return
    if scene=='reason':
        click('.top-actions [aria-label="Undo"]');pause(5)
        step('Gates');openwell('G4')
        step('Curves')
        if not L('.mini[aria-label^="A6 "]').count():click('=All analytes')
        click('.mini[aria-label^="A6 "]')
        decision()
        return
    if scene=='gates':
        click('.map-well[aria-label^="A3"]')
        exec(compile("step('Gates',wait=1.5)"+Path('landmarks.py').read_text().split("step('Gates',wait=1.5)")[1],'landmarks.py','exec'),globals())
    if scene in ('demo','tour'):
        exec(compile(Path('landmarks.py').read_text(),'landmarks.py','exec'),globals())
        if scene=='tour':return
    if scene in ('demo','gates'):
        click(p.locator('button[aria-pressed]').filter(has_text=re.compile('^Plate$')).last)
        gates()
        if os.getenv('CAPTURE_SERIES'):return
    if scene in ('demo','gates','split'):
        split();signals()
    if scene in ('demo','curves','gates'):
        step('Gates');openwell('G4')
        curves()
    if scene in ('demo','results','curves'):
        resultsteps();export();closing();shift();report()
    if scene=='closing':closing()
def shoot_opening(url):
    # Step the browser animation clock between exposures so the actual canvas
    # is sampled at 30 fps regardless of PNG capture speed. Keep CSS in sync.
    from datetime import datetime, timezone, timedelta
    now=datetime.now(timezone.utc)
    p.clock.install(time=now)
    p.clock.pause_at(now+timedelta(seconds=2))
    p.goto(url,wait_until='load')
    p.locator('.opening canvas').wait_for(state='attached')
    p.evaluate('document.fonts.ready')
    p.evaluate("""async()=>{await Promise.all([...document.images].map(i=>i.decode()))}""")
    folder=out/'live'
    folder.mkdir()
    a=[];observed=[];ms=0
    for i in range(70):
        target=16+round(i*1000/30)
        p.clock.run_for(target-ms)
        ms=target
        state=p.evaluate("""ms=>{
          const el=document.querySelector('.opening')
          if (!el) return ['done',0]
          const t=el.querySelector('.opening-title')
          getComputedStyle(t).opacity
          for (const a of document.getAnimations()) {
            if (!el.contains(a.effect.target)) continue
            a.pause()
            a.currentTime=Math.max(0,ms-(el.classList.contains('leave')?2000:1248))
          }
          return [el.className,+getComputedStyle(t).opacity, +getComputedStyle(el).opacity]
        }""",ms-16)
        if i==12:
            # Enter the same safe folder used in the following shot before the
            # app's own dissolve reveals the path input.
            L('#folder-path').fill('~/data/plates/',force=True,timeout=3500)
            L('#folder-path').blur()
        if i>=12:assert L('#folder-path').input_value()=='~/data/plates/'
        b=p.screenshot(type='png',scale='device')
        name=f'opening{i:03}.png'
        (folder/name).write_bytes(b)
        a.append([round(i/30,6),name]);observed.append(state)
        if i%5==0:print('Opening',i,state)
    print('End of animation',safe_text()[:220])
    assert any(t[1]>.99 for t in observed)
    assert observed[-1][0]=='done'
    (out/'launch.time.json').write_text(json.dumps(dict(duration=69/30,frames=a,path=[[0,[100,200]]],events=[],typed='',phases=observed),indent=1))
    (out/'launch.json').write_text(json.dumps(dict(text=safe_text(),elements=info('.start-lab,.brand-words'))))
def run():
    global p
    if os.getenv('RESUME23'):
        import shutil
        prior=(v/'recordings'/os.environ['RESUME23']/'sessions.txt').read_text().strip()
        source=next((home/'sessions'/prior).glob('*/session.json')).parent
        assert source.resolve().is_relative_to(home/'sessions')
        shutil.copytree(source,sessions/source.name)
    env=dict(os.environ,LEGENDPLEX_ANALYZER_SESSIONS=str(sessions),HOME=str(home),TAKES=str(out))
    port=int(os.environ.get('LPA_PORT','8811' if scene=='plate' else '8812'))
    launch=[str(v/'archive5.py')]
    server=sp.Popen([sys.executable,*launch,'serve','--port',str(port),'--no-browser'],cwd=app,env=env,stdin=sp.PIPE,stdout=sp.PIPE,stderr=(out/'server.log').open('w'),text=True)
    print('Camera',os.getpid(),'server',server.pid)
    def finish(signum,frame):
        raise SystemExit(128+signum)
    signal.signal(signal.SIGTERM,finish)
    try:
        url=next(line.strip() for line in server.stdout if '#code=' in line)
        assert url.startswith(f'http://127.0.0.1:{port}/')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ['CHROME'],args=['--no-sandbox','--disable-background-networking','--disable-breakpad'],env=env)
            try:
                p=browser.new_page(viewport=dict(width=1920,height=1016),device_scale_factor=2,locale='en-US')
                p.set_default_timeout(20000)
                # The UI and downloads only ever need this app and local files.
                p.route('**/*',lambda r:r.continue_() if r.request.url.startswith((f'http://127.0.0.1:{port}/','file:', 'data:', 'blob:')) else r.abort())
                if scene=='opening':
                    shoot_opening(url)
                    return
                p.goto(url);pause(2.65);privacy(p);start()
                try:shoot()
                except Exception:
                    shot('interrupted')
                    raise
            finally:browser.close()
    finally:
        if server.poll() is None: server.send_signal(signal.SIGINT)
        try:server.wait(timeout=10)
        except sp.TimeoutExpired:server.kill();server.wait()
        print('Closed server',server.pid)
if __name__=='__main__':
    exec(compile(Path('walkthrough5.py').read_text(),'walkthrough5.py','exec'),globals())
    run()
