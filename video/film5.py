"""Recompose each shot on its own frame clock. The page remains intact beneath detail enlargements."""
import os, sys, hashlib, subprocess as sp, bisect, time, math, contextlib, re
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from PIL import Image, ImageDraw
from art5 import atmosphere, assay, stats, ending, step, mix, tween, rgb, warm, circ
from film import card, encoder
from film2 import header, outline, cursor
import cards5
from edit5 import F, Path, json, chapters, plan
T=60
B=1076
@lru_cache(160)
def meta(path):return json.loads(path.read_text())
@lru_cache(3)
def raw(name):
    im=Image.open(name)
    assert im.size==(3840,2032),(name,im.size)
    im.load()
    return im
@lru_cache(4)
def background(name):
    im=Image.new('RGB',(1920,1080))
    im.paste(raw(name).resize((1920,1016),Image.Resampling.LANCZOS),(0,T))
    return im
@lru_cache(4)
def shade(name):return Image.blend(background(name),atmosphere('#0f223f'),.69)
@lru_cache(4)
def panel(name,box,w,h):
    return raw(name).resize((w,h),Image.Resampling.LANCZOS,box=tuple(k*4 for k in box))
@lru_cache(4)
def crop(photo,box,w,h):
    return Image.open(photo).convert('RGB').resize((w,h),Image.Resampling.LANCZOS,box=box)
def motion(t,i):
    a,b,c,d,e=t.move
    if i<a or i>=a+b+c+d:return 0
    if i<a+b:return step(i-a+1,0,b)
    if i<a+b+c:return 1
    return 1-step(i-a-b-c+1,0,d)
def sample(t,i):
    j=meta(t.file('.time.json'))
    if t.src=='launch':
        # Extend the real last title pose before the app's own dissolve.
        frame=i if i<58 else 57 if i<78 else i-20
        return t.folder/'live'/j['frames'][frame][1],(0,0),-1
    end=j['duration']
    u=i/(t.n-1)
    start=0
    if t.key=='chatPrivacy':start=3.8
    if t.key=='chat':end=3.8
    end=min(end,{'coldSheet':1.8,'coldSnap':1.85,'coldCurve':1.9}.get(t.src,end))
    path=j['path']
    sec=mix(start,end,u)
    pulse=-1
    if j['events']:
        down,up=j['events'][:2]
        # Honor the photographed mouse press. Shorten calculation waits, hold the result.
        hit=t.event if t.event is not None else down[0]/end
        sec=mix(start,down[0],u/hit) if u<hit else mix(down[0],end,(u-hit)/(1-hit))
        pulse=((u-hit)*t.n/30+.04)/.67
        path=sorted(path+[[up[0]+.21,up[2]]])
    ix=max(0,bisect.bisect_right([x[0] for x in j['frames']],sec)-1)
    name=t.folder/'live'/j['frames'][ix][1]
    s,xy=path[0]
    for last,q in path[1:]:
        if last>=sec:
            if t.voiced:
                # Keep the recorded points and the click on its actual image.
                # Spend surplus time parked at a target, never dragging the
                # cursor across a label for the length of a slow sentence.
                def clock(x):
                    if j['events']:
                        if x<=down[0]:return hit*(x-start)/(down[0]-start)
                        return hit+(1-hit)*(x-down[0])/(end-down[0])
                    return (x-start)/(end-start)
                span=(clock(last)-clock(s))*(t.n-1)/30
                travel=min(1.30,.22+math.dist(xy,q)/875)
                if span>travel:
                    slack=(last-s)*(1-travel/span)
                    s+=.35*slack
                    last-=.65*slack
            xy=tween(xy,q,step(sec,s,last))
            break
        s,xy=last,q
    if j['events'] and down[0]-.25<sec<up[0]+.21:xy=down[2]
    return name,(xy[0]/2,xy[1]/2),pulse
def coords(x,y):return round(x*2),round(T+y*2)
def rect(xy,box):return (*xy(*box[:2]),*xy(*box[2:]))
@lru_cache(40)
def marker(slate,phrase):
    lines=meta(slate)['lines']
    text=''.join(l[4] for l in lines)
    found=list(re.finditer(phrase,text,re.I))
    assert found,(slate,phrase,text)
    parts=[];at=0
    for x,y,r,b,s,left in lines:
        for m in found:
            j=max(0,m.start()-at)
            k=min(len(s),m.end()-at)
            if k>j:parts.append((left[j]-1.4,y-1,(left[k] if k<len(s) else r)+1,b+1))
        at+=len(s)
    return parts
def mark(d,t,xy,strength):
    if strength<=0:return
    parts=marker(t.file('.json'),t.phrase)
    for part in parts:
        d.rectangle(rect(xy,part),fill=(255,192,20,round(64*strength)))
        d.line([xy(736,part[1]),xy(736,part[3])],fill=(222,140,0,round(255*strength)),width=5)
def camera(t,i):
    u=i/(t.n-1)
    p=motion(t,i);name,pt,pulse=sample(t,i)
    im=background(name).copy() if p==0 else shade(name).copy() if p==1 else Image.blend(background(name),shade(name),p)
    d=ImageDraw.Draw(im,'RGBA')
    bright=step(i,0,min(11,t.n*.2))*(1-step(i,t.n-min(9,t.n*.2),t.n-1))
    box=t.box
    if box and isinstance(box[0],list):
        box=next(box for pos,box in reversed(box) if u>=pos)
    reading=bool(t.phrase)
    if t.src=='layout' and i>=sum(t.move[:-1]):reading=False;box=(28,263,107,449)
    if p<1:
        if reading:mark(d,t,coords,bright*(1-p))
        elif box:outline(d,rect(coords,box),bright*(1-p))
    xy=coords
    if p>0 and t.src in ('gatepic','g4pic'):
        pic=t.folder/('F7_1.png' if t.src=='gatepic' else 'G4_1.png')
        x,y,X,Y=t.focus
        wend=(X-x)*t.factor
        for sign,top,bottom in [(-1,80,546),(1,640,1100)]:
            l,j,r,k=rect(coords,((x+X)/2,y+top*(X-x)/1200,X,y+bottom*(X-x)/1200))
            cx=mix((l+r)/2,960+sign*(wend*.5+14),step(p,0,.86))
            cy=mix((j+k)/2,(T+B)/2,step(p,.32,1))
            w=round(mix(r-l,wend,step(p,.29,1)))
            h=round(w*(bottom-top)/600)
            x0=round(cx-w/2);y0=round(cy-h/2)
            d.rectangle((x0-5,y0-5,x0+w+4,y0+h+4),outline=(*rgb(warm),round(p*255)),width=4)
            im.paste(crop(pic,(600,top,1200,bottom),w,h),(x0,y0))
        return im
    if p>0:
        x,y,X,Y=t.focus
        a,b,A,D=rect(coords,t.focus)
        w=round(mix(A-a,2*(X-x)*t.factor,p))
        h=round(mix(D-b,2*(Y-y)*t.factor,p))
        cx=mix((a+A)/2,960,p);cy=mix((b+D)/2,(T+B)/2,p)
        x0=round(cx-w/2); y0=round(cy-h/2)
        def xy(xp,yp):return (round(x0+w*(xp-x)/(X-x)),round(y0+h*(yp-y)/(Y-y)))
        edge=(x0-4,y0-4,x0+w+3,y0+h+3)
        d.rectangle((x0-8,y0-8,x0+w+7,y0+h+7),fill=(3,15,32,round(170*p)))
        d.rectangle(edge,outline=(*rgb(warm),round(255*p)),width=4)
        im.paste(panel(name,tuple(t.focus),w,h),(x0,y0))
        if reading:mark(d,t,xy,bright)
        elif box and t.src in ('preview','curvepreview','accept','keep','keepall','undo','adjust','expand','earlier','nightResult','chat','single','gatefacts','numbers','saved','sources'):
            edges=rect(xy,box);l,j,r,k=edges
            if l>x0+6 and r<x0+w-6 and j>y0+6 and k<y0+h-6:outline(d,edges,bright*p)
    if reading or t.src in ('gatefacts','numbers','launch','start','fields','curves') or t.src.startswith('cold'):return im
    if t.src in ('keep','keepall','accept','undo','commit','expand','adjust','reason','curvepreview','applied','preview') and pulse>.40:return im
    if t.src in ('path','chat','units','missing','single','layout','sources','questions','earlier') and p>.01:return im
    inside=t.focus and t.focus[0]+2<pt[0]<t.focus[2]-6 and t.focus[1]+2<pt[1]<t.focus[3]-9
    if p<.01 or inside and (0<=pulse<1 or t.src in ['adjust','preview','curvepreview','path','start','accept','keep','keepall','earlier']):
        x,y=xy(*pt)
        circ(d,x,y,22,(255,203,32,68),(155,114,3,216),2)
        if 0<=pulse<1:circ(d,x,y,12+46*pulse,None,(218,144,12,round(255*(1-pulse))),6)
        im.paste(cursor(),(int(x)-6,int(y)-5),cursor())
    return im
def draw(t,i,bounds):
    u=i/(t.n-1)
    if t.kind=='card':return cards5.chapter(t.chapter,i,t.n)
    if t.kind=='brand':return cards5.branded(i,t.n,t.key=='E2')
    if t.kind=='screen':im=camera(t,i)
    else:
        im=(assay if t.src[0]=='A' else stats)(int(t.src[1:]),u)
        im.paste(im.crop((0,0,1920,1016)),(0,T))
    im.paste(header(t.chapter,t.label,t.mode))
    d=ImageDraw.Draw(im)
    lo,hi=bounds[t.chapter]
    d.rectangle((0,B,1919,1079),fill='#22324f')
    d.rectangle((0,B,round(1919*(t.f+i-lo)/(hi-lo)),1079),fill=chapters[t.chapter]['color'])
    return im
def proof(t,bounds,path):
    a,b,c,d,e=t.move
    for tag,i in [('wide',int(a*.69)),('focus',a+b+int(c*.55) if c else int(t.n*.75))]:
        im=draw(t,i,bounds)
        im.resize((1280,720),Image.Resampling.LANCZOS).save(path/(t.key+'-'+tag+'.jpg'),quality=94,subsampling=0)
    return t.key
@lru_cache(4)
def version(kind):
    files={'screen':('film5.py',),'brand':('cards5.py',cards5.brand),'card':('cards5.py',),'art':('art5.py',)}
    return hashlib.sha256(b''.join(Path(f).read_bytes() for f in ('art.py','film.py','film2.py','score.py')+files[kind])).digest()
def dest(t,bounds,path):
    h=hashlib.sha256(version(t.kind))
    h.update(repr((t,t.move,bounds[t.chapter])).encode())
    if t.kind=='screen':
        h.update(t.file('.time.json').read_bytes())
        h.update(t.file('.json').read_bytes())
        if t.src in ('gatepic','g4pic'):
            h.update((t.folder/('F7_1.png' if t.src=='gatepic' else 'G4_1.png')).read_bytes())
    return path/(t.key+'_'+h.hexdigest()[:16]+'.mp4')
def render(t,bounds,path):
    beg=time.monotonic()
    target=dest(t,bounds,path)
    tmp=target.with_suffix('.part.mp4')
    proc=encoder(tmp)
    try:
        for i in range(t.n):proc.stdin.write(draw(t,i,bounds).tobytes())
    finally:
        with contextlib.suppress(BrokenPipeError):proc.stdin.close()
        if proc.wait():raise RuntimeError('Encoder failed for '+t.key)
    tmp.replace(target)
    return t.key,round(time.monotonic()-beg,1)
def render_all(shots,bounds,path,proofs=False):
    path.mkdir(parents=True,exist_ok=True)
    queue=[t for t in shots if proofs or not dest(t,bounds,path).exists()]
    print(len(queue),'shots to '+('check' if proofs else 'encode'),flush=True)
    with ProcessPoolExecutor(max_workers=int(os.getenv('JOBS','8'))) as pool:
        fs=[pool.submit(proof if proofs else render,t,bounds,path) for t in queue]
        for job in as_completed(fs):print(job.result(),flush=True)
def join(shots,bounds,path,target,voice=None):
    # The concat demuxer truncates fractions below one microsecond. Round absolute
    # frame positions first, then difference them so no reel can accumulate drift.
    def us(frame):return (frame*1_000_000+15)//30
    concat=path/'join.txt'
    concat.write_text(''.join(f"file '{dest(t,bounds,path).name}'\nduration {(us(t.stop)-us(t.f))/1_000_000:.6f}\n" for t in shots))
    args=['-i',voice,'-map','0:v:0','-map','1:a:0'] if voice else ['-map','0:v:0','-an']
    sp.run(['ffmpeg','-nostdin','-loglevel','error','-y','-f','concat','-safe','0','-i',concat,*args,
            '-c','copy','-movflags','+faststart',target],check=True)
if __name__=='__main__':
    rows,shots,bounds=plan()
    proofs=sys.argv[1]=='proof'
    keys=set(sys.argv[2:])
    render_all([t for t in shots if not keys or {t.kind,t.key,t.cue}&keys],bounds,Path('work/v5/proof' if proofs else 'work/v5/reels'),proofs)
