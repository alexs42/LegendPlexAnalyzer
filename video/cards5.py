"""StanicLab title, intertitles and final invitation. Coordinates are full HD."""
from art import (Image,ImageDraw,Path,lru_cache,field,step,mix,txt,textwidth,circ,line,mark,
                 white,muted,blend,flare,exp,sin,pi,chapters,night,warm)
IN=15
READ=159
OUT=12
CHAPTER=IN+READ+OUT
TITLE=198
END=192
teal='#2ee6cc'
brand=Path('../brand/BadgerLogo.png')
title_lines=('StanicLab','LegendPlex Analyzer Software v0.1.0','with Local & Cloud AI Assistants')
messages=(
    '',
    'How a bead carries two signals',
    'How a signal becomes a concentration',
    'Open a folder of cytometer files',
    'Build a plate map with the Assistant',
    'Check the fit when a gate misses the beads',
    'Spot a split the Assistant missed',
    'See how one standard changes the range',
    'Check the results and export the report',
)
@lru_cache(2)
def tile(w):
    with Image.open(brand) as src:
        h=round(w*src.height/src.width)
        art=src.convert('RGB').resize((w,h),Image.Resampling.LANCZOS)
    alpha=Image.new('L',(4*w,4*h))
    ImageDraw.Draw(alpha).rounded_rectangle((0,0,4*w-1,4*h-1),radius=4*round(w*.078),fill=255)
    return art,alpha.resize(art.size,Image.Resampling.LANCZOS)

def emblem(im,x,y,width):
    picture,shape=tile(width)
    w,h=picture.size
    x,y=round(x-w/2),round(y-h/2)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((x-3,y-3,x+w+2,y+h+2),radius=round(w*.078)+3,fill='#476381')
    im.paste(picture,(x,y),shape)

def lattice(d,t):
    # Edge of the same 96-well grid that comes into view at the chapters.
    for j in range(8):
        for i in range(12):
            x=1137+i*66+j*15+4*t
            y=34+j*58-i*11+8*sin(t*.45+i*.24)
            level=step(x,1260,1930)*(1-step(y,56,296))
            if level<.01:continue
            f=exp(-((i+j*.75-t*1.8)/2.6)**2)
            c=blend('#0f213d',teal,(.09+.32*f)*level)
            circ(d,x,y,13,None,c,2)
            circ(d,x,y,6,c)
def branded(i,n,closing=False):
    time=i/30
    im,d=field(time*.7,'#143059')
    lattice(d,time)
    # All three lines are in frame from the first exposure. The image is
    # shown at a single scale with a rounded clip, without colour grading.
    ease=step(i,0,18)
    x=664
    emblem(im,347,540,478)
    txt(d,x,344+10*(1-ease),title_lines[0],84,teal,600)
    line(d,[(x+4,422),(x+4+round(224*mix(.12,1,step(i,0,22))),422)],teal,5,True)
    if not closing:
        size=68
        while textwidth(title_lines[1],size,600)>1150:size-=1
        txt(d,x,528+14*(1-step(i,1,20)),title_lines[1],size,white,600)
        txt(d,x,642+16*(1-step(i,2,22)),title_lines[2],53,muted,400)
    else:
        txt(d,x,504+12*(1-ease),'LegendPlex Analyzer',81,white,600)
        txt(d,x+3,610+10*(1-ease),'Open the demonstration plate',51,white,500)
        txt(d,x+3,704,'Launch the app and follow the link it opens.',39,muted,400)
        txt(d,x+3,779,'For research use only',33,teal,500)
    return im

def chapter(ch,i,n):
    meta=chapters[ch];col=meta['color'];num=meta['num'];time=i/30
    assert n==CHAPTER
    im,d=field(time*.83)
    q=step(i,0,IN)
    lift=step(i,n-OUT,n-1)
    strength=(.32+.68*q)*(1-.72*lift)
    # A floating plate. Two wells of interest remain fixed in the plate
    # reference frame while the reading light traverses its columns.
    scale=2
    plate=Image.new('RGBA',(910*scale,790*scale))
    g=ImageDraw.Draw(plate)
    for j in range(8):
        for k in range(12):
            x=86+59*k+17*j+4.9*time
            y=232+62*j-9*k-3.1*time+6*sin(.6*time+.18*k)
            spot=exp(-((k+.75*j+1.8-time*3.42)/2.7)**2)
            level=.23+.55*spot
            radius=13.1+j*.91+2.8*spot
            color=blend('#152a4d',col,level)
            circ(g,scale*x,scale*y,scale*radius,None,color,scale*3)
            circ(g,scale*x,scale*y,scale*radius*.54,blend('#152744',color,.8))
            if (k,j) in ((2,0),(6,5)):
                circ(g,scale*x,scale*y,scale*(7+1.8*sin(time*1.5+k)),warm)
    small=plate.resize((910,790),Image.Resampling.LANCZOS)
    im.paste(small,(990,147),small)
    mark(d,126,124,31)
    txt(d,185,122,'LegendPlex Analyzer',39,white,600)
    x=101-18*(1-q)+7*lift
    def tone(color):return blend('#0e1f39',color,strength)
    txt(d,x+4,380,f'CHAPTER   {num:02}',34,tone(col),600)
    line(d,[(x+6,425),(x+6+193*strength,425)],tone(col),5)
    size=95 if textwidth(ch,95,600)<910 else 81
    txt(d,x,531,ch,size,tone(white),600)
    msg=messages[num]
    assert textwidth(msg,42,400)<942
    txt(d,x+4,634,msg,42,tone(muted),400)
    for j in range(8):
        circ(d,115+j*43,935,8 if num==j+1 else 5,col if num==j+1 else '#496181')
    return im
