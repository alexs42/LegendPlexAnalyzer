"""First-cut compositor. Run with the environment in env.sh. See REPORT.md."""
from art import *
from concurrent.futures import ProcessPoolExecutor,as_completed
from PIL import ImageOps
import os,sys,time,subprocess as sp,contextlib,shutil
import bisect
rec=Path(os.environ.get('TAKES','recordings'))
reels=Path('work/reels'); reels.mkdir(exist_ok=True)
# The unobscured picture aperture is 1920 x 824. Captions sit below it.
T=84; H=824; B=T+H
def card(c,u):
    ch=c['chapter']; meta=chapters[ch]; col=meta['color'];num=meta['num']
    im,d=field(u*4,'#152d51')
    q=step(u,0,.35)
    r=random.Random(17)
    for j in range(8):
        for i in range(12):
            k=j*12+i
            a=r.uniform(-1,1);b=r.uniform(-1,1)
            x=1066+62*i+22*(j-4); y=296+61*j-8*i
            p=step(u*1.6-(8-j+i)*.023,0,.71)
            x+=a*(1-p)*116+20*u
            y+=b*(1-p)*172-19*u
            s=step(u*1.6,.025*i+.019*j,.38+.025*i+.019*j)
            spot=exp(-((i+2*j+5-u*36)/3.7)**2)
            radius=(12+j*1.12+3.2*spot)*(.4+s*.6)
            color=blend('#213654',col,s*(.19+spot*.71))
            circ(d,x,y,radius,None,color,3)
            circ(d,x,y,radius*.55,blend('#152744',color,.8))
            if (i,j) in ((4,2),(7,5)):
                flare(im,x,y,67,col,78)
                circ(d,x,y,10,s and warm or col)
    mark(d,126,124,31);txt(d,185,122,'LegendPlex Analyzer',39,white,600)
    x=101-44*(1-q)
    txt(d,x+4,380,f'CHAPTER   {num:02}',34,col,600)
    line(d,[(x+6,425),(x+6+193*q,425)],col,5)
    size=95 if textwidth(ch,100,600)<921 else 79
    txt(d,x,531,ch,size,white,600)
    txt(d,x+4,634,meta['kicker'],42,muted,400)
    for j in range(1,9):
        circ(d,115+j*43-43,935,8 if num==j else 5,col if num==j else '#496181')
    return im
@lru_cache(200)
def rail(ch,lab):
    meta=chapters[ch];col=meta['color'];num=meta['num']
    im=Image.new('RGB',(1920,T),night);d=ImageDraw.Draw(im)
    mark(d,57,44,20)
    if num and num<9:
        txt(d,101,42,'%02d'%num,32,col,600)
        line(d,[(166,25),(166,58)],'#486078',2)
        txt(d,193,42,ch,38,white,600)
    else:txt(d,102,42,'LegendPlex Analyzer',39,white,600)
    fs=33
    while textwidth(lab,fs,500)>1060:fs-=1
    txt(d,1866,42,lab,fs,col,500,'rm')
    return im
@lru_cache(400)
def sub(s):
    im=Image.new('RGB',(1920,1080-B),night);d=ImageDraw.Draw(im)
    if not s:return im
    words=s.split()
    fs=47
    while fs>32:
        if textwidth(s,fs)<1735:lines=[s];break
        choices=[]
        for i in range(1,len(words)):
            a,b=' '.join(words[:i]),' '.join(words[i:])
            la,lb=textwidth(a,fs),textwidth(b,fs)
            if max(la,lb)>1770:continue
            cost=abs(la-lb)
            if a[-1] in '.?!':cost-=500
            elif a[-1] in ',':cost-=180
            if words[i-1].lower() in ('the','a','an','of','its','your','and','or','to','on','in','with','you','from','by','per','bee','eff','ay','gee','interleukin'):cost+=300
            choices.append((cost,[a,b]))
        if choices:lines=min(choices)[1];break
        fs-=1
    assert fs>=36,s
    for i,l in enumerate(lines):txt(d,960,83+(i-(len(lines)-1)/2)*59,l,fs,white,500,'mm')
    return im
@lru_cache(3)
def plate_image(src):
    return Image.open(rec/(src+'.png')).convert('RGB')
@lru_cache(20)
def typed(src):
    path=rec/(src+'_keys')
    if not path.exists():return None
    clip,s=json.loads((path/'typing.json').read_text())
    rng=random.Random(17)
    delays=[rng.uniform(.78,1.16)*(1.8 if c in ' .,' else 1) for c in s]
    return path,(int(clip['x'])*2,int(clip['y'])*2),np.cumsum(delays)/sum(delays)
@lru_cache(2)
def keyframe(path):return Image.open(path).convert('RGB')
def take(v,u):
    ty=typed(v.src)
    if not ty or u>.842:return plate_image(v.src)
    path,xy,ts=ty
    im=plate_image(v.src+'0')
    i=bisect.bisect(ts,(u-.025)/.794)-1
    if i>=0:im.paste(keyframe(path/f'{i:03}.png'),xy)
    return im
@lru_cache(1)
def arrow():
    a=Image.new('RGBA',(64*3,75*3))
    d=ImageDraw.Draw(a)
    pts=[(9,7),(13,55),(25,43),(36,65),(47,59),(36,38),(54,36)]
    pts=[(x*3,y*3) for x,y in pts]
    d.polygon(pts,'white')
    d.line(pts+[pts[0]],fill=night,width=10,joint='curve')
    return a.resize((64,75),Image.Resampling.LANCZOS)
def camera(v,u,dur,accent,still=False):
    p=step(u)
    src=take(v,u)
    center=v.focus
    target=v.end or (center[0],center[1],center[2]*(.954 if dur>2.6 else .927))
    x,y,w=tween(center,target,.46*u+.54*p)
    if v.box:
        a,b,c,e=v.box
        w=max(w,c+19,(e+18)*1920/H)
    w=min(w,960)
    h=w*H/1920
    x0=max(0,min(960-w,x-w*.5));y0=max(0,min(540-h,y-h*.5))
    if v.box:
        x0=max(0,min(960-w,max(a+c+7-w,min(a-7,x0))))
        y0=max(0,min(540-h,max(b+e+7-h,min(b-7,y0))))
    box=(x0*4,y0*4,min(3840,(x0+w)*4),min(2160,(y0+h)*4))
    # Fractional sampling is essential for stable typography on slow pushes.
    im=src.resize((1920,H),Image.Resampling.BILINEAR if w>=480 else Image.Resampling.BICUBIC,box=box)
    def coord(x,y):return ((x-x0)*1920/w,(y-y0)*1920/w)
    # When the discussion refers to a distant part of the page, hold that detail
    # beside the unmodified right-hand column. Both views use lossless takes.
    if v.side:
        name,sx,sy,sw=v.side
        wd=round(coord(730,0)[0])-9
        sw*=1-.035*p
        sh=sw*H/wd
        sx=max(0,min(960-sw,sx-sw/2))
        sy=max(0,min(540-sh,sy-sh/2))
        detail=plate_image(name).resize((wd,H),Image.Resampling.BILINEAR,box=(4*sx,4*sy,4*(sx+sw),4*(sy+sh)))
        im.paste(detail)
        im.paste(night,(wd,0,wd+10,H))
    d=ImageDraw.Draw(im,'RGBA')
    reading=v.side and v.src in {'intro','convert','normalanswer','refit','gatefacts','g4response','paired','numbers','ceiling','define','group'}
    if v.box:
        a,b,c,e=v.box
        x1,y1=coord(a,b);x2,y2=coord(a+c,b+e)
        q=step(u,0,.17)
        xy=(round(x1-5),round(y1-5),round(x2+5),round(y2+5))
        A,C,D,E=xy
        if reading:
            # A light wash and two margin bars leave every line of the
            # transcript clear. Park the cursor off text during readbacks.
            d.rectangle(xy,fill=(255,197,44,round(29*q)))
            def margin(x,y,stop):
                d.line((x,y,x,stop),fill=(28,47,77,round(220*q)),width=12)
                d.line((x,y,x,stop),fill=(*rgb(warm),round(255*q)),width=7)
            for x in (A,D):margin(x,C,E)
            if v.src=='numbers':
                for x in (623,939):
                    margin(round((x-sx)*wd/sw),round((316-sy)*wd/sw),round((332-sy)*wd/sw))
        else:
            for border,col,lw in [(1,(10,28,50,int(182*q)),10),(4,(*rgb(warm),int(255*q)),5)]:
                d.rounded_rectangle((A+border,C+border,D-border,E-border),15,outline=col,width=lw)
    if v.to and not reading:
        x,y=coord(*v.to)
        start=v.start or (v.to[0]+(-72 if x>940 else 72),v.to[1]+(-32 if y>500 else 32))
        if typed(v.src):
            ease=step(u,.655,.935)
        elif v.click:ease=step(u,.11,.81)
        else:ease=step(u,.06,.67)
        x,y=tween(coord(*start),(x,y),ease)
        x+=sin(ease*pi)*12
        y-=sin(ease*pi)*32
        x=max(12,min(1880,x));y=max(14,min(H-32,y))
        circ(d,x,y,32,(*rgb(warm),52),(*rgb('#a57100'),164),2)
        if v.click and u>.858:
            r=(u-.858)/.142
            circ(d,x,y,17+r*36,None,(*rgb('#935a00'),int(215*(1-r))),6)
        im.paste(arrow(),(int(x)-9,int(y)-7),arrow())
    return im
def draw(c,t,clean=False):
    u=t/(c['n']-1)
    if not c['text']:return card(c,u)
    ch=c['chapter'];meta=chapters[ch];num=meta['num']
    if num in (1,2):
        im=(assay if num==1 else stats)(int(c['id'][1:]),u)
    elif not c['views']:
        im=ending(u)
    else:
        im=Image.new('RGB',(1920,1080),night)
        for a,b,v in parts(c):
            if a<=c['f']+t<b:
                z=(c['f']+t-a)/(b-a-1)
                cap=camera(v,z,(b-a)/30,meta['color'])
                im.paste(cap,(0,T))
                break
    lab=c['what'] if num not in (1,2) else ('Sandwich immunoassay   /   Schematic' if num==1 else 'Calibration   /   Schematic')
    im.paste(rail(ch,lab))
    if not clean:im.paste(sub(c['text']),(0,B))
    d=ImageDraw.Draw(im)
    group=[k for k in cues if k['chapter']==ch]
    pr=(c['f']+t-group[0]['f'])/(group[-1]['stop']-group[0]['f'])
    d.rectangle((0,B,1919,B+3),fill='#22324f')
    d.rectangle((0,B,round(pr*1919),B+3),fill=meta['color'])
    if clean:
        txt(d,960,986,meta['kicker'],44,muted,500,'mm')
    return im
def encoder(name):
    return sp.Popen(['ffmpeg','-nostdin','-loglevel','error','-y','-filter_threads','1','-f','rawvideo','-pix_fmt','rgb24','-s','1920x1080','-r','30','-i','pipe:0','-an','-vf','scale=out_color_matrix=bt709:flags=accurate_rnd+full_chroma_int,format=yuv420p','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-c:v','libx264','-threads','2','-preset','veryfast','-crf','14','-g','60','-movflags','+faststart',str(name)],stdin=sp.PIPE)
def render(c):
    k=c['id'];beg=time.monotonic()
    master=chapters[c['chapter']]['num'] in (1,2)
    comps={clean:reels/(k+('_clean' if clean else '')+'.mp4') for clean in ([True,False] if master else [False])}
    procs={cl:encoder(path.with_suffix('.part.mp4')) for cl,path in comps.items()}
    try:
        for i in range(c['n']):
            im=draw(c,i,master)
            if master:
                procs[True].stdin.write(im.tobytes())
                if c['text']:im.paste(sub(c['text']).crop((0,4,1920,1080-B)),(0,B+4))
            procs[False].stdin.write(im.tobytes())
    finally:
        for process in procs.values():
            with contextlib.suppress(BrokenPipeError):process.stdin.close()
        rc=[p.wait() for p in procs.values()]
        assert not any(rc),k
    for path in comps.values():path.with_suffix('.part.mp4').replace(path)
    return (k,round(time.monotonic()-beg,1))
def join(group,dest,clean=False):
    f=Path('work')/(dest+'.txt')
    f.write_text(''.join("file 'reels/"+c['id']+('_clean' if clean else '')+".mp4'\n" for c in group))
    sp.run(['ffmpeg','-loglevel','error','-y','-f','concat','-safe','0','-i',str(f),'-c','copy','-movflags','+faststart','out/'+dest+'.mp4'],check=True)
def select(names):
    return [c for c in cues if not names or c['id'] in names or '@'+str(chapters[c['chapter']]['num']) in names]
def main():
    task=sys.argv[1]
    jobs=select(sys.argv[2:])
    if task in ('render','missing'):
        if task=='missing':jobs=[c for c in jobs if not (reels/(c['id']+'.mp4')).exists()]
        with ProcessPoolExecutor(max_workers=int(os.getenv('JOBS','7'))) as pool:
            futures=[pool.submit(render,c) for c in jobs]
            for f in as_completed(futures):print(*f.result(),flush=True)
    elif task=='proof':
        for c in jobs:
            for j,(a,b,v) in enumerate(parts(c)):
                k=c['id']
                im=draw(c,round(a-c['f']+(b-a)*.7))
                im.resize((640,360),Image.Resampling.LANCZOS).save(f'work/{k}-{j}.jpg',quality=94)
    elif task in ('join','intro'):
        for i,name in enumerate(['assay','statistics'],1):join(select(['@'+str(i)]),name,True)
        if task=='join':join(cues,'first_cut');write()
if __name__=='__main__':main()
