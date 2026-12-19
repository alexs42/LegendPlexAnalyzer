"""Second cut. No audio. All camera samples point to a timestamped full-window exposure."""
import os,sys,bisect,contextlib,subprocess as sp,time
from concurrent.futures import ProcessPoolExecutor,as_completed
from art2 import *
from film import encoder,card,arrow
from edit2 import *
T=60;B=942;L=176;R=1744
out=Path('work/v2/reels')
out.mkdir(exist_ok=True,parents=True)
@lru_cache(160)
def header(ch,label,mode):
    c=chapters[ch];num=c['num'];col=c['color']
    im=Image.new('RGB',(1920,T),night);d=ImageDraw.Draw(im)
    mark(d,48,33,17)
    if num in range(1,9):
        txt(d,87,29,'%02d'%num,28,col,600)
        line(d,[(142,15),(142,45)],'#546681',2)
        txt(d,164,28,ch,33,white,600)
    else:txt(d,86,29,'LegendPlex Analyzer',33,white,600)
    right=1876
    if mode:
        left=right-textwidth(mode,26,600)-48
        d.rounded_rectangle((left,8,right,52),22,fill=blend(night,col,.17),outline=blend(night,col,.66),width=2)
        txt(d,right-24,29,mode,26,col,600,'rm')
        right=left-32
    fs=30
    while textwidth(label,fs)>right-550:fs-=1
    txt(d,right,29,label,fs,col,500,'rm')
    return im
@lru_cache(90)
def subtitle(text):
    im=Image.new('RGB',(1920,138),night);d=ImageDraw.Draw(im)
    if not text:return im
    words=text.split();opts=[]
    for fs in range(44,33,-1):
        if textwidth(text,fs)<1745:lines=[text];break
        for j in range(1,len(words)):
            a,b=' '.join(words[:j]),' '.join(words[j:])
            la,lb=textwidth(a,fs),textwidth(b,fs)
            if max(la,lb)>1790:continue
            cost=abs(la-lb)
            if a[-1] in '.?!':cost-=550
            if a[-1]==',':cost-=230
            if words[j-1].lower() in ('a','an','the','your','and','or','of','in','from','to','that','at','on','per','for','with','by','you','it','which','what','10','10,000','row','well','bead','lower','upper','for','these','their','standard','each','two','both'):cost+=590
            opts.append((cost,[a,b]))
        if opts:lines=min(opts)[1];break
    assert fs>=36,(text,fs)
    for i,s in enumerate(lines):txt(d,960,69+(i-(len(lines)-1)/2)*54,s,fs,white,500,'mm')
    return im
@lru_cache(128)
def metadata(p):
    j=json.loads(p.read_text())
    return j,[i[0] for i in j['frames']]
@lru_cache(3)
def raw(name):
    im=Image.open(name)
    assert im.size in [(1920,1080),(3840,2160)],(name,im.size)
    im.load()
    return im
@lru_cache(5)
def background(name):
    im=atmosphere('#263b61').copy()
    page=raw(name).resize((R-L,B-T),Image.Resampling.LANCZOS)
    im.paste(page,(L,T))
    return im
@lru_cache(5)
def shade(name):
    im=background(name)
    return Image.blend(im,atmosphere('#0f223f'),.69)
@lru_cache(10)
def panel(name,foc,w,h,photo,slate):
    if photo:
        img=Image.open(photo[0]).convert('RGB')
        return img.resize((w,h),Image.Resampling.LANCZOS,box=photo[1:])
    src=detail(name,foc,slate)
    return src.resize((w,h),Image.Resampling.LANCZOS)
@lru_cache(4)
def detail(name,foc,slate):
    src=raw(name)
    detail=src.crop(tuple(round(i*src.width/960) for i in foc))
    if src.width==3840 or not slate:return detail
    # The browser records a companion device-scale PNG. Resolve unchanged
    # details from it only when the live region matches the same view.
    ref=raw(slate).crop(tuple(i*4 for i in foc))
    from PIL import ImageChops
    diff=ImageChops.difference(detail,ref.resize(detail.size,Image.Resampling.BILINEAR)).convert('L')
    delta=np.asarray(diff)
    return ref if (delta>55).mean()<.001 and delta.mean()<5 else detail
def motion(t,i):
    a,b,c,d,e=t.move
    if i<a or i>=a+b+c+d:return 0
    if i<a+b:return step(i-a+1,0,b)
    if i<a+b+c:return 1
    return 1-step(i-a-b-c+1,0,d)
def sample(t,i):
    j,ts=metadata(t.file('.time.json'))
    assert j['duration']+.002>=t.offset+t.n/30,(t.src,j['duration'],t.offset,t.n/30)
    sec=t.offset+i/30
    if t.src=='expand' and j['events']:
        # Pass quickly through the disabled state while the application
        # recalculates. Keep the original click and every change in order.
        sec+=min(1.0,max(0,sec-2.53)*10,j['duration']-t.n/30)
    if not j['events'] and t.src not in ('chat','start','drop','coldSheet','coldMiss','coldSnap','coldCurve','coldProp'):
        sec=t.offset+(j['duration']-t.offset)*i/(t.n-1)
    idx=max(0,bisect.bisect_right(ts,sec)-1)
    name=t.folder/'live'/j['frames'][idx][1]
    path=j['path']
    if j['events']:
        release=j['events'][1]
        path=sorted(path+[[release[0]+.21,release[2]]])
    s,xy=path[0]
    for end,q in path[1:]:
        if end>=sec:
            xy=tween(xy,q,step(sec,s,end))
            break
        s,xy=end,q
    pulse=-1
    if j['events']:
        down,up=j['events'][:2]
        if down[0]-.275<sec<up[0]+.21:xy=down[2]
        pulse=(sec-down[0]+.05)/.66
    return name,(xy[0]*.5,xy[1]*.5),pulse

# Phrase bounds at proxy resolution. The first and last lines may start
# or end mid-line. The marker follows the sentence, including its wrap.
phrases={
    'intro':[(135,173,3,916.5,927)],
    'convert':[(147,185,3,878.5,770)],
    'layout':[(135,159,2,738,819)],
    'normalanswer':[(233,258,2,765,823)],
    'refit':[(159,196,3,775,866)],
    'g4response':[(244,281,3,783,820)],
    'paired':[(138,162,2,738,786)],
    'ceiling':[(136,172,3,738,931)],
    'define':[(125,150,2,738,938)],
    'group':[(150,174,2,738,883),(198,235,3,865,763)],
}
def verdict(d,t,xy,q):
    if q<=0:return
    for y,Y,n,start,end in phrases[t.src]:
        for j in range(n):
            top=y+(Y-y)*j/n
            base=y+(Y-y)*(j+1)/n
            x=start if j==0 else 738
            r=end if j==n-1 else 952
            left,up=xy(x,top)
            right,below=xy(r,base)
            d.rectangle((left,up,right,below-1),fill=(255,192,20,round(65*q)))
        left,up=xy(736, y)
        _,below=xy(736, Y)
        d.line((left,up,left,below),fill=(222,140,0,round(q*255)),width=5)
def coords(r):return tuple(round(v*S+(T if j%2 else L)) for j,v in enumerate(r))
def outline(d,rect,q,reading=False):
    if q<=0:return
    x,y,X,Y=rect
    if x>=X-5 or y>=Y-5:return
    if reading:
        d.rectangle(rect,fill=(255,196,28,round(54*q)))
        for a in [x,X]:
            d.line((a,y,a,Y),fill=(51,34,2,round(133*q)),width=9)
            d.line((a,y,a,Y),fill=(245,174,14,round(255*q)),width=6)
    else:
        rr=min(19,(X-x)//3,(Y-y)//3)
        d.rounded_rectangle((x-3,y-3,X+3,Y+3),rr+3,outline=(13,27,49,round(197*q)),width=9)
        d.rounded_rectangle(rect,rr,outline=(*rgb(warm),round(q*255)),width=4)
def camera(t,i):
    u=i/(t.n-1)
    p=motion(t,i);name,pt,pulse=sample(t,i)
    im=background(name).copy() if p==0 else shade(name).copy() if p==1 else Image.blend(background(name),shade(name),p)
    d=ImageDraw.Draw(im,'RGBA')
    bright=step(i,0,min(11,t.n*.2))*(1-step(i,t.n-min(9,t.n*.2),t.n-1))
    box=t.box
    if isinstance(box,list):
        for a,bb in box:
            if i>=F(a):b=bb
        box=b
    reading=t.hold>0
    if t.src=='layout' and i>=t.n-32:
        box=(29,254,102,476)
        reading=False
    if t.src in ('units','fields') and pt[0]<585:
        pt=(min(pt[0],515),pt[1])
    def xy(x,y):return coords((x,y))
    if box and p<1:
        if reading:verdict(d,t,xy,bright*(1-p))
        elif t.src=='sources' and i>=F(1.98):
            d.rectangle(coords(box),fill=(255,186,5,round(64*bright*(1-p))))
        else:outline(d,coords(box),bright*(1-p))
    if p>0 and t.src in ('gatepic','g4pic'):
        attached=str(t.folder/('F7_1.png' if t.src=='gatepic' else 'G4_1.png'))
        # Native crops of the attached two-row identity plot. Separate them
        # horizontally before bringing their vertical centres into line.
        wend=S*201.5/2*t.factor
        for sign,top,bottom in [(-1,80,546),(1,640,1100)]:
            l,j,r,k=coords((845.25,114+top*201.5/1200,946,114+bottom*201.5/1200))
            cx=mix((l+r)/2,960+sign*(wend*.5+14),step(p,0,.86))
            cy=mix((j+k)/2,501,step(p,.32,1))
            w=round(mix(r-l,wend,step(p,.29,1)))
            h=round(w*(bottom-top)/600)
            x0=round(cx-w/2);y0=round(cy-h/2)
            d.rectangle((x0-5,y0-5,x0+w+4,y0+h+4),outline=(*rgb(warm),round(p*255)),width=4)
            im.paste(panel(None,None,w,h,(attached,600,top,1200,bottom),None),(x0,y0))
        return im
    if p>0:
        x,y,X,Y=t.focus
        a,b,A,D=coords(t.focus)
        w=round(mix(A-a,S*(X-x)*t.factor,p))
        h=round(mix(D-b,S*(Y-y)*t.factor,p))
        cx=mix((a+A)/2,960,p);cy=mix((b+D)/2,501,p)
        x0=round(cx-w/2); y0=round(cy-h/2)
        def xy(xp,yp):return (round(x0+w*(xp-x)/(X-x)),round(y0+h*(yp-y)/(Y-y)))
        edge=(x0-4,y0-4,x0+w+3,y0+h+3)
        d.rectangle((x0-8,y0-8,x0+w+7,y0+h+7),fill=(3,15,32,round(170*p)))
        d.rectangle(edge,outline=(*rgb(warm),round(255*p)),width=4)
        photo=None
        if t.src in attachments and p>.1:
            f,*rect=attachments[t.src];photo=(str(t.folder/f),*rect)
        slate=None if t.src in ['accept','undo','adjust','expand','curvepreview','preview','applied'] or metadata(t.file('.time.json'))[0]['typed'] else t.file('.png')
        im.paste(panel(name,t.focus,w,h,photo,slate),(x0,y0))
        if reading:verdict(d,t,xy,bright)
        elif box:
            rect=(*xy(*box[:2]),*xy(*box[2:]))
            l,j,r,k=rect
            if t.src=='sources' and i>=F(1.98):
                d.rectangle(rect,fill=(255,186,5,round(64*bright*p)))
            elif l>=x0+6 and r<=x0+w-6 and j>=y0+6 and k<=y0+h-6:
                if t.src not in ('units','fields','undo','expand','curvepreview','curve','adjust','d2','accept','introQ','convertQ','layoutQ','groupQ','ceilingQ','pairedQ','defineQ','report','exports','nightResult'):outline(d,rect,bright*p)
    # Preserve the continuous click trace, with a quiet parked pointer during reads.
    if reading or t.src in ('gatefacts','numbers'):return im
    if t.src=='undo' and .01<=p and i/30<3.61:
        x,y=coords(pt)
        if 0<=pulse<1:circ(d,x,y,12+46*pulse,None,(255,201,18,round(255*(1-pulse))),6)
        im.paste(cursor(),(int(x)-6,int(y)-5),cursor())
    elif p<.01 or t.focus and t.focus[0]+2<pt[0]<t.focus[2]-6 and t.focus[1]+2<pt[1]<t.focus[3]-10 and (0<pulse<1 or t.src in ['adjust','preview','start','curvepreview','path']):
        x,y=xy(*pt)
        r=24
        circ(d,x,y,r,(255,203,32,68),(155,114,3,216),2)
        if 0<=pulse<1:
            circ(d,x,y,12+46*pulse,None,(218,144,12,round(255*(1-pulse))),6)
        im.paste(cursor(),(int(x)-6,int(y)-5),cursor())
    return im
@lru_cache(1)
def cursor():return arrow().resize((43,50),Image.Resampling.LANCZOS)
attachments={}
chap_ranges={ch:(min(t.f for t in tasks if t.chapter==ch),max(t.stop for t in tasks if t.chapter==ch)) for ch in chapters}
def draw(t,i,clean=False):
    u=i/(t.n-1)
    if t.kind=='card':return card(dict(chapter=t.chapter),u)
    if t.kind=='screen':im=camera(t,i)
    elif t.src=='E2':im=ending(u)
    else:im=(assay if t.src[0]=='A' else stats)(int(t.src[1:]),u)
    im.paste(header(t.chapter,t.label,t.mode))
    if clean:
        im.paste(subtitle(chapters[t.chapter]['kicker']),(0,B))
    else:
        c=next(c for c in cues if c['f']<=t.f+i<c['stop'])
        im.paste(subtitle(c['text']),(0,B))
    d=ImageDraw.Draw(im)
    lo,hi=chap_ranges[t.chapter]
    d.rectangle((0,B,1919,B+3),fill='#22324f')
    d.rectangle((0,B,round(1919*(t.f+i-lo)/(hi-lo)),B+3),fill=chapters[t.chapter]['color'])
    return im
def dest(t,clean=False):return out/(t.src+('_%d'%int(t.offset*10) if t.offset else '')+('_clean' if clean else '')+'.mp4')
def render(t):
    beg=time.monotonic()
    master=chapters[t.chapter]['num'] in (1,2)
    paths=[dest(t,cl) for cl in ([False,True] if master else [False])]
    pipes=[encoder(path.with_suffix('.part.mp4')) for path in paths]
    try:
        for i in range(t.n):
            im=draw(t,i)
            pipes[0].stdin.write(im.tobytes())
            if master:
                if t.kind!='card':im.paste(subtitle(chapters[t.chapter]['kicker']).crop((0,4,1920,138)),(0,B+4))
                pipes[1].stdin.write(im.tobytes())
    finally:
        for process in pipes:
            with contextlib.suppress(BrokenPipeError):process.stdin.close()
        rc=[p.wait() for p in pipes]
        assert not any(rc),t.src
    for path in paths:path.with_suffix('.part.mp4').replace(path)
    return t.src,round(time.monotonic()-beg,1)
def join():
    assert 480<=at/30<=570
    for name,section,clean in [('second_cut',tasks,False),('assay2',[t for t in tasks if t.chapter==titles[1]],True),('statistics2',[t for t in tasks if t.chapter==titles[2]],True)]:
        file=out/(name+'.txt')
        file.write_text(''.join("file '"+dest(t,clean).name+"'\n" for t in section))
        sp.run(['ffmpeg','-nostdin','-loglevel','error','-y','-f','concat','-safe','0','-i',str(file),'-c','copy','-movflags','+faststart','out/'+name+'.mp4'],check=True)
def select(args):
    return [t for t in tasks if not args or {t.src,t.kind,'@'+str(chapters[t.chapter]['num']),t.reel,*who(t).split(' / ')}.intersection(args)]
def proof(t):
    k=dest(t).stem
    a,b,c,d,e=t.move
    for tag,i in [('wide',int(a*.64)),('focus',a+b+int(c*.56) if c else int(t.n*.8))]:
        im=draw(t,i)
        im.resize((1280,720),Image.Resampling.LANCZOS).save('work/v2/'+k+'-'+tag+'.jpg',quality=95,subsampling=0)
if __name__=='__main__':
    op=sys.argv[1]
    targets=select(sys.argv[2:])
    if op=='join':join()
    if op in ('render','missing','proof'):
        if op=='missing':targets=[t for t in targets if not dest(t).exists()]
        with ProcessPoolExecutor(max_workers=int(os.getenv('JOBS','6'))) as pool:
            futs=[pool.submit(proof if op=='proof' else render,t) for t in targets]
            for f in as_completed(futs):print(f.result(),flush=True)
