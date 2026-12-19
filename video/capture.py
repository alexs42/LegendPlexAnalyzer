"""Lossless browser camera. Each take includes the physical click and a DOM slate for conforming later edits."""
from pathlib import Path
import sys,os,subprocess as sp,re,json,time,math,traceback,signal,io
from PIL import Image
import yaml
from playwright.sync_api import sync_playwright
v=Path.cwd()
out=v/os.environ.get('TAKES','recordings')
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
    return p.locator(q).evaluate_all('''els=>els.map(e=>{const b=e.getBoundingClientRect();return [e.getAttribute("class"),e.getAttribute("aria-label")||e.title||"", (e.innerText||e.textContent||"").slice(0,180),...[b.x,b.y,b.width,b.height].map(Math.round)]}).filter(a=>a[5]&&a[6]&&a[3]<1920&&a[4]<1080&&a[4]+a[6]>0)''')
def show(q='button',keyword=''):
    for row in info(q):
        if keyword.lower() in str(row).lower(): print(*row)
def shot(k='',wait=.35):
    pause(wait)
    p.evaluate('document.fonts.ready')
    if L('#folder-path').count():
        assert '/home/' not in L('#folder-path').input_value()
    assert not re.search(r'/home/|/mnt/',p.locator('body').inner_text(),re.I), 'private text'
    fn=out/k if k else v/'work/look'
    b=p.screenshot(path=str(fn)+'.png',caret='hide')
    im=Image.open(io.BytesIO(b))
    assert im.size==(3840,2160)
    im.resize((960,540),Image.Resampling.LANCZOS).save(str(fn)+'.jpg',quality=90)
    if k:
        data=dict(pointer=pointer,text=p.locator('body').inner_text(),elements=info('button,input,select,textarea,summary,canvas,article,.fb-head,.exchange>*,.sent img,.panel,.guidance,.chain,.well,.map-well,.cell,.res-cell,aside,svg[role=img]'))
        Path(str(fn)+'.json').write_text(json.dumps(data,ensure_ascii=False,indent=1))
        print(k,pointer)
def go(q,k='',wait=.48):
    click(q)
    if k:shot(k,wait)
def enter(k,s,selector='.ask-field'):
    """Record the active input and send button region on each real keypress, with the full screen at either end."""
    a=L(selector); click(a);a.fill('')
    shot(k+'0',.22)
    x,y,w,h=rect(a)
    clip=dict(x=int(x)-5,y=int(y)-5,width=int(1919-x)+5 if selector=='.ask-field' else int(w)+10,height=int(h)+10)
    d=out/(k+'_keys'); d.mkdir(exist_ok=True)
    (d/'typing.json').write_text(json.dumps([clip,s]))
    for i,c in enumerate(s):
        if c.isascii(): a.press_sequentially(c,delay=4)
        else:p.keyboard.insert_text(c)
        p.screenshot(path=d/f'{i:03}.png',clip=clip,caret='hide')
    shot(k,.55)
def ask(k,msg):
    enter(k+'Q',msg)
    click('.ask-row button')
    answer(k)
def answer(k):
    p.wait_for_selector('.exchange',timeout=12000)
    p.wait_for_selector('.status-line',state='hidden',timeout=480000)
    pause(.55)
    print(p.locator('.exchange').last.inner_text()[:1400])
    shot(k)
def new():
    if L('=New conversation').count():click('=New conversation')
def scroll(q,t=0):
    L(q).evaluate('(e,t)=>e.scrollTop=t',t);pause(.35)
def start():
    if L('.brand-name').count() and L('.topbar').count():click('.brand-name')
    p.wait_for_selector('#folder-path')
    pause(.8);L('#folder-path').fill('~/data/plates/');pause(.6)
def folder(k,record=False):
    if record:enter('path','~/data/plates/'+k,'#folder-path')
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
def run():
    global p,pointer,downloads
    pointer=[120,910]
    d=yaml.safe_load((v/'run/config/config.yaml').read_text())['assistant']
    assert d['provider']=='openai_compatible' and d['openai_compatible']['url'].rstrip('/')=='http://127.0.0.1:18010/v1'
    resume=os.environ.get('RESUME_CURVES') or os.environ.get('RESUME_RESULTS')
    stamp=resume or os.getenv('SESSION') or time.strftime('%Y%m%d_%H%M%S')
    assert re.fullmatch(r'\d{8}_\d{6}',stamp)
    sessions=v/'run'/'sessions'/stamp
    if resume:
        assert sessions.is_dir() and out.parent==v/'recordings' and out.name.startswith('retake_')
    (out/'sessions.txt').write_text(stamp+'\n')
    downloads=v/'run' if out==v/'recordings' else v/'run'/'downloads'/out.name
    downloads.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,LEGENDPLEX_ANALYZER_SESSIONS=str(sessions),HOME=str(v/'run'))
    port=os.getenv('LPA_PORT','8801')
    assert port in ('8801','8802','8803','8804')
    launch=[str(v/'archived_review.py')] if os.getenv('ARCHIVE')=='1' else ['-m','legendplex_analyzer']
    server=sp.Popen([sys.executable,*launch,'serve','--port',port,'--no-browser'],cwd=v/'../snap18',env=env,stdin=sp.PIPE,stdout=sp.PIPE,stderr=(out/'server.log').open('w'),text=True)
    print('Camera',os.getpid(),'server',server.pid,'session root',sessions.name)
    # Exit through the same cleanup path on a managed session shutdown.
    def finish(signum,frame):
        raise SystemExit(128+signum)
    signal.signal(signal.SIGTERM,finish)
    try:
        for line in server.stdout:
            if '#code=' in line:
                url=line.strip();break
        assert url.startswith(f'http://127.0.0.1:{port}/')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ['CHROME'],args=['--no-sandbox','--disable-background-networking','--disable-breakpad'],env=env)
            try:
                p=browser.new_page(viewport=dict(width=1920,height=1080),device_scale_factor=2,locale='en-US')
                p.set_default_timeout(35000)
                p.goto(url);pause(2.5);start()
                if '--live' in sys.argv:
                    import code
                    code.interact(local=globals())
                elif os.getenv('CUT')=='2':exec(compile(Path('camera2.py').read_text(),'camera2.py','exec'),globals())
                else:exec(compile(Path('takes.py').read_text(),'takes.py','exec'),globals())
            finally:browser.close()
    finally:
        if server.poll() is None: server.send_signal(signal.SIGINT)
        try:server.wait(timeout=10)
        except sp.TimeoutExpired:server.kill();server.wait()
        print('Closed server',server.pid)
if __name__=='__main__':run()
