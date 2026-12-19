"""Check the encoded timebase, narration and sources. Extract exact frames at 00:00, 00:02, ..."""
import os,json,re,subprocess as sp,math,sys
from pathlib import Path
from PIL import Image
from score import cues,parts,chapters
from grid import grid
root=Path('REVIEW_FRAMES')
root.mkdir(exist_ok=True)
def probe(path,frames):
    data=json.loads(sp.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,codec_name,width,height,nb_frames,pix_fmt,r_frame_rate,avg_frame_rate,duration','-of','json',str(path)]))
    ss=data['streams']
    print(path,ss,flush=True)
    assert len(ss)==1
    s=ss[0]
    assert s['codec_name']=='h264' and s['pix_fmt']=='yuv420p'
    assert (s['width'],s['height'])==(1920,1080)
    assert s['r_frame_rate']==s['avg_frame_rate']=='30/1'
    assert int(s['nb_frames'])==frames and abs(float(s['duration'])-frames/30)<.002
def verify():
    probe('out/first_cut.mp4',cues[-1]['stop'])
    for k,out in enumerate(['assay','statistics'],1):
        probe('out/'+out+'.mp4',sum(c['n'] for c in cues if chapters[c['chapter']]['num']==k))
    narration=json.loads(Path('narration.json').read_text())
    assert len(narration)==sum(bool(c['text']) for c in cues)
    for msg in narration:
        c=next(x for x in cues if x['id']==msg['id'])
        assert msg['chapter']==c['chapter'] and msg['text']==c['text'] and not re.search(r'[0-9]',msg['text'])
        assert round(msg['start']*30)==c['f'] and round(msg['duration']*30)==c['n']
    for c in cues:
        for v in c['views']:
            for name in [v.src]+([v.side[0]] if v.side else []):
                x=Path(os.environ.get('TAKES','recordings'))/name
                assert Image.open(x.with_suffix('.png')).size==(3840,2160)
                slate=json.loads(x.with_suffix('.json').read_text())
                assert not re.search(r'/home/|/mnt/|/Users/|[A-Z]:\\|localhost|127\.0\.0\.1',slate['text'],re.I), name
    print('Checked',len(narration),'narration segments and all camera sources.',flush=True)
def extract():
    tmp=Path('work/extract')
    tmp.mkdir(exist_ok=True)
    sp.run(['ffmpeg','-v','error','-xerror','-y','-threads','7','-i','out/first_cut.mp4','-filter_threads','4','-vf',r'select=not(mod(n\,60)),scale=1280:720:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt601,format=yuvj444p','-fps_mode','passthrough','-start_number','0','-q:v','2','-threads','3',str(tmp/'%04d.jpg')],check=True)
    samples=[]
    names=[]
    for i,f in enumerate(range(0,cues[-1]['stop'],60)):
        s=2*i
        name=root/f'{s//60:02d}m{s%60:02d}s.jpg'
        (tmp/f'{i:04d}.jpg').replace(name)
        names.append(name)
        c=next(x for x in cues if x['f']<=f<x['stop'])
        a,b,v=next(z for z in parts(c) if z[0]<=f<z[1])
        samples.append([name.name,f,c['id'],v.src if v else c['chapter']])
    assert set(names)==set(root.glob('*.jpg'))
    Path('work/frame_index.tsv').write_text('file\tframe\tcue\tsource\n'+''.join('\t'.join(map(str,r))+'\n' for r in samples))
    print('Extracted',len(names),'frames at 1280 x 720',flush=True)
    check_captions(names)
    grid(names,384,4,5,'check')
def check_captions(names):
    # Check the pixels in the encoded review, not just the edit list. A
    # two-pixel guard band avoids the progress bar and edge resampling.
    import numpy as np
    from film import sub
    scores=[]
    for i,path in enumerate(names):
        c=next(c for c in cues if c['f']<=60*i<c['stop'])
        if not c['text']:continue
        expected=sub(c['text']).crop((0,10,1920,166)).resize((1280,104),Image.Resampling.LANCZOS).convert('L')
        with Image.open(path) as im:
            actual=im.crop((0,612,1280,716)).convert('L')
        score=np.corrcoef(np.asarray(expected).ravel(),np.asarray(actual).ravel())[0,1]
        assert score>.98,(path,c['id'],score)
        scores.append(score)
    print('Verified caption pixels on',len(scores),'samples and',len(names)-len(scores),'title samples without narration.')
if __name__=='__main__':
    verify()
    if '--verify' not in sys.argv:extract()
    from review import write_review
    write_review()
