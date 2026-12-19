"""Drawing primitives in final picture coordinates. All symbols and plots are generated here."""
from PIL import Image,ImageDraw,ImageFont,ImageFilter,ImageColor
from functools import lru_cache
import numpy as np, math, random
from math import sin,cos,pi,sqrt,exp,log
from score import *
night='#070d1a'; navy='#0f2742'; slate='#9fd0ff'; muted='#b8c7dc'; white='#f4f8fd';grid='#233656'; ink='#0b121b';plane='#edf1f5';warm='#ffd23f'
def sat(t):return max(0,min(1,t))
def step(t,a=0,b=1):
    x=sat((t-a)/(b-a));return x*x*(3-2*x)
def mix(a,b,t):return a+(b-a)*t
def tween(a,b,t):return tuple(mix(i,j,t) for i,j in zip(a,b))
@lru_cache(None)
def rgb(c):return ImageColor.getrgb(c) if isinstance(c,str) else c
def blend(a,b,t):return tuple(round(x) for x in tween(rgb(a),rgb(b),sat(t)))
@lru_cache(360)
def font(size,weight=500):return ImageFont.truetype(f'work/plex{weight}.ttf',int(size))
def txt(d,x,y,s,size=36,color=white,weight=500,pos='lm'):
    d.text((round(x),round(y)),s,font=font(size,weight),fill=color,anchor=pos)
def textwidth(s,size=36,w=500):return font(size,w).getlength(s)
def circ(d,x,y,r,c=None,stroke=None,w=1):
    if r<.6:return
    d.ellipse((round(x-r),round(y-r),round(x+r),round(y+r)),fill=c,outline=stroke,width=round(w))
def line(d,path,col,width=3,cap=False):
    path=[(round(x),round(y)) for x,y in path]
    d.line(path,fill=col,width=round(width),joint='curve')
    if cap:
        for x,y in (path[0],path[-1]):circ(d,x,y,width*.49,col)
def dashed(d,a,b,col,width=3,gap=15):
    n=math.dist(a,b)
    for i in range(0,int(n),gap*2):line(d,[tween(a,b,i/n),tween(a,b,min(1,(i+gap)/n))],col,width)
def mark(d,x,y,r):
    circ(d,x-r*.45,y+r*.26,r*.49,'#ff6b5b')
    circ(d,x+r*.45,y-r*.32,r*.88,None,white,max(2,round(r*.24)))
    circ(d,x+r*.45,y-r*.32,r*.30,warm)
@lru_cache(8)
def atmosphere(tone='#152d51'):
    y,x=np.mgrid[0:1080:2,0:1920:2].astype('f')
    alpha=(np.exp(-((x-1160)**2/920000+(y-360)**2/485000))*.82)[:,:,None]
    base=(np.array(rgb(night))*(1-alpha)+np.array(rgb(tone))*alpha)
    im=Image.fromarray(base.astype('uint8')).resize((1920,1080),Image.Resampling.BICUBIC)
    return im
def field(t,tone='#152d51',points=True):
    im=atmosphere(tone).copy();d=ImageDraw.Draw(im)
    if points:
        rnd=random.Random(73)
        for _ in range(120):
            x,y,rad,s=rnd.uniform(0,1920),rnd.uniform(0,1080),rnd.uniform(.7,2.4),rnd.uniform(.1,1.0)
            circ(d,(x+7*t*s)%1920,y+12*sin(x+t*.7),rad,blend(night,slate,s*.27))
    return im,d
@lru_cache(120)
def glow(r,col,power=130):
    y,x=np.ogrid[-r:r+1,-r:r+1]
    a=np.exp(-4*(x*x+y*y)/r**2)
    im=Image.new('RGBA',(r*2+1,r*2+1),col)
    im.putalpha(Image.fromarray(np.uint8(np.clip((a-.018)*power,0,255))))
    return im
def put(im,obj,x,y):
    im.paste(obj,(round(x-obj.width*.5),round(y-obj.height*.5)),obj)
def flare(im,x,y,r,col,power=130):put(im,glow(r,col,power),x,y)
@lru_cache(76)
def bead(r,level):
    # A curved red surface, with texture fixed in bead coordinates
    a=r+3
    Y,X=np.mgrid[-a:a+1,-a:a+1].astype('f')/r
    R=np.hypot(X,Y)
    Z=np.sqrt(np.maximum(0,1-R**2))
    intensity=[.19,.36,.64,.93][level]
    sun=np.maximum(0,-.42*X-.56*Y+.714*Z)
    shine=(np.maximum(0,(-.25*X-.36*Y+.898*Z)))**36
    edge=(1-Z)**1.65
    color=np.array([239,49,70],dtype='f')
    C=np.array([46,12,38],dtype='f')+(intensity*(.34+.72*sun)[:,:,None]*color)
    C+=edge[:,:,None]*np.array([120,66,92])+shine[:,:,None]*np.array([61,59,57])
    C+=(Z*sun)[:,:,None]*np.array([12,8,22])
    RND=np.random.default_rng(87)
    C+=RND.normal(0,2.6,(a*2+1,a*2+1,1))
    C=np.uint8(np.clip(C,0,255))
    b=Image.fromarray(C).convert('RGBA')
    b.putalpha(Image.fromarray(np.uint8(np.clip(.5+(1-R)*r,0,1)*255)))
    d=ImageDraw.Draw(b)
    rng=random.Random(34)
    for j in range(int(r*r*.017*intensity)):
        angle=rng.random()*pi*2;dist=(rng.random()**.5)*r*.94
        circ(d,a+cos(angle)*dist,a+sin(angle)*dist,rng.uniform(.55,min(2.5,r*.07)),blend('#9a2a50','#ffb6a0',rng.uniform(.22,.74)))
    return b
def movebead(im,x,y,r,l):
    h=bead(116 if r<=140 else 296,l)
    if r<3:return
    size=round(r*2+5)
    put(im,h.resize((size,size),Image.Resampling.BILINEAR),x,y)
def head(d,a,b):
    txt(d,99,166,a,61,white,600)
    if b:txt(d,102,232,b,34,muted,400)
def plates(im,d,n,u):
    # A small multiplex example. Codes + kit example use the application's demonstration design.
    t=n-1+u
    z=step(t,.43,1.23)
    select=step(t,2.06,2.49)
    if n==1:head(d,'A multiplex bead assay','Different targets share the same well')
    if n==2:head(d,'Two size classes','Each row carries increasing amounts of classification dye')
    if n==3:head(d,'Read the bead code','Example from the simulated demonstration panel')
    rows=['A4 A5 A6 A8'.split(),'B2 B3 B4 B5'.split()]
    initial=[(382,437),(822,686),(1282,462),(1663,679),
             (368,724),(718,400),(1136,697),(1577,390)]
    rng=random.Random(41)
    for j in range(8):
        i=j%4;k=j//4
        a,b=initial[j]
        theta=rng.random()*6.28
        cx,cy=513+i*333,400+k*290
        # The two switching pairs follow opposite arcs to keep all eight
        # beads distinct even while they are moving into the size rows.
        arc=102*(1-2*k)*sin(z*pi) if i%2 else 0
        x=mix(a+32*sin(theta+t*3.8),cx,z)+arc
        y=mix(b+42*cos(theta+t*4.3),cy,z)
        r=(65+39*k)*(.7+.3*step(t,-.1,.39))
        if j!=0:
            away=step(t,2.03,2.32)
            x+=152*away
            r*=1-away
        else:
            x=mix(x,463,select);y=mix(y,556,select);r=mix(r,193,select)
        y+=sin(t*5+theta)*mix(13,3,z)
        if r>3:movebead(im,x,y,r,i)
        if t>1.33 and t<2.1:
            txt(d,x,cy+102+k*38,rows[k][i],33,blend('#112545',white,step(t,1.35,1.63)*(1-step(t,2,2.1))),600,'mm')
    if z>.01 and t<2.12:
        for k,label in enumerate(['A   Small','B   Large']):
            y=400+k*290
            txt(d,104,y,label,48,blend(night,white,z*(1-step(t,2,2.12))),600)
        line(d,[(505,299),(505+1000*step(t,1,1.62),299)],blend(night,red,step(t,1,1.45)*(1-step(t,2,2.12))),3)
    if t>2.31:
        col=blend('#112442',white,step(t,2.32,2.51))
        circ(d,463,556,220,None,blend('#14284a',red,select),3)
        line(d,[(687,556),(715+133*select,556)],blend('#122447',slate,select),3)
        circ(d,715+133*select,556,7,blend('#122447',slate,select))
        txt(d,896,417,'A4',100,col,700)
        txt(d,899,517,'A  /  Small bead',44,col,500)
        txt(d,899,579,'4  /  Dye level',44,col,500)
        if t>2.55:
            a=step(t,2.55,2.73)
            line(d,[(899,645),(1550,645)],blend('#142645',slate,a),2)
            txt(d,899,714,'In this kit',39,blend('#142442',muted,a),500)
            txt(d,1160,717,'IL-2',70,blend('#142442',red,a),700)
@lru_cache(1)
def surface():
    # Schematic view of the curved capture surface
    canvas=Image.new('RGBA',(1190,976));d=ImageDraw.Draw(canvas)
    for r in range(734,470,-2):
        v=1-(734-r)/264
        circ(d,591,1350,r,blend('#34112b','#a93553',v**1.9))
    circ(d,591,1350,735,None,'#f68084',5)
    rng=random.Random(83)
    for i in range(480):
        x=rng.uniform(85,1097);y=rng.uniform(641,975)
        if (x-591)**2+(y-1350)**2<709**2:circ(d,x,y,rng.uniform(1,3),blend('#702040','#df6370',rng.random()))
    # Keep the clean animation's footer clear too.
    return canvas.crop((0,0,1190,798))
def binding(im,d,n,u):
    t=n-4+u
    txt(d,1200,187,'The sandwich',60,white,600)
    txt(d,1200,251,'One target, two binding sites',35,muted,400)
    im.paste(surface(),(0,110),surface())
    txt(d,591,846,'Capture bead',43,white,600,'mm')
    # Local coordinates run along the outward normal at the antibody anchor.
    for j in (-2,-1,0,1,2):
        phi=j*.225
        def xy(x,y):
            return (591+(735+y)*sin(phi)+x*cos(phi),1460-(735+y)*cos(phi)+x*sin(phi))
        def Y(x,y,sg,c):
            o=xy(x,y)
            joint=xy(x,y+sg*64)
            line(d,[o,joint],c,17,True)
            line(d,[xy(x-43,y+sg*123),joint,xy(x+43,y+sg*123)],c,17,True)
        Y(0,0,1,slate)
        if j in (-2,2): continue
        delay=abs(j)*.083
        k=step(t,.42+delay,.81+delay)
        if k>0:
            x=43-(1-k)*(34+19*j)
            y=153+258*(1-k)
            circ(d,*xy(x,y),31,teal,'#a2fff2',4)
        b=step(t,1.03+delay,1.54+delay)
        if b>0:
            y=307+(1-b)*220
            x=(1-b)*87
            Y(x,y,-1,purple)
            circ(d,*xy(x,y+12),13,white,night,3)
        # Add the labelled streptavidin sequentially. Each attachment
        # contributes one equal step to this schematic reporter reading.
        offset=(j+1)*.205
        h=step(t,2.01+offset,2.35+offset)
        if h>0:
            y=349+(1-h)*145;x=(1-h)*63
            xx,yy=xy(x,y+57)
            flare(im,xx,yy,103,gold,round(74+75*h))
            circ(d,*xy(x,y),23,'#ee9546',gold,4)
            circ(d,xx,yy,37,gold,'#ffdb83',4)
            circ(d,xx-8,yy-8,11,'#fff4c1')
    analyte='Analyte' if n==4 else 'Bound analyte'
    for j,(label,col,when) in enumerate([('Capture antibody',slate,0),(analyte,teal,.48),('Detection antibody',purple,1.09),('Biotin',white,1.34),('Streptavidin', '#ee9546',2.04),('Phycoerythrin  /  PE',gold,2.19)]):
        y=777-j*79
        q=step(t,when,when+.115)
        if q>0:
            circ(d,1222,y,12*q,col)
            txt(d,1262+15*(1-q),y,label,40,blend('#112447',col,q),600)
    if t>2.2:
        q=step(t,2.2,2.33)
        txt(d,1203,858,'Reporter',34,blend(night,gold,q),600)
        for j in range(12):
            t0=2.329+.205*(j//4)+.013*(j%4)
            on=step(t,t0,t0+.056)
            col=blend(blend('#112544','#445372',q),gold,on)
            d.rounded_rectangle((1380+j*34,846,1404+j*34,870),5,fill=col)
@lru_cache(1)
def channel_mask():
    x=np.arange(604)
    edge=np.minimum(x,603-x).clip(0,97)/97
    return Image.fromarray(np.tile(np.round(255*edge**2*(3-2*edge)).astype('uint8'),(233,1)))
def transit(im,d,n,u):
    t=n-7+u
    head(d,'Flow cytometry','One event per particle')
    # Flow along the horizontal channel and a fixed beam.
    for y in (403,636):
        line(d,[(70,y),(674,y)],'#446790',3)
        for j in range(6):
            x=(j*100+t*290)%600+62
            line(d,[(x,y+(-15 if y==636 else 15)),(x+28,y+(-15 if y==636 else 15))],slate,2)
    colors=[1,3,2,0,3,1]*3
    stream=im.crop((70,403,674,636))
    for j in range(-2,18):
        x=354+184*(t*7.6-j)
        if -3<x<747:movebead(stream,x-70,115+10*sin(j*9),44+21*(j%2),colors[j])
    im.paste(stream,(70,403),channel_mask())
    for j in range(30,0,-1):line(d,[(354,339),(354,701)],blend('#0e1e39','#38bbf0',exp(-j*.17)),2*j)
    line(d,[(354,339),(354,701)],white,3)
    flare(im,354,519,124,'#52edff',round(108+88*cos(2*pi*t*7.6)))
    txt(d,354,764,'Laser',38,slate,500,'mm')
    for k,(lab,what,col,start) in enumerate([('Size class','Forward and side scatter',slate,0),('Identity','Classification dye',red,1),('Amount bound','PE reporter',gold,1.43)]):
        q=step(t,start-.02,start+.15)
        if q==0:continue
        y=324+k*207
        line(d,[(786,y-88),(1810,y-88)],grid,2)
        txt(d,797,y-15,lab,45,blend('#15284b',col,q),600)
        txt(d,797,y+40,what,33,blend('#15284b',white,q),400)
        line(d,[(1380,y-62),(1380,y+72),(1800,y+72)],blend(night,muted,q),2)
        if k==0:
            rng=random.Random(25)
            for j in range(int(410*min(t+.02,1.72))):
                a,b=rng.gauss(0,17),rng.gauss(0,9)
                circ(d,1483+193*(j%2)+a,y+36-63*(j%2)-.6*a+b,2.3,slate)
            for i in range(2):
                pts=[]
                for a in np.arange(0,6.34*step(t,.52,.87),.04):
                    pts.append((1483+193*i+54*cos(a)+13*sin(a),y+36-63*i-32*cos(a)+22*sin(a)))
                if pts:line(d,pts,teal,3)
        elif k==1:
            for j in range(4):
                col=blend('#a53b65','#ffd1cf',j/3)
                x=1440+98*j
                h=step(t,1+j*.06,1.28+j*.06)
                line(d,[(x+i,y+68-116*h*exp(-.5*(i/11)**2)) for i in range(-47,49)],col,5)
        else:
            for i in range(12):
                x=1407+i*32
                height=step(t,1.44,1.62)*(29+82*(.5+.5*sin(t*13+i*.7)))
                line(d,[(x,y+65),(x,y+65-height)],gold,17)
def assay(n,u):
    im,d=field((n-1+u)*7,'#12284a' if n!=6 else '#152945')
    (plates if n<=3 else binding if n<=6 else transit)(im,d,n,u)
    return im
def distribution(im,d,n,u):
    t=n-1+u
    head(d,'One identity, one well' if n==1 else 'The median reporter signal','Each dot represents a single gated bead')
    # Symmetric order statistics in equally spaced reporter bins. Even sample size.
    counts=[1,1,2,3,4,6,7,10,12,14,15,17,18,20,22,22,20,18,17,15,14,12,10,7,6,4,3,2,1,1]
    k=step(t,.18,.9)
    line(d,[(188,776),(1722,776)],muted,3)
    for x,a in [(201,'Dimmer'),(960,'Reporter brightness'),(1710,'Brighter')]:
        txt(d,x,837,a,36,muted,500,'mm' if x==960 else 'lm' if x<960 else 'rm')
    for y in [456,552]:
        if k<1:line(d,[(188,y),(1722,y)],blend(red,'#112441',k),3)
    if k<1:txt(d,196,410,'Identity band',34,blend(red,'#112441',k),600)
    rng=random.Random(300)
    for i,c in enumerate(counts):
        for j in range(c):
            tv=step(t,.14+i*.011+rng.random()*.09,.60+i*.011)
            phase=rng.uniform(-pi,pi)
            x=960+(i-14.5)*47
            x0=960+(x-960)*.82+rng.uniform(-20,20)
            y0=503+rng.gauss(0,14)
            y1=756-j*18
            xx=mix(x0,x,tv)+sin(pi*tv)*sin(phase)*36
            yy=mix(y0,y1,tv)+sin(pi*tv)*cos(phase)*66
            circ(d,xx,yy,mix(5,7.7,tv),blend(red,blend('#ffab38','#ffe291',i/29),tv))
    q=step(t,1.04,1.42)
    if q:
        line(d,[(960,774),(960,774-q*452)],teal,6,True)
        circ(d,960,774-q*452,9,teal)
        txt(d,960,283,'Median',46,blend('#122445',teal,q),600,'mm')
        for sgn in [-1,1]:
            x=960+sgn*425
            q2=step(t,1.46,1.8)
            if q2:
                txt(d,x,398,'50%',60,blend('#112441',white,q2),600,'mm')
                line(d,[(x-sgn*245,460),(x+sgn*245,460)],blend('#112441',slate,q2),3)
def cal(im,d,n,u):
    t=n-3+u
    def sig(x,asym=False):
        return 100+2000*(1-(1+(x/(580 if asym else 250))**(1 if asym else 1.15))**(-1.95 if asym else -1))
    def X(x):return 190+1420*math.log10(x/2)/math.log10(15000)
    def Y(y):return 775-y*.207
    labels=['Standards of known concentration','Four parameters','Allowing asymmetry','Read the curve backwards','Limit of detection','Limits of quantification']
    desc=['One dot per standard well','4PL    /    Symmetric on this scale','4PL    /    5PL with asymmetry','Sample signal to concentration','LOD    /    Estimated from variation near the blank','LLOQ and ULOQ    /    Recovery and predicted precision']
    head(d,labels[n-3],desc[n-3])
    txt(d,1810,162,'Illustrative fit',32,muted,500,'rm')
    # Use a linear y scale and a log x scale. Limits sit at nominal levels, except the LOD.
    xx,yy=X(125),Y(sig(125))
    if n==8:
        lo,hi=X(62.5),X(1000)
        s=step(u,.10,.62)
        if s:
            d.rectangle((lo,293,mix(lo,hi,s),776),fill='#114145')
    for j in range(1,5):
        y=Y(j*500)
        line(d,[(178,y),(1707,y)],grid,2)
    line(d,[(177,285),(177,776),(1710,776)],slate,3)
    txt(d,152,306,'Signal',33,gold,600,'rm')
    txt(d,950,868,'Concentration in the well   ·   pg/mL   ·   log scale',34,muted,500,'mm')
    for x in (10,100,1000,10000):
        line(d,[(X(x),776),(X(x),790)],muted,2)
        txt(d,X(x),811,f'{x:,}',32,muted,400,'mm')
    if n>=4:
        for m in range(2 if n==5 else 1):
            col=purple if m else (slate if n==5 else white)
            stop=step(u,.04,.89 if m else .80) if n==4 or m else 1
            pts=[(190+1420*i/740,Y(sig(2*15000**(i/740),m))) for i in range(1+int(stop*740))]
            line(d,pts,col,6 if n!=5 or m else 4)
            if n in (4,5):
                x,y=(790,350) if m else (1373,569)
                txt(d,x,y,'5PL' if m else '4PL',48,col,600)
                line(d,[(x,y+32),(x+89,y+32)],col,5)
        if n==5 and u>.41:
            a=step(u,.41,.59)
            txt(d,1730,682,'F test   /   Does the extra parameter help?',34,blend('#112446',white,a),500,'rm')
    for j in range(7):
        x=250*4**(j-3)
        for k in [-1,1]:
            a=step(t,.035+j*.10+k*.019,.3+j*.10+k*.019)
            p=X(x)
            y=Y(sig(x))+k*(6.4+1.8*sin(j*3))
            y=mix(767,y,a)
            if n==3 and a:line(d,[(p,775),(p,y)],'#45668d',2)
            circ(d,p,y,9*a,gold,night,2)
    if n==6:
        a=step(u,0,.23);b=step(u,.23,.55);c=step(u,.55,.8)
        txt(d,209,yy-44,'Sample',37,blend('#132747',gold,a),600)
        line(d,[(174,yy),(mix(174,xx,b),yy)],gold,5)
        circ(d,175,yy,10*a,gold)
        circ(d,xx,yy,b*14,gold,night,3)
        if c:
            line(d,[(xx,yy+12),(xx,mix(yy+12,776,c))],teal,5)
            circ(d,xx,mix(yy+12,776,c),9,teal)
            txt(d,xx+28,716,'125 pg/mL',42,blend('#102042',teal,c),600)
    if n>=7:
        q=step(t,4,4.39)
        x=X(8)
        dashed(d,(x,776),(x,mix(776,400,q)),red,4,10)
        txt(d,x,356,'LOD',38,blend('#142439',red,q),600,'mm')
        if n==7:
            dashed(d,(175,Y(sig(8))),(x,Y(sig(8))),red,3,9)
            txt(d,514,513,'Detection threshold',39,blend('#142439',red,q),600)
            line(d,[(x,Y(sig(8))),(482,513),(497,513)],red,3)
        if n==8:
            for x,lab,at in [(lo,'LLOQ',.15),(hi,'ULOQ',.57)]:
                q=step(u,at,at+.17)
                line(d,[(x,776),(x,mix(776,329,q))],teal,4)
                txt(d,x,293,lab,38,blend('#162743',teal,q),600,'mm')
            txt(d,(lo+hi)*.5,710,'Quantifiable range',38,blend('#114145',teal,step(u,.58,.86)),600,'mm')
def dilute(im,d,u):
    head(d,'Adjust for dilution','Use the factor applied to the sample before it went into the well')
    for i,(lab,value,col,sub) in enumerate([('In the well','125',white,'pg/mL'),('Dilution factor','4',gold,'1:4'),('Original sample','500',teal,'pg/mL')]):
        q=step(u,[0,.23,.53][i],[.15,.4,.77][i])
        x=355+602*i
        if q>0:
            a=18*(1-q)
            txt(d,x,387,lab,44,blend('#12274a',muted,q),500,'mm')
            line(d,[(x-132*q,456),(x+132*q,456)],col,4)
            txt(d,x,577+a,value,147,blend('#112546',col,q),600,'mm')
            txt(d,x,708+a,sub,48,blend('#112546',col,q),400,'mm')
            if i>0:txt(d,x-301,582,'×' if i==1 else '=',88,blend('#112648',white,q),400,'mm')
    txt(d,960,860,'Illustrative calculation',33,muted,400,'mm')
def stats(n,u):
    im,d=field((n-1+u)*8,points=False)
    if n<=2:distribution(im,d,n,u)
    elif n<=8:cal(im,d,n,u)
    else:dilute(im,d,u)
    return im
def ending(u):
    im,d=field(12+u*6)
    # Final bead mark resolves from the two scatter populations.
    rng=random.Random(1);e=step(u,0,.49)
    for j in range(250):
        k=j%2
        dx=rng.gauss(0,37+40*k);dy=rng.gauss(0,25)-dx*.63
        x=mix(575+740*k+dx,918+84*k,e)
        y=mix(444-k*178+dy,356-k*54,e)
        circ(d,x,y,4*(1-e),gold if k else red)
    if e>.05:mark(d,960,336,99*e)
    txt(d,960,548+24*(1-e),'LegendPlex Analyzer',106,white,600,'mm')
    txt(d,960,670,'From beads to concentrations',49,muted,400,'mm')
    line(d,[(960-286*e,773),(960+286*e,773)],teal,3)
    return im
