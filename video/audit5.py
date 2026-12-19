"""Count settled card frames in decoded picture, and check the entire window at each cut."""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import subprocess as sp
import numpy as np
from PIL import Image
from check5 import work,master,table,timestamp,subs
from edit5 import plan
from film5 import draw,motion
from cards5 import IN,READ,OUT
from voice3 import write_json

def select(ranges):
    expression='+'.join(r'between(n\,%d\,%d)'%(a,b-1) if b-a>1 else r'eq(n\,%d)'%a for a,b in ranges)
    cmd=['ffmpeg','-nostdin','-v','error','-xerror','-threads','6','-i',master,'-filter_threads','3',
         '-vf',f'select={expression},scale=960:540:flags=area,format=gray','-fps_mode','passthrough',
         '-threads','2','-f','rawvideo','pipe:1']
    with sp.Popen(cmd,stdout=sp.PIPE) as proc:
        for a,b in ranges:
            for f in range(a,b):
                frame=np.frombuffer(proc.stdout.read(960*540),np.uint8).reshape(540,960)
                yield f,frame
        assert proc.stdout.read(1)==b'' and proc.wait()==0

def reference(shot,i,bounds):
    return np.asarray(draw(shot,i,bounds).resize((960,540),Image.Resampling.BOX).convert('L')).astype('f')

def cards():
    rows,shots,bounds=plan()
    cuts=[x for x in shots if x.kind in ('brand','card')]
    cues=subs(master)
    ranges=[(x.f,x.stop) for x in cuts]
    frames=select(ranges)
    evidence=[]
    for shot in cuts:
        # Compare the actual letters in every frame with their settled pose.
        # The ROI leaves out the moving wells and particles to the right.
        if shot.kind=='card':
            roi=np.s_[167:351,43:510]
            start,end=IN,shot.n-OUT
            assert end-start==READ
        else:
            roi=np.s_[135:419,326:921]
            start,end=23,shot.n
        template=reference(shot,shot.n//2,bounds)[roi]
        bright=template>95
        assert bright.sum()>1800
        err=[];poses=[]
        for i in range(shot.n):
            f,im=next(frames)
            assert f==shot.f+i
            if i in (0,shot.n-1):
                assert np.mean(abs(reference(shot,i,bounds)-im))<5
            if start<=i<end:
                e=float(np.mean(abs(template-im[roi])[bright]))
                assert e<11,(shot.key,f,e)
                err.append(e)
                if i in (start,end-1):poses.append(im[60:480,547:948].astype('f'))
        motion_score=float(np.mean(abs(poses[1]-poses[0])))
        if shot.kind=='card':assert motion_score>2.0
        if shot.key!='E2':assert not any(a<shot.stop/30 and b>shot.f/30 for a,b,c in cues)
        assert len(err)>=150
        evidence.append(dict(card=shot.key,first_frame=shot.f,stop_frame=shot.stop,first=timestamp(shot.f/30),
                out=timestamp(shot.stop/30),duration_s=round(shot.n/30,4),read_in=timestamp((shot.f+start)/30),
                read_out=timestamp((shot.f+end)/30),settled_frames=len(err),settled_s=round(len(err)/30,4),
                worst_text_luma_error=round(max(err),3),plate_change=round(motion_score,3)))
    assert next(frames,None) is None
    table('card_checks.tsv',evidence)
    print('Checked',sum(x.n for x in cuts),'card frames and',sum(x['settled_frames'] for x in evidence),'settled frames',flush=True)

def verify_page(job):
    t,bounds,frame,observed=job
    assert motion(t,frame-t.f)==0
    src=reference(t,frame-t.f,bounds)
    delta=np.abs(src-observed)
    return round(float(np.mean(delta)),3),round(float(np.mean(delta[30:65,:220])),3)

def pages():
    rows,shots,bounds=plan()
    screens=[x for x in shots if x.kind=='screen']
    ranges=[(f,f+1) for x in screens for f in (x.f,x.stop-1)]
    frames=select(ranges)
    def tasks():
        for x in screens:
            for f in (x.f,x.stop-1):
                n,im=next(frames)
                assert n==f
                yield x,bounds,f,im
        assert next(frames,None) is None
    with ProcessPoolExecutor(max_workers=4) as pool:
        metrics=list(pool.map(verify_page,tasks(),chunksize=2))
    evidence=[]
    for j,t in enumerate(screens):
        start,end=metrics[j*2:j*2+2]
        assert max(start+end)<7,(t.key,start,end)
        evidence.append(dict(shot=t.key,first_frame=t.f,first_mae=start[0],first_brand_mae=start[1],
                last_frame=t.stop-1,last_mae=end[0],last_brand_mae=end[1],full_first=True,full_last=True))
    table('window_checks.tsv',evidence)
    print('Full window at both ends of',len(screens),'browser shots',flush=True)
if __name__=='__main__':
    cards()
    pages()
