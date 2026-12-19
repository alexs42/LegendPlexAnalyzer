"""Live 4K camera, invoked from capture.py. Store elapsed *capture* time for every
exposure. Deduplicate identical JPEGs, retaining every timestamp in the EDL.
Mouse positions are in CSS pixels. No capture or reconstruction of model waits.
"""
import base64, hashlib
import model_check
if os.getenv('SCENE') not in ('landmarks','shift','outro','clean','locations'):model_check.run()
cdp=p.context.new_cdp_session(p)
# Capture-only typography and privacy masks. No files are changed in the app.
p.add_style_tag(content="""
.ah-model,.meta-line {display:none !important}
.map-well .wtop {font-size:14px!important;letter-spacing:-.2px!important}
textarea,input {caret-color:transparent!important}
""")
p.evaluate("""() => { document.body.spellcheck = false }""")
clock=time.monotonic
def position(q):
    if isinstance(q,tuple):return [round(c*2,2) for c in q]
    x,y,w,h=rect(q)
    return [round(x+w/2,2),round(y+h/2,2)]
def fly(q):
    global pointer
    pointer=position(q);p.mouse.move(*pointer,steps=3)
def clean():
    txt=L('body').inner_text()
    assert not re.search(r'/home/|/mnt/|This model has not been checked yet',txt,re.I),'unsafe slate'
def roll(k,d,points=(),tap=None,keys=None,live=False,settle=.32):
    """Film a real-time browser pass, optionally across a mouse down/up or string of keystrokes."""
    global pointer
    pause(settle)
    clean()
    frames=out/'live'
    frames.mkdir(exist_ok=True)
    a=[];events=[];inputs=[]
    if tap:
        qt=position(tap[1]); points=list(points)+[(tap[0]-.32,tap[1])]
    if keys:
        inp,phrase,start,stop=keys
        field=L(inp)
        field.evaluate('e=>{e.spellcheck=false}')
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
    start=clock();last=-1;done=False
    while True:
        t=clock()-start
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
        tick=clock()-start
        if tick-last>=(.01 if live or keys else .28) or tick>d:
            b=p.screenshot(type='jpeg',quality=98,caret='hide',scale='device')
            assert Image.open(io.BytesIO(b)).size==(3840,2160)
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
    roll(k,runtime,keys=(selector,s,.18,runtime*.54),points=[(runtime*.31,(920,484) if selector=='.ask-field' else selector),(runtime*.83,'.ask-row button' if selector=='.ask-field' else 'button[type=submit]')])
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
    fly((38,142))
    roll('start',8,[(1.3,(212,115)),(2.45,(149,259)),(3.5,(300,250)),(4.43,(482,243)),(5.55,(678,256)),(6.58,(831,233))])
    roll('drop',5,[(2.15,(204,496)),(4.84,'#folder-path')])
    message('path','~/data/plates/single',5.5,'#folder-path')
    click('button[type=submit]');plate()
    roll('single',7.6,[(2.33,(187,56)),(4.96,(363,63))])
    roll('map',7.6,[(1.5,(353,261)),(3.6,'button:has-text("Import")'),(6.6,'button.switch')])
    toggle()
    roll('chat',9.8,[(1.53,'.loc-badge'),(4.3,(772,500)),(7.22,(852,517)),(9.5,'.ask-field')])
def setup():
    message('introQ','My kit is IL-6 only. Set sample types from the files.',5.5)
    send('intro');pane();mouth()
    roll('intro',6.6,[(1.4,(741,138)),(5.4,(662,341))])
    roll('missing',6.2,[(1.86,'.one-analyte select'),(5.2,'.ask-field')])
    message('convertQ','Top standard 10 ng/mL; use pg/mL',6.8)
    send('convert');pane();mouth()
    assert float(L('.one-analyte input[data-field=top]').input_value())==10000
    assert not L('.one-analyte select').input_value()
    roll('convert',5.9,[(1.4,(744,147)),(4.78,(555,364))])
    roll('units',5.6,[(1.5,'.one-analyte input[data-field=top]'),(3.75,'.one-analyte select'),(5.37,'.ask-field')])
    message('layoutQ','IL-6 is on bead B4. Standards in columns 1 and 2, blank in row A.',8)
    send('layout');pane();mouth()
    assert L('.one-analyte select').input_value()=='B4'
    assert float(L('.one-analyte input[data-field=top]').input_value())==10000
    roll('layout',6.3,[(1.3,(741,142)),(3.6,(88,293)),(5.37,(80,435))])
    roll('fields',5.6,[(1.6,'.one-analyte select'),(3.62,'.one-analyte input[data-field=top]')])
    if '80 sample wells' not in L('.exchange').last.inner_text() and '80 wells' not in L('.fb-list').inner_text():
        message('samplesQ','Please assign the samples from the file labels. Leave matrix and dilutions open.',6)
        send('samples');pane();mouth()
    scroll('.fb-list')
    roll('sources',5,[(1.1,(319,126)),(3.42,(194,154))])
    scroll('.fb-list',10000)
    roll('questions',5.7,[(1.26,(103,143)),(3.94,(424,165))])
    scroll('.fb-list')
    roll('replacements',4.9,[(1.33,(120,169)),(4.72,'=Accept all')])
    roll('accept',9,[(4.34,(430,49)),(7.65,(620,76))],(2,'=Accept all'),live=True)
    roll('undo',7.5,[(5.62,(557,334))],(2.62,'.fb-head button:has-text("Undo")'),live=True)
    if L('.assistant').count():toggle()
    start()
def replay_demo():
    roll('recent',5.6,[(1.5,(740,410)),(4.8,'.big-btn')])
    click('.big-btn');plate()
    if L('.assistant').count():toggle()
    roll('demo',5.9,[(1.69,(98,194)),(3.3,(127,349)),(5.42,'.map-well[aria-label^="A3"]')])
    click('.map-well[aria-label^="A3"]')
    roll('sample',6.7,[(1.34,(812,246)),(3.9,(807,356)),(6.57,'=Channels')])
    click('=Channels')
    roll('channels',8.5,[(1.69,(771,219)),(4.5,(842,311)),(8.23,'.tab:has-text("Panel")')])
    click('.tab:has-text("Panel")')
    roll('panel',5.4,[(1.91,(790,178)),(4.11,(848,302))])
    scroll('.insp-scroll',420)
    roll('panel2',5.2,[(1.88,(736,239)),(3.58,(907,285))])
scene=os.getenv('SCENE','all')
if scene=='landmarks':
    click('.big-btn');plate()
    replay=lambda:None
    exec(compile(Path('landmarks.py').read_text(),'landmarks.py','exec'),globals())
if scene in ('all','plate','opening'):
    intake()
if scene in ('all','plate','setup'):
    if scene=='setup':folder('single');toggle()
    setup()
    if scene=="plate":roll("recent",5.6,[(1.5,(740,410)),(4.8,".big-btn")])
if scene in ('all','inputs','pairinput','demo','gates','night','signals','curves','results','report','end','shift','gatepart','curvepart','archive','justresults','justcurve','justsplit','outro','clean','locations'):
    if scene in ('all','demo'):replay_demo()
    elif scene!='shift':
        if os.getenv('RESUME_CURVES') or os.getenv('RESUME_RESULTS'):click('.recent-row:has-text("Demonstration plate")')
        else:click('.big-btn')
        plate()
        if L('.assistant').count():toggle()
    exec(compile(Path('walkthrough2.py').read_text(),'walkthrough2.py','exec'),globals())
if scene=='tour':
    intake()
    if L('.assistant').count():toggle()
    start()
    roll('recent',5.6,[(1.5,(740,410)),(4.8,'.big-btn')])
    click('.big-btn');plate()
    exec(compile(Path('landmarks.py').read_text(),'landmarks.py','exec'),globals())
if scene=='recent':
    roll('recent',5.6,[(1.5,(740,410)),(4.8,'.big-btn')])
