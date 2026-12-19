"""Verify deliverables, count the actual camera frames and sample the encoded film every two seconds."""
from pathlib import Path
import hashlib, json, re, subprocess as sp
from PIL import Image
import numpy as np
from edit3 import titles,chapters,stamp
from film3 import sample,motion,meta,marker,draw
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
        if t.kind=='card':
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
        if 'stays on your network' in body:assert 'Model check:' in body and '[model]' in body,t.key
        if t.src in ('split','g4pic','g4response','pairedQ','paired','numbers'):
            assert 'A4 IL-2 in G4' in ' '.join(body.split()),t.key
        if t.src in ('gatefacts','numbers'):assert ('F7' if t.src=='gatefacts' else 'G4')+'.A4.analyte' in body
        if t.src=='g4response':assert 'one compact cloud' in body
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
    stats=[];framing=[];shotlist=[]
    for ch in titles:
        a,b=bounds[ch];name='Cold open' if ch==titles[0] else ch
        line='## '+name+' · '+stamp(a)+' – '+stamp(b)
        shotlist.extend([line,'','| In | Out | Cue | View | Source |','|---|---|---|---|---|'])
        block=[t for t in shots if t.chapter==ch]
        if any(t.kind=='screen' for t in block):
            framing.extend([line,'','| In – out | Cue | Task | Lead | Return | **Full** | Full % | **Close** | Steady | Peak |','|---|---|---|---:|---:|---:|---:|---:|---:|---:|'])
        for t in block:
            tag=' '.join(t.label.split())
            src=f'[{t.key}]({t.file(".time.json")})' if t.kind=='screen' else 'Chapter card' if t.kind=='card' else 'art2.py'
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
    if final:return
    head=['# Third cut · Full window and close views','',
       '[Silent picture](out/third_cut_silent.mp4) · [Review player](review3.html) · [Shot list](shotlist3.md) · [Narration](script3.md) · [Two-second frames](REVIEW_FRAMES3/)','',
       f'Across {len(stats)} browser shots, the full window occupies {sec(wide)} seconds and closer views occupy {sec(near)} seconds. {sum(s[6]==0 for s in stats)} shots stay wide throughout. Each starts and ends on the whole window.','',
       'The browser fills 1920 × 1016 pixels between a 60-pixel chapter strip and a four-pixel progress line. Only the model identifier is masked. Gold marks the subject. A detail grows out of the full page and returns to the same spot. In the two attachment views, panels 3 and 5 enlarge side by side from the exact images sent for F7 and G4. Peak scale there is relative to the thumbnail.','',
       'Timings follow the silent picture at 30 fps. Full includes the lead and return at 1×. Close includes both moves and the steady hold at peak size. These add to the shot length within rounding. The percentage counts full frames. Short inserts stay wide, while longer replies allow extra reading time. Each final build writes fresh counts to `work/v3/final/framing.tsv`.','']
    Path('FRAMING3.md').write_text('\n'.join(head+framing)+'\n')
    Path('shotlist3.md').write_text('# Third cut · Shot list\n\n[Framing](FRAMING3.md) · [Review](review3.html) · [Script](script3.md)\n\n'+ '\n'.join(shotlist)+'\n')
    script=['# LegendPlex Analyzer · Voice script','','[Chapters](voice/chapters.json) · [Picture](out/third_cut_silent.mp4) · [SRT](out/third_cut_silent.srt) · [WebVTT](out/third_cut_silent.vtt)','',
            'Times mark picture cues. The eight chapter cards are silent.','']
    data=[]
    for ch in titles:
        name='Cold open' if ch==titles[0] else ch
        script+=['## '+name,'','| In | ID | Display | Spoken |','|---|---|---|---|']
        for t in shots:
            if t.chapter==ch and t.kind=='card':data.append([t.f/30,'Card',name,t.label,[[t.f/30,t.label]]])
        for r in rows:
            if r['chapter']!=ch:continue
            script.append(f"| {stamp(r['f'])} | {r['id']} | {r['display']} | {r['spoken']} |")
            data.append([r['f']/30,r['id'],name,r['display'],[[t.f/30,t.label] for t in shots if t.cue==r['id']]])
        script.append('')
    Path('script3.md').write_text('\n'.join(script)+'\n')
    html=Path('player.template').read_text()
    for k,v in [('First cut','Third cut'),('first_cut','third_cut_silent'),('script.md','script3.md'),('shotlist.md','shotlist3.md'),('REVIEW_FRAMES/','REVIEW_FRAMES3/'),('<a href="narration.json">','<a href="FRAMING3.md">Framing</a><a href="out/third_cut_silent.srt">SRT</a><a href="out/third_cut_silent.vtt">VTT</a><a href="narration.json">'),('___LENGTH___',str(shots[-1].stop/30)),('___TIMELINE___',json.dumps(data,ensure_ascii=False).replace('</','<\\/'))]:html=html.replace(k,v)
    Path('review3.html').write_text(html)
def extract(movie,shots,bounds,work):
    root=Path('REVIEW_FRAMES3');root.mkdir(exist_ok=True)
    tmp=work/'extract';tmp.mkdir(exist_ok=True)
    sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-y','-threads','7','-i',movie,'-filter_threads','4','-vf',r'select=not(mod(n\,60)),scale=1280:720:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt601,format=yuvj444p','-fps_mode','passthrough','-start_number','0','-q:v','2','-threads','3',str(tmp/'%04d.jpg')],check=True)
    index=[];names=[]
    for i,f in enumerate(range(0,shots[-1].stop,60)):
        s=i*2;name=root/f'{s//60:02d}m{s%60:02d}s.jpg'
        (tmp/f'{i:04d}.jpg').replace(name);names.append(name)
        t=next(x for x in shots if x.f<=f<x.stop)
        with Image.open(name) as im:
            assert im.size==(1280,720)
            actual=np.asarray(im.convert('L')).astype('f')
        ref=np.asarray(draw(t,f-t.f,bounds).resize((1280,720),Image.Resampling.LANCZOS).convert('L')).astype('f')
        err=np.abs(ref-actual)
        diff=float(err.mean())
        assert diff<5 and float(actual.std())>8,(t.src,name,diff)
        index.append([name.name,f,t.cue,t.key,round(diff,4),hashlib.sha256(name.read_bytes()).hexdigest()])
    assert set(names)==set(root.glob('*.jpg'))
    (work/'frame_index.tsv').write_text('file\tframe\tcue\tshot\tmean_luma_error\tsha256\n'+''.join('\t'.join(map(str,r))+'\n' for r in index))
    print(len(index),'two-second samples, maximum mean luma error',max(r[4] for r in index))
    grid(names,512,3,4,'v3/silent/page')
