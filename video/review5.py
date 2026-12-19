"""Read regularly spaced frames from the actual delivery. Pair with parsed WebVTT without covering the picture."""
import csv, hashlib, re, json, subprocess as sp, sys
from html import escape
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from PIL import Image
import numpy as np
import film5 as film
import edit5
from check5 import subs, master, work, table, timestamp, digest, write_json
from voice4 import timings

dirpath=work/'frames'
timeline=json.loads((work/'voice_timeline.json').read_text())
rows,shots,bounds=edit5.plan(timings(timeline))
end=shots[-1].stop
regular=set(range(0,end,60))

def moments():
    allframes=set(regular)
    for shot in shots:
        if not any(shot.f<=n<shot.stop for n in regular):
            allframes.add((shot.f+shot.stop)//2)
        if shot.kind=='card':allframes.update([shot.f+15,shot.stop-13])
        if shot.key=='launch':allframes.update([shot.f+20,shot.f+61])
        if shot.kind!='screen':continue
        if shot.event is not None:
            allframes.add(shot.f+round((shot.n-1)*shot.event))
        if shot.focus and not any(shot.f<=n<shot.stop and film.motion(shot,n-shot.f)==1 for n in regular):
            a,b,c,d,e=shot.move
            if c:allframes.add(shot.f+a+b+c//2)
    return sorted(allframes)
def extract(frames):
    dirpath.mkdir(exist_ok=True)
    sel=r'not(mod(n\,60))'+''.join(r'+eq(n\,%d)'%n for n in frames if n not in regular)
    sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','6','-y','-i',master,'-filter_threads','3',
            '-vf',f'select={sel},scale=1280:720:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt601,format=yuvj444p',
            '-fps_mode','passthrough','-start_number','0','-q:v','2','-threads','3',str(dirpath/'%04d.jpg')],check=True)
    assert len(list(dirpath.glob('*.jpg')))==len(frames)

def verify(arg):
    i,n,cap=arg
    path=dirpath/f'{i:04d}.jpg'
    shot=next(t for t in shots if t.f<=n<t.stop)
    with Image.open(path) as im:
        assert im.size==(1280,720)
        actual=np.asarray(im.convert('L'),dtype='f')
    ref=film.draw(shot,n-shot.f,bounds).resize((1280,720),Image.Resampling.LANCZOS).convert('L')
    mean=float(np.mean(np.abs(actual-np.asarray(ref,dtype='f'))))
    if (actual.std()<8 and shot.key!="launch") or mean>=5:raise ValueError(f'Unexpected frame at {n} for {shot.key} ({mean})')
    return dict(file=str(path.relative_to(work)),frame=n,clock=timestamp(n/30),series='2s' if n in regular else 'detail',
                segment=shot.cue,view=shot.key,caption=cap,mean_error=round(mean,4),sha256=digest(path))

def run(skip=False):
    points=moments()
    if not skip:extract(points)
    cues=subs(master)
    def at(n):return next((s for a,b,s in cues if a<=n/30<b),'')
    args=[(i,n,at(n)) for i,n in enumerate(points)]
    records=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        for r in pool.map(verify,args,chunksize=5):
            records.append(r)
            if not len(records)%50:print('Compared',len(records),'frames',flush=True)
    assert {r['view'] for r in records}=={s.key for s in shots}
    table('frame_index.tsv',records)
    html=['''<!doctype html><html lang="en"><meta charset="utf-8"><title>LegendPlex Analyzer · Picture and captions</title>
<style>body{margin:auto;max-width:1280px;background:#0c1729;color:#fff;font:18px/1.5 system-ui}
img{width:100%;display:block}figure{margin:2rem 0 4rem;scroll-margin:20px}
figcaption{background:#192d48;padding:14px 18px}a{color:#67e4d3}small{color:#98bedb}
#regular:checked~.extra{display:none}button,input{accent-color:#67e4d3}</style>
<h1>LegendPlex Analyzer · Picture and captions</h1>
<p>Each image is a decoded 1280 × 720 frame. The caption beneath it comes from the final sidecars.</p>
<input id="regular" type="checkbox" checked> <label for="regular">Show only the two-second series</label>''']
    for r in records:
        mode='extra' if r['series']!='2s' else 'regular'
        code='f'+str(r['frame'])
        caption=escape(r['caption']) if r['caption'] else '<small>Caption off</small>'
        html.append(f'''<figure class="{mode}" id="{code}"><img loading="lazy" width="1280" height="720" style="height:auto" alt="{r['view']}" src="{r['file']}">
<figcaption><a href="#{code}">{r['clock']}</a> · {r['segment']} · {r['view']} &nbsp; {caption}</figcaption></figure>''')
    (work/'frames.html').write_text('\n'.join(html)+'\n</html>\n')
    checks=dict(samples=len(regular),extras=len(records)-len(regular),shots=len(shots),
                max_mean_luma_error=max(r['mean_error'] for r in records),
                captions_on=sum(bool(r['caption']) for r in records if r['series']=='2s'))
    write_json(work/'picture_checks.json',checks)
    print(checks)
if __name__=='__main__':run('again' in sys.argv)
