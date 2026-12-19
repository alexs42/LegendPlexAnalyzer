"""Verify deliverables, count the actual camera frames and sample the encoded film every two seconds."""
from pathlib import Path
import hashlib, json, re, subprocess as sp
from PIL import Image
import numpy as np
from edit5 import titles,chapters,stamp
from film5 import sample,motion,meta,marker,draw
from voice3 import measure,write_json,ROOT
from grid import grid
def check_movie(path,frames,sound=False):
    streams=json.loads(sp.check_output(['ffprobe','-v','error','-show_entries',
        'stream=codec_type,codec_name,width,height,nb_frames,pix_fmt,r_frame_rate,avg_frame_rate,duration,sample_rate,channels,start_time',
        '-of','json',path]))['streams']
    print(path,streams,flush=True)
    assert len(streams)==1+sound
    v=streams[0]
    assert v['codec_name']=='h264' and v['pix_fmt']=='yuv420p' and (v['width'],v['height'])==(1920,1080)
    assert int(v['nb_frames'])==frames and abs(float(v['duration'])-frames/30)<.002 and float(v['start_time'])==0
    assert v['avg_frame_rate']==v['r_frame_rate']=='30/1'
    check={'streams':streams}
    if sound:
        a=streams[1]
        assert a['codec_name']=='aac' and a['sample_rate']=='48000' and a['channels']==2
        assert float(a['start_time'])==0 and abs(float(a['duration'])-frames/30)<.024
        lufs,peak=measure(['-i',path])
        print('Final measured audio',lufs,'LUFS integrated,',peak,'dBTP')
        assert abs(lufs+16)<.5 and peak<-1.5
        check.update(integrated_lufs=lufs,true_peak_dbtp=peak)
    return check
def check_sources(shots,rows):
    assert len(rows)==67 and len(set(r['id'] for r in rows))==len(rows)
    for t in shots:
        if t.kind=='card' or t.key=='title':
            assert not any(r['on']<t.stop/30 and r['off']>t.f/30 for r in rows)
            continue
        if t.kind!='screen':continue
        assert motion(t,0)==motion(t,t.n-1)==0 and sum(t.move)==t.n
        if t.focus:
            l,y,r,b=t.focus
            assert 0<=l<r<=960 and 0<=y<b<=508 and t.factor>1.06,(t.key,t.factor,t.focus)
        j=meta(t.file('.time.json'))
        times=[a for a,b in j['frames']]
        assert len(times)>1 and all(a<b for a,b in zip(times,times[1:]))
        assert all((t.folder/'live'/b).is_file() for a,b in j['frames'])
        if j['events']:assert len(set(b for a,b in j['frames']))>1 and len(j['events'])==2
        for k in (0,t.n-1):
            with Image.open(sample(t,k)[0]) as im:assert im.size==(3840,2032)
        body=meta(t.file('.json'))['text']
        assert not re.search(r'/home/|/mnt/|/Users/|[A-Z]:\\|This model has not been checked yet',body,re.I),t.key
        if t.src not in ('report','reportdecisions'):
            assert 'StanicLab · LegendPlex Analyzer' in body,t.key
        if t.src in ('start','launch','recent'):
            assert all(a in body for a in ('Internal-use software of the Stanic Lab','v0.1.0')),t.key
        if 'stays on your network' in body:assert 'Model check:' in body and '[model]' in body,t.key
        if t.src in ('split','g4pic','g4response','pairedQ','paired','numbers'):
            assert 'A4 IL-2 in G4' in ' '.join(body.split()),t.key
        if t.src in ('gatefacts','numbers'):assert ('F7' if t.src=='gatefacts' else 'G4')+'.A4.analyte' in body
        if t.src=='g4response':assert 'one compact reporter cloud' in body
        if t.src=='paired':assert 'two' in body.lower()
        if t.src=='nightResult':assert '792' in body and '748' in body and 'Mean, adjusted' in body
        if t.src=='sources':assert 'Prepared before your last message' in body
        if t.src=='earlier':assert 'Keep' in body
        if t.phrase:
            l,y,r,b=t.focus
            for box in marker(t.file('.json'),t.phrase):
                assert l<=box[0]<box[2]<=r and y<=box[1]<box[3]<=b,(t.key,box,t.focus)
def sec(f):return f'{f/30:.2f}'
def camera_report(shots,bounds):
    from cards5 import messages
    stats=[];framing=[];shotlist=[]
    for ch in titles:
        a,b=bounds[ch];name='Cold open' if ch==titles[0] else ch
        line='## '+name+' · '+stamp(a)+' – '+stamp(b)
        heading='## Title and cold open · 00:00.00 – '+stamp(b) if ch==titles[0] else line
        shotlist.extend([heading,'','| In | Out | Cue | View | Source |','|---|---|---|---|---|'])
        block=[t for t in shots if t.chapter==ch]
        if any(t.kind=='screen' for t in block):
            framing.extend([line,'','| In – out | Cue | Task | Lead | Return | **Full** | Full % | **Close** | Steady | Peak |','|---|---|---|---:|---:|---:|---:|---:|---:|---:|'])
        for t in block:
            tag=' '.join(t.label.split())
            if t.kind=='card':tag=messages[chapters[ch]['num']]
            src=f'[{t.key}]({t.file(".time.json")})' if t.kind=='screen' else 'Chapter card' if t.kind=='card' else 'cards5.py' if t.kind=='brand' else 'art5.py'
            shotlist.append(f'| {stamp(t.f)} | {stamp(t.stop)} | {t.cue} | {tag} | {src} |')
            if t.kind!='screen':continue
            lead,rise,hold,fall,end=t.move
            if rise:rise-=1;hold+=1;fall-=1;end+=1
            full=lead+end;close=rise+hold+fall
            assert full==sum(motion(t,i)==0 for i in range(t.n))
            assert hold==sum(motion(t,i)==1 for i in range(t.n))
            peak=t.factor if rise else 1.
            stats.append([t.key,t.cue,t.f,t.stop,lead,rise,hold,fall,end,round(peak,5)])
            framing.append(f'| {stamp(t.f)} – {stamp(t.stop)} | {t.cue} | {tag} | {sec(lead)} | {sec(end)} | **{sec(full)}** | {full*100/t.n:.0f}% | **{sec(close)}** | {sec(hold)} | {peak:.2f}× |')
        for doc in (framing,shotlist):doc.append('')
    wide=sum(s[4]+s[8] for s in stats);near=sum(sum(s[5:8]) for s in stats)
    print(len(stats),'window shots, full',sec(wide),'closer',sec(near),'wide only',sum(s[6]==0 for s in stats))
    return stats,framing,shotlist,wide,near
def notes(rows,shots,bounds,work,final):
    stats,framing,shotlist,wide,near=camera_report(shots,bounds)
    (work/'framing.tsv').write_text('shot\tcue\tin\tout\tfull_start\tpush\tsteady\tpull\tfull_end\tfactor\n'+''.join('\t'.join(map(str,r))+'\n' for r in stats))
    write_json(work/'timing.json',{'cues':rows,'cuts':[vars(t) for t in shots]})
    (work/'framing.md').write_text('# Window and detail times\n\n'+'\n'.join(framing))
    (work/'shotlist.md').write_text('# Shot list\n\n'+'\n'.join(shotlist).replace('](recordings/','](../../recordings/'))
