"""Move the approved mix on whole-frame edit boundaries, leaving all source word times intact."""
import hashlib, json
from pathlib import Path
import numpy as np
from voice3 import write_json, FRAME, RATE, read, VOICE, mix
from voice4 import timings
from cards5 import TITLE, CHAPTER, END
old=Path('work/v3/final')
work=Path('work/v5')
work.mkdir(exist_ok=True,parents=True)
base=Path('out/LegendPlex-Analyzer-explainer.mp4')
# Pauses are extra room for the final shots of the respective cues.
tails={'O2':36,'R8':34}
leads={'S1':48}
def retime(write=False):
    read()
    tl=json.loads((old/'voice_timeline.json').read_text())
    pcm=np.memmap(old/'speech.f32',mode='r',dtype='<f4')
    assert len(pcm)==tl['frames']*FRAME and tl['sample_rate']==RATE and tl['fps']==30
    frame=0
    parts=[]
    def silence(n):
        if write:parts.append(bytes(n*FRAME*4))
    for ci,ch in enumerate(tl['chapters']):
        assert hashlib.sha256((VOICE/ch['file']).read_bytes()).hexdigest()==ch['sha256']
        ch['start_frame']=frame
        gap=TITLE if ci==0 else CHAPTER if ci<=8 else 0
        silence(gap)
        frame+=gap
        ch['content_frame']=frame
        for key in ch['segment_ids']:
            seg=tl['segments'][key]
            before=leads.get(key,0)
            silence(before)
            move=frame+before-seg['f']
            length=seg['stop']-seg['f']
            after=tails.get(key,0) if key!='E2' else END-length
            piece=pcm[seg['f']*FRAME:seg['stop']*FRAME]
            add=0
            if key=='R8':
                # Room to read the available file formats, in the natural rest
                # after "figures". Use only a near-silent handle between words.
                at=round(479.50*RATE)
                add=54
                f=round(.006*RATE)
                assert np.max(abs(pcm[at-f:at+f]))<10**(-62/20)
                src=at-seg['audio_in_sample']+seg['source_in_sample']
                assert all(w['end']<(src-f)/RATE or w['start']>(src+f)/RATE for w in seg['words'])
                seg['hold']=dict(source_sample=src,begin=at+move*FRAME,samples=add*FRAME)
                if write:
                    cut=at-seg['f']*FRAME
                    lhs,rhs=piece[:cut].copy(),piece[cut:].copy()
                    ramp=(1-np.cos(np.linspace(0,np.pi,f)))*.5
                    lhs[-f:]*=ramp[::-1]
                    rhs[:f]*=ramp
                    parts.extend([lhs.tobytes(),bytes(add*FRAME*4),rhs.tobytes()])
            elif write:parts.append(piece.tobytes())
            silence(after)
            seg['f']=frame
            frame+=before+length+add+after
            seg['stop']=frame
            for k in ['on','audible_on','off','audible_off']:
                seg[k]=round(seg[k]+(move+(add if k.endswith('off') else 0))/30,6)
            seg['audio_in_sample']+=move*FRAME
            seg['audio_out_sample']+=(move+add)*FRAME
            seg['display_cuts']=[round(x+(move+(add if x>=479.32 else 0))/30,6) for x in seg['display_cuts']]
        ch['end_frame']=frame
    tl['frames']=frame
    tl['base']='work/v3/final/voice_timeline.json'
    tl['timebase']+=' Where present, hold inserts silence at a specified source sample.'
    if write:
        write_json(work/'voice_timeline.json',tl)
        with (work/'speech.f32').open('wb') as f:
            f.writelines(parts)
            assert f.tell()==frame*FRAME*4
    return timings(tl)
if __name__=='__main__':
    retime(True)
    mix(work)
