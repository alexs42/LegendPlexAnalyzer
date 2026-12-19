"""Playback review, time and source checks, and second cut delivery notes."""
from edit2 import *
from film2 import motion,sample,metadata,dest,subtitle,chap_ranges
from qa import probe
from grid import grid
from PIL import Image
import subprocess as sp,re,sys,hashlib,numpy as np
from fontTools.ttLib import TTFont
root=Path('REVIEW_FRAMES2')
work=Path('work/v2')
def sec(n):return f'{n/30:.2f}'
def notes():
    msgs=narration()
    Path('narration.json').write_text(json.dumps(msgs,ensure_ascii=False,indent=2)+'\n')
    out=['# Second cut · Narration','','[Film](out/second_cut.mp4) · [Review](review2.html) · [Voice script](narration.json) · [Framing](FRAMING.md)','',
         'The film is silent. Subtitles follow the display column. Use the spoken column for recording.','']
    frames=['# Second cut · Full window and close views','','[Local review player](review2.html) · [Shot list](shotlist2.md) · [Narration](script2.md)','',
       'Each row is a continuous view of the browser. The full 16∶9 application window fits above the captions. The gold outline or tint marks the subject. Where detail matters, that area grows over the dimmed window and returns to its original place before the cut. All windows start and finish at 1×.','',
       'Times are in seconds at 30 fps, rounded to hundredths. **Full** includes the lead and the final return at 1×. **Close** includes both moves and the steady view at maximum size. **Steady** counts only that maximum. The two columns in bold add up to the duration, within rounding. The percentage counts full frames.','',
       'Overview shots and the brief opening inserts stay wide. Longer replies move closer sooner to allow reading. The answer tint starts in the full view and stays through the return. For F7 and G4, panels 3 and 5 grow side by side from the small thumbnail using the exact images sent to the model. Their scale is relative to that thumbnail. The window stays in place.','']
    shots=['# Second cut · Shot list','','[Framing](FRAMING.md) · [Review](review2.html) · [Script](script2.md)','',
           'In and out are elapsed minutes and seconds. Out marks the first frame of the following shot. Each browser reel includes the full page, capture times, cursor path and any click events.','']
    rows=[];stats=[]
    for ch in chapters:
        a,b=chap_ranges[ch]; chname='Cold open' if ch==titles[0] else ch
        title='## '+chname+' · '+stamp(a)+' – '+stamp(b)
        out.extend([title,'','| In | ID | Display | Spoken |','|---|---|---|---|'])
        shots.extend([title,'','| In | Out | Cue | View | Source |','|---|---|---|---|---|'])
        if any(t.kind=='screen' and t.chapter==ch for t in tasks):
            frames.extend([title,'','| In – out | Cue | Task | Lead | Return | **Full** | Full % | **Close** | Steady | Peak |','|---|---|---|---:|---:|---:|---:|---:|---:|---:|'])
        for c in cues:
            if c['chapter']!=ch:continue
            if c['text']:out.append(f"| {stamp(c['f'])} | {c['id']} | {c['text']} | {c['spoken']} |")
            names=[[max(t.f,c['f'])/30,t.label] for t in tasks if c in actors(t)]
            rows.append([c['start'],c['id'] if c['text'] else 'Card',chname,c['text'] or chapters[ch]['kicker'],names])
        for t in tasks:
            if t.chapter!=ch:continue
            src=f'[{t.src}]({t.file(".time.json")})' if t.kind=='screen' else 'Chapter card' if t.kind=='card' else 'art2.py'
            label=' '.join(t.label.split())
            shots.append(f'| {stamp(t.f)} | {stamp(t.stop)} | {who(t)} | {label} | {src} |')
            if t.kind!='screen':continue
            lead,rise,steady,fall,tail=t.move
            if rise:
                # The last frame of each eased move is already at its endpoint.
                rise-=1;steady+=1;fall-=1;tail+=1
            w=lead+tail; z=rise+steady+fall
            assert w==sum(motion(t,i)==0 for i in range(t.n))
            assert steady==sum(motion(t,i)==1 for i in range(t.n))
            frames.append(f'| {stamp(t.f)} – {stamp(t.stop)} | {who(t)} | {label} | {sec(lead)} | {sec(tail)} | **{sec(w)}** | {w*100/t.n:.0f}% | **{sec(z)}** | {sec(steady)} | {t.factor:.2f}× |')
            stats.append([t.src,t.f,t.stop,lead,rise,steady,fall,tail,f'{t.factor:.6f}'])
        for r in (out,frames,shots):r.append('')
    frames.insert(4,f'Across {len(stats)} browser tasks, {sum(r[3]+r[7] for r in stats)/30:.2f} s are at full page and {sum(sum(r[4:7]) for r in stats)/30:.2f} s are closer. {sum(r[5]==0 for r in stats)} views stay wide throughout. Cards and illustrations are listed separately in the shot list.\n')
    (work/'framing.tsv').write_text('shot\tin\tout\tfull_start\tpush\tsteady\tpull\tfull_end\tfactor\n'+''.join('\t'.join(map(str,r))+'\n' for r in stats))
    for name,r in [('FRAMING',frames),('shotlist2',shots),('script2',out)]:Path(name+'.md').write_text('\n'.join(r)+'\n')
    html=Path('player.template').read_text()
    for k,v in [('First cut','Second cut'),('first_cut','second_cut'),('script.md','script2.md'),('shotlist.md','shotlist2.md'),('REVIEW_FRAMES/','REVIEW_FRAMES2/'),('<a href="narration.json">','<a href="FRAMING.md">Framing</a><a href="narration.json">'),('___LENGTH___',str(at/30)),('___TIMELINE___',json.dumps(rows,ensure_ascii=False).replace('</','<\\/'))]:html=html.replace(k,v)
    Path('review2.html').write_text(html)
def verify():
    probe('out/second_cut.mp4',at)
    for i,name in enumerate(['assay2','statistics2'],1):
        probe('out/'+name+'.mp4',sum(t.n for t in tasks if t.chapter==titles[i]))
    assert 480<=at/30<=570
    assert hashlib.sha256(Path('out/first_cut.mp4').read_bytes()).hexdigest()=='926dce4a4856a7607e64052fa0368a205de0d3a9f19e35276c42e78fdb20971f'
    msgs=json.loads(Path('narration.json').read_text())
    assert msgs==narration() and len(msgs)==67
    glyphs=set(TTFont('work/plex500.ttf').getBestCmap())
    for msg in msgs:
        x=msg['display']
        assert not re.search(r'eff test|bee four|ay three|eff seven|gee four|bee ten|dee two',x,re.I)
        assert not re.search(r'[0-9]',msg['spoken'])
        assert not set(map(ord,x))-glyphs,(x,set(map(ord,x))-glyphs)
    num=0;dimensions={}
    for t in tasks:
        assert dest(t).is_file()
        if t.kind!='screen':continue
        num+=1
        for i in [0,t.n-1]:
            assert not motion(t,i)
            assert sample(t,i)[0].exists()
        keys=set(map(ord,t.label+t.mode+t.chapter))
        assert not keys-glyphs,(t.src,keys-glyphs)
        assert sum(t.move)==t.n and t.move[0]>0
        j,ts=metadata(t.file('.time.json'))
        assert all(a<b for a,b in zip(ts,ts[1:])) and len(ts)>1
        assert j['duration']>=t.offset+t.n/30
        if j['events']:
            assert j['events'][1][0]<t.dur
            assert len(set(k[1] for k in j['frames']))>1
        for _,name in j['frames']:assert (t.folder/'live'/name).is_file()
        window=Image.open(sample(t,0)[0]).size
        dimensions[window]=dimensions.get(window,0)+1
        assert Image.open(t.file('.png')).size==(3840,2160)
        body=json.loads(t.file('.json').read_text())['text']
        assert not re.search(r'/home/|/mnt/|/Users/|[A-Z]:\\|localhost|127\.0\.0\.1|This model has not been checked yet',body,re.I),t.src
        # Exported report includes a long, offscreen Methods section. Check
        # the two actual viewports, including a margin below each screen.
        if t.src in ('report','reportdecisions'):
            body=body[body.index('Decision log\nWhen'):] if t.src=='reportdecisions' else body
            body=body[:3200]
        assert 'GLM-5.3-Flash' not in body,t.src
        if t.src=='convertQ':assert j['typed']=='Top standard 10 ng/mL; use pg/mL'
        if t.src=='layoutQ':assert j['typed'].startswith('IL-6 is on bead B4.')
        if t.src in ('split','g4pic','g4response','pairedQ','paired','numbers'):
            assert 'A4 IL-2 in G4' in ' '.join(body.split()),t.src
        if t.src in ('gatefacts','numbers'):assert ('F7' if t.src=='gatefacts' else 'G4')+'.A4.analyte' in body
    print('Verified',len(msgs),'pairs of captions and spoken lines,',num,'full-window takes',dimensions,'and original movie checksum.')
def extract():
    root.mkdir(exist_ok=True)
    tmp=work/'extract';tmp.mkdir(exist_ok=True)
    sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-y','-threads','7','-i','out/second_cut.mp4','-filter_threads','4','-vf',r'select=not(mod(n\,60)),scale=1280:720:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt601,format=yuvj444p','-fps_mode','passthrough','-start_number','0','-q:v','2','-threads','3',str(tmp/'%04d.jpg')],check=True)
    index=[];names=[];scores=[]
    for i,f in enumerate(range(0,at,60)):
        s=2*i
        name=root/f'{s//60:02d}m{s%60:02d}s.jpg'
        (tmp/f'{i:04d}.jpg').replace(name)
        names.append(name)
        c=next(x for x in cues if x['f']<=f<x['stop'])
        t=next(x for x in tasks if x.f<=f<x.stop)
        index.append([name.name,f,c['id'],t.src,hashlib.sha256(name.read_bytes()).hexdigest()])
        with Image.open(name) as im:
            assert im.size==(1280,720)
            if not c['text']:continue
            actual=im.crop((0,634,1280,718)).convert('L')
        expected=subtitle(c['text']).crop((0,9,1920,135)).resize((1280,84),Image.Resampling.LANCZOS).convert('L')
        score=np.corrcoef(np.asarray(expected).ravel(),np.asarray(actual).ravel())[0,1]
        assert score>.98,(name,c['id'],score)
        scores.append(score)
    assert len(names)==284 and set(names)==set(root.glob('*.jpg'))
    (work/'frame_index.tsv').write_text('file\tframe\tcue\tsource\tsha256\n'+''.join('\t'.join(map(str,r))+'\n' for r in index))
    print('Verified',len(names),'720p stills,',len(scores),'captions and',len(names)-len(scores),'title frames. Minimum caption pixel correlation',min(scores))
    grid(names,416,4,4,'v2/page')
if __name__=='__main__':
    notes()
    if '--notes' not in sys.argv:
        if '--extract' not in sys.argv:verify()
        if '--verify' not in sys.argv:extract()
