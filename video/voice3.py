"""Voice handoff, archived sample tests and mix. All source times use decoded samples."""
from pathlib import Path
import json, math, re, subprocess as sp, sys, wave, io, hashlib
import numpy as np

VOICE=Path('voice')
ROOT=Path('work/v3')
IDS=('open','assay','statistics','opening','plate','gates','signals','curves','results','closing')
PAUSE=' [pause] '
RATE=48000
FRAME=RATE//30
CARD=57
def write_json(path,obj):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
def chapters(rows):
    out=[]
    titles=list(dict.fromkeys(r['chapter'] for r in rows))
    assert len(titles)==len(IDS)
    for i,(key,title) in enumerate(zip(IDS,titles)):
        subset=[r for r in rows if r['chapter']==title]
        for r in subset:
            s=r['spoken']
            if not s or s.strip()!=s or not re.fullmatch(r"[a-zA-Z ,.'’?!]+",s):
                raise ValueError(f"Unpronounceable characters or empty line in {r['id']}: {s!r}")
        text=PAUSE.join(r['spoken'] for r in subset)
        out.append(dict(id=key,title='Cold open' if not i else title,file=key+'.mp3',
                        segment_ids=[r['id'] for r in subset],text=text,characters=len(text)))
    assert [x for ch in out for x in ch['segment_ids']]==[r['id'] for r in rows]
    return out
def read():
    actual=json.loads((VOICE/'chapters.json').read_text())
    rows=json.loads(Path('narration.json').read_text())
    if chapters(rows)!=actual:raise ValueError('Voice handoff differs from narration.json. Check IDs, chapter order, pause tokens and character counts.')
    return actual
def ff(args,data=None,log='error'):
    p=sp.run(['ffmpeg','-nostdin','-hide_banner','-nostats','-loglevel',log,'-y','-filter_threads','2',*map(str,args)],
          input=data,stdout=sp.PIPE,stderr=sp.PIPE)
    if p.returncode:raise RuntimeError(p.stderr.decode(errors='replace')[-1800:])
    return p.stdout if log=='error' else p.stderr.decode(errors='replace')
def raw(path='pipe:0'):
    return ['-f','f32le','-ar',RATE,'-ac',1,'-i',path]
def decode(path):
    return np.frombuffer(ff(['-xerror','-i',path,'-map','0:a:0','-ar',RATE,'-ac',1,'-f','f32le','pipe:1']),'<f4')
def measure(src,data=None):
    log=ff([*src,'-vn','-af','ebur128=peak=true:framelog=verbose','-f','null','-'],data,'info').split('Summary:')[-1]
    def get(k):return float(re.search(k+r':\s+(-?[0-9.]+|-inf)\s',log).group(1))
    return get('I'),get('Peak')
def spans(a,name,expected):
    """Measure 5 ms peaks. Reject extra long internal gaps instead of choosing the N best ones."""
    unit=RATE//200
    if len(a)<RATE//2 or not np.isfinite(a).all():raise ValueError(f'{name}: unusable audio')
    env=np.max(np.abs(np.pad(a,(0,(-len(a))%unit))).reshape(-1,unit),axis=1)
    if env.max()<1e-4:raise ValueError(f'{name}: no speech detected')
    threshold=np.quantile(env,.995)*10**(-46/20)
    def intervals(active):
        return np.flatnonzero(np.diff(np.r_[False,active,False])).reshape(-1,2)
    active=env>threshold
    # Remove isolated codec ticks of up to 10 ms, never select by the expected count.
    for s,e in intervals(active):
        if e-s<=2:active[s:e]=False
    nz=np.flatnonzero(active)
    if not nz.size:raise ValueError(f'{name}: empty chapter')
    start=int(nz[0]*unit);end=min(int((nz[-1]+1)*unit),len(a))
    quiet=[(int(s*unit),int(e*unit)) for s,e in intervals(~active) if s>0 and e<len(env) and e-s>=13]
    gaps=[(s,e) for s,e in quiet if e-s>=round(.54*RATE)]
    positions=', '.join(f'{s/RATE:.3f}–{e/RATE:.3f} ({(e-s)/RATE:.3f}s)' for s,e in gaps) or 'none'
    if len(gaps)!=expected:
        raise ValueError(f'{name}: expected {expected} internal pauses, found {len(gaps)} at {positions}. Check the [pause]s and audio. No edit made.')
    if any(e-s>1.27*RATE for s,e in gaps):
        raise ValueError(f'{name}: ambiguous long pause, possible doubled separator at {positions}. No edit made.')
    print(f'{name}: {expected} separators verified at {positions}',flush=True)
    regions=list(zip([start]+[e for s,e in gaps],[s for s,e in gaps]+[end]))
    for s,e in regions:
        if e-s<.65*RATE:raise ValueError(f'{name}: speech interval under 650 ms near {s/RATE:.3f} s')
    return regions,gaps,quiet
def test():
    p=VOICE/'test_open.mp3'
    a=decode(p)
    regions,gaps,quiet=spans(a,p.name,1)
    s,e=gaps[0]
    assert abs((e-s)/RATE-.70)<.07 and 3.1<s/RATE<3.4
    records={'sample':p.name,'duration':len(a)/RATE,'start':s/RATE,'end':e/RATE,'pause':(e-s)/RATE}
    for k,b in [('missing',np.r_[a[:s],a[e:]]),('extra',np.r_[a[:e],a])]:
        try:spans(b,k,1)
        except ValueError as err:
            if 'expected 1 internal pauses' not in str(err):raise
            print('Correctly rejected',err);records[k]=str(err)
        else:raise AssertionError('Invalid pause count passed')
    write_json(ROOT/'test_open.json',records)
def prepare(work):
    # Only the archived synthetic sample test uses the original pause detector.
    import voice4
    return voice4.prepare(work)
def mix(work):
    """Over-sampled peak control, measured again through the actual AAC codec."""
    shift=0.;ceiling=-2.65
    path=work/'narration.m4a'
    for attempt in range(4):
        limit=10**(ceiling/20)
        chain=(f'volume={shift}dB,aresample=192000,alimiter=level=false:limit={limit}:attack=5:release=80:latency=1,'
               'aresample=48000,pan=stereo|c0=c0|c1=c0')
        ff([*raw(work/'speech.f32'),'-af',chain,'-ar',RATE,'-ac',2,'-c:a','aac','-b:a','224k',path])
        lufs,peak=measure(['-i',path])
        print('Encoded voice',lufs,'LUFS,',peak,'dBTP',flush=True)
        if abs(lufs+16)<=.35 and peak<=-1.7:return path
        shift+=-16-lufs
        if peak>-1.7:ceiling-=peak+2.05
    raise RuntimeError('Encoded voice failed loudness or true peak check')
def placeholders(stage=True):
    """Exercise the real MP3 input path without requesting a voice service or overwriting a take."""
    test()
    chs=read()
    if any((VOICE/c['file']).exists() for c in chs):
        raise FileExistsError('Refusing to replace existing voice inputs with test speech')
    src=ROOT/'synthesis';src.mkdir(exist_ok=True)
    log={}
    for k,c in enumerate(chs):
        bits=[]
        for j,s in enumerate(c['text'].split(PAUSE)):
            speed=158+((j*7+k*3)%17)-8
            b=sp.check_output(['espeak-ng','-v','en-us+f3','-s',str(speed),'--stdout',s])
            with wave.open(io.BytesIO(b)) as w:
                assert w.getframerate()==22050 and w.getnchannels()==1
                a=np.frombuffer(w.readframes(w.getnframes()),'<i2')
            act=np.flatnonzero(np.abs(a.astype('f'))>75)
            a=a[act[0]:act[-1]+1]
            if j:bits.append(bytes(15435*2))
            bits.append(a.tobytes())
        path=src/c['file']
        ff(['-f','s16le','-ar','22050','-ac','1','-i','pipe:0','-ar','44100','-c:a','libmp3lame','-b:a','128k',path],b''.join(bits))
        spans(decode(path),path.name,len(c['segment_ids'])-1)
        log[c['file']]=hashlib.sha256(path.read_bytes()).hexdigest()
    write_json(src/'input_hashes.json',log)
    if not stage:return
    for nm in log:
        with (VOICE/nm).open('xb') as f:f.write((src/nm).read_bytes())
if __name__=='__main__':
    if sys.argv[1:] == ['test']:test()
    elif sys.argv[1:] == ['synthesize']:placeholders()
    elif sys.argv[1:] == ['check']:prepare(ROOT/'check')
    else:raise SystemExit('Use test, synthesize or check')
