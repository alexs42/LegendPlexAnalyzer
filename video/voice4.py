"""Sample-accurate edits from verified word alignments. Source and master times are in seconds."""
from pathlib import Path
import math, subprocess as sp, hashlib, json
import numpy as np
import voice3 as v
from voice3 import RATE,FRAME

CARD=24
FADE=round(.012*RATE)
RAMP=(.5-.5*np.cos(np.linspace(0.,np.pi,FADE))).astype('f')

def source_splits(data,segments):
    """Keep every sample. Pick a splice *inside* each word-identified boundary.
    Quiet is a safety check on the fade handles, never a segmentation criterion.
    """
    cuts=[0]
    for prev,nxt in zip(segments,segments[1:]):
        a,b=prev['words'][-1],nxt['words'][0]
        target=(a['ctc_end']+b['ctc_start'])/2
        lo=a['end']+.025
        hi=min(b['start']-.025,b['ctc_start']-.055)
        if hi<=lo:raise ValueError(f"{prev['id']} / {nxt['id']} has no safe room for fades")
        center=round(RATE*min(hi,max(lo,target)))
        cuts.append(center)
    cuts.append(len(data))
    for p in cuts:
        region=data[max(0,p-FADE):p+FADE]
        if np.mean(region**2)>1.e-7:
            raise ValueError(f'No quiet fade handle at source {p/RATE:.5f}s')
    return cuts

def display_boundaries(r,words,offset):
    # Translate each display token to one or more known spoken tokens.
    expanded={'il-6':'interleukin six','il-10':'interleukin ten','il-5':'interleukin five',
              'b4':'b four','a3':'a three','a7':'a seven','f7':'f seven','d2':'d two',
              'g4':'g four','b10':'b ten','10,000':'ten thousand','10':'ten','1':'one','2':'two',
              'ng/ml':'nanograms per milliliter','pg/ml':'picograms per milliliter'}
    out=[]; i=0
    for t in r['display'].split():
        t=t.lower().strip(',.?!').replace('’',"'")
        expected=expanded.get(t,t.replace('-',' ')).split()
        j=i+len(expected)
        if [w['word'] for w in words[i:j]]!=expected:
            raise ValueError(f"{r['id']}: cannot align display token {t}")
        if i:
            boundary=(words[i-1]['end']+words[i]['start'])/2
            out.append(round(boundary+offset,6))
        i=j
    if i!=len(words):raise ValueError('Incomplete caption mapping for '+r['id'])
    return out

def prepare(work):
    work.mkdir(exist_ok=True,parents=True)
    chs=v.read()
    missing=[c['file'] for c in chs if not (v.VOICE/c['file']).is_file()]
    if missing:raise ValueError('Missing chapter audio: '+', '.join(missing))
    sp.run(['venv/bin/python','-u','align4.py',str(work)],check=True)
    alignment=json.loads((work/'alignment.json').read_text())
    rows={r['id']:r for r in json.loads(Path('narration.json').read_text())}
    segments={}; chapters=[]; frame=0; previous=0.
    # Keep individual source sample indexes as well as absolute frames. Never
    # resample speech to compensate for picture length or cut a source word.
    with (work/'speech.f32').open('wb') as f:
        for ci,ch in enumerate(chs):
            info=alignment['chapters'][ch['id']]
            path=v.VOICE/ch['file']
            data=v.decode(path)
            items=info['segments']
            if (info['sha256']!=hashlib.sha256(path.read_bytes()).hexdigest() or
                [s['id'] for s in items]!=ch['segment_ids'] or len(data)!=round(info['duration']*RATE)):
                raise ValueError('Audio changed or missing segment in '+str(path))
            lufs,peak=v.measure(v.raw(),data.tobytes())
            if not math.isfinite(lufs):raise ValueError('No measurable voice in '+str(path))
            gain=-19.01-lufs
            cuts=source_splits(data,items)
            entry=dict(id=ch['id'],title=ch['title'],file=ch['file'],sha256=info['sha256'],
                       samples=len(data),start_frame=frame,segment_ids=ch['segment_ids'],gain_db=round(gain,5))
            if 1<=ci<=8:
                f.write(bytes(CARD*FRAME*4));frame+=CARD
            entry['content_frame']=frame
            for k,item in enumerate(items):
                name=item['id']
                words=item['words']
                first=words[0]['start']; last=words[-1]['end']
                a,b=cuts[k:k+2]
                samples=data[a:b].copy()
                # Measure independent acoustic support over the ENTIRE retained
                # interval, including weak consonants well outside CTC spikes.
                active=np.flatnonzero(np.abs(samples)>10**(-60/20))
                if len(active)<RATE*.1:raise ValueError(f'{name}: no usable audio')
                voice_in=(a+int(active[0]))/RATE
                voice_out=(a+int(active[-1])+1)/RATE
                if max(abs(first-voice_in),abs(last-voice_out))>.50:
                    raise ValueError(f'{name}: word and waveform disagree {first,voice_in,last,voice_out}')
                if not a+FADE<=round(first*RATE)<round(last*RATE)<=b-FADE:raise ValueError(f'{name}: clipped word')
                samples[:FADE]*=RAMP
                samples[-FADE:]*=RAMP[::-1]
                # Keep source pauses; add room for captions and picture where needed.
                # Eight 0.8 s title cards plus natural handles give about one second.
                lead=.14 if ci==0 and not k else .06 if k==0 else 0.
                before=max(0,math.ceil(RATE*lead),math.ceil((previous+.54-frame/30-first)*RATE+a) if frame else 0)
                tail=(.74 if ci==9 else .05) if k==len(items)-1 else .0
                n=math.ceil((before+len(samples)+tail*RATE)/FRAME)
                master=frame*FRAME+before
                offset=(master-a)/RATE
                def dest(sec):return round(sec+offset,6)
                on,off=dest(first),dest(last)
                if not (frame/30<=dest(voice_in)<dest(voice_out)<=(frame+n)/30 and
                        frame/30<=on<off<=(frame+n)/30 and (not segments or on-previous>=.35)):
                    raise ValueError('Bad edit at '+name)
                segments[name]=dict(file=ch['file'],f=frame,stop=frame+n,on=on,off=off,
                    source_start=first,source_end=last,source_in_sample=a,source_out_sample=b,
                    audio_in_sample=master,audio_out_sample=master+len(samples),
                    audible_on=dest(voice_in),audible_off=dest(voice_out),
                    display_cuts=display_boundaries(rows[name],words,offset),**item)
                f.write(bytes(before*4))
                f.write((samples*10**(gain/20)).astype('<f4').tobytes())
                f.write(bytes((n*FRAME-before-len(samples))*4))
                previous=off;frame+=n
            entry['end_frame']=frame
            chapters.append(entry)
        if f.tell()!=frame*FRAME*4 or list(segments)!=list(rows):raise ValueError('Incomplete voice assembly')
    timeline=dict(sample_rate=RATE,frames=frame,fps=30,fade_samples=FADE,
        model=alignment['model'],model_sha256=alignment['model_sha256'],method=alignment['method'],
        timebase='Source word times in decoded MP3 seconds. on/off are aligned master seconds. audible_on/off measure the retained waveform. f/stop are half-open picture frames. Sample ranges are half-open at 48000 Hz.',
        references=alignment['references'],chapters=chapters,segments=segments)
    v.write_json(work/'voice_timeline.json',timeline)
    return timings(timeline)

def timings(timeline):
    fields=('f','stop','on','off','display_cuts','audible_on','audible_off')
    return {key:{k:item[k] for k in fields} for key,item in timeline['segments'].items()}
