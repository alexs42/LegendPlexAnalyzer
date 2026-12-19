"""Opening and splice inspection frames from the delivered MP4s."""
from PIL import Image,ImageFont,ImageDraw
import subprocess as sp
import html
from check6 import WORK,OUT,FILES,CUT,TAGS,clock,captions,active,table
from opening6 import SHOTS

REGULAR=list(range(0,CUT,15))
EXTRA=[f+i for f in [x[0] for x in SHOTS]+[CUT] for i in (-1,0)]
CUES=captions(OUT)

def grab(name,frames):
    selector='+'.join(f'eq(n\\,{n})' for n in frames)
    args=['ffmpeg','-loglevel','error','-xerror','-nostdin','-filter_threads','3','-threads','4',
          '-i',OUT/name,'-map','0:v','-an','-vf',f'select={selector},scale=1280:720:flags=lanczos,format=rgb24',
          '-fps_mode','passthrough','-frames:v',str(len(frames)),'-f','rawvideo','-']
    with sp.Popen(args,stdout=sp.PIPE) as p:
        for f in frames:
            im=Image.frombytes('RGB',(1280,720),p.stdout.read(1280*720*3))
            dest=WORK/'frames'/f'{TAGS[name]}-{f:04}.jpg'
            im.save(dest,quality=95,subsampling=0)
        assert p.wait()==0

def contact(tag,frames,label):
    font=ImageFont.truetype('work/plex500.ttf',16)
    for count in range(0,len(frames),6):
        part=frames[count:count+6]
        w,h=704,396
        board=Image.new('RGB',(2*w,((len(part)+1)//2)*(h+34)),'#0b1426')
        d=ImageDraw.Draw(board)
        for i,f in enumerate(part):
            x=(i%2)*w
            y=(i//2)*(h+34)
            with Image.open(WORK/'frames'/f'{tag}-{f:04}.jpg') as im:
                board.paste(im.resize((w,h),Image.Resampling.LANCZOS),(x,y))
            cue=active(CUES,f)
            text=CUES[cue-1][2].replace('\n',' ') if cue else ''
            d.text((x+10,y+h+5),clock(f),font=font,fill='#66efd4')
            d.text((x+110,y+h+5),text,font=font,fill='white')
        board.save(WORK/'review'/f'{label}-{count//6+1:02}.jpg',quality=93,subsampling=0)

def review():
    keyframes=sorted(set(REGULAR+EXTRA+[777]))
    grab(FILES[0],keyframes)
    contact('master',REGULAR,'opening')
    contact('master',EXTRA,'cuts')
    copies=[210,345,391,424,457,545,623,661,760,780]
    for name in FILES[1:]:
        grab(name,copies)
        contact(TAGS[name],copies,TAGS[name])
    parts=['''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>LegendPlex Analyzer · Opening review</title>
<style>body{max-width:1280px;margin:2rem auto;background:#091329;color:#eaf6ff;font:18px/1.6 system-ui}a{color:#44ebd7}
img{display:block;width:100%;height:auto}figure{margin:2rem 0 3rem}figcaption{background:#132b4e;padding:12px 16px}
small{color:#b1c9d6}input{accent-color:#3bd6c9}#reg:checked~.extra{display:none}main{margin:0 1vw}</style>
<main><h1>StanicLab · Opening review</h1><p>Half-second samples from the released master. Captions appear beneath the image when active.</p>
<input type="checkbox" id="reg" checked> <label for="reg">Show only the half-second samples</label>''']
    index=[]
    for f in keyframes:
        key=next((key for a,key,_ in reversed(SHOTS) if f>=a),'Title') if f<CUT else 'Chapter 01'
        cue=active(CUES,f)
        text=CUES[cue-1][2].replace('\n',' ') if cue else ''
        cls='regular' if f in REGULAR else 'extra'
        index.append(dict(frame=f,time=clock(f),series=cls,shot=key,caption=text))
        cuehtml=html.escape(text) or '<small>Caption off</small>'
        parts.append(f'<figure class="{cls}" id="f{f}"><img src="frames/master-{f:04}.jpg" alt="{key}" width="1280" height="720" loading="lazy"><figcaption><a href="#f{f}">{clock(f)}</a> · {key} &nbsp; {cuehtml}</figcaption></figure>')
    parts.append('</main></html>')
    (WORK/'opening.html').write_text('\n'.join(parts))
    table(WORK/'opening.tsv',index)
    print(len(REGULAR), 'half-second frames,',len(keyframes)-len(REGULAR),'extras')
if __name__=='__main__': review()
