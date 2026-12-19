"""Screen individual completed reels on the final 60-frame grid. Verify against the muxed master."""
from pathlib import Path
import sys,subprocess as sp,csv,json
from edit5 import plan
from film5 import dest,join
from check5 import work,subs,master,timestamp,digest,table
from PIL import Image
from voice3 import write_json
folder=work/'screening'
folder.mkdir(exist_ok=True)
def sample(lo,hi):
    rows,shots,bounds=plan()
    group=shots[lo:hi]
    cues=subs(work/master.name if (work/master.name).with_suffix('.srt').exists() else master)
    reelpath=work/'reels'
    for k in group:assert dest(k,bounds,reelpath).is_file(),k.key
    movie=folder/'check.mp4'
    join(group,bounds,reelpath,movie)
    start=group[0].f
    stop=group[-1].stop
    first=(start+59)//60
    vf=rf'select=not(mod(n+{start}\,60)),scale=1280:720:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt601,format=yuvj444p'
    sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','6','-y','-i',movie,'-filter_threads','3',
            '-vf',vf,'-fps_mode','passthrough','-start_number',str(first),'-q:v','2','-threads','3',str(folder/'%04d.jpg')],check=True)
    items=[]
    for n in range(first*60,stop,60):
        path=folder/f'{n//60:04d}.jpg'
        assert Image.open(path).size==(1280,720)
        shot=next(t for t in group if t.f<=n<t.stop)
        cap=next((s for a,b,s in cues if a<=n/30<b),'')
        rec=dict(frame=n,clock=timestamp(n/30),shot=shot.key,caption=cap,sha256=digest(path))
        (path.with_suffix('.json')).write_text(json.dumps(rec,ensure_ascii=False))
        items.append(rec)
    print('Screening from',first*2,'to',items[-1]['frame']//30,'seconds, including',len(items),'samples')
def verify():
    rows=[]
    for r in csv.DictReader((work/'frame_index.tsv').open(),delimiter='\t'):
        if r['series']!='2s':continue
        n=int(r['frame'])
        path=folder/f'{n//60:04d}.json'
        a=json.loads(path.read_text()) if path.is_file() else {}
        same=a.get('sha256')==r['sha256'] and a.get('caption')==r['caption']
        if not same:print('Check master',r['clock'],r['view'])
        rows.append(dict(frame=n,same_picture_and_caption=same))
    table('screening.tsv',rows)
    print(sum(r['same_picture_and_caption'] for r in rows),'of',len(rows),'identical')
if __name__=='__main__':
    if len(sys.argv)==1:
        for i,t in enumerate(plan()[1]):print(i,t.key,t.f)
    elif sys.argv[1]=='verify':verify()
    else:sample(*map(int,sys.argv[1:]))
