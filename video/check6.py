"""Check the actual release files against their respective v5 counterparts."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import csv
import hashlib
import json
import re
import subprocess as sp
import sys
import numpy as np
from build6 import (N, OLD_N, TITLE, LEAD, OLD_CUT, CUT, DELTA, FILES, STEM,
                    OUT, OLD, WORK, SR, FPS, probe)

LOG = WORK/'logs'
TAGS = dict(zip(FILES,['master','720p','small']))
def save(path,data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')

def clock(frame):
    m,ms = divmod(round(frame/30*1000),60000)
    return f'{m:02d}:{ms/1000:06.3f}'

def table(path,rows):
    with path.open('w') as f:
        w = csv.DictWriter(f,rows[0].keys(),delimiter='\t',lineterminator='\n')
        w.writeheader()
        w.writerows(rows)

def captions(base):
    def times(t):
        h,m,s,ms=map(int,re.split('[:.,]',t))
        return ((h*60+m)*60+s)*1000+ms
    def parse(path):
        items=[]
        for block in path.read_text().strip().split('\n\n'):
            if block=='WEBVTT': continue
            lines=block.splitlines()
            if path.suffix=='.srt': assert int(lines.pop(0))==len(items)+1
            a,b=map(times,lines.pop(0).split(' --> '))
            assert 0<=a<b and (not items or a>=items[-1][1])
            assert 1<=len(lines)<=2 and max(map(len,lines))<=42
            items.append((a,b,'\n'.join(lines)))
        return items
    cues=parse(base/(STEM+'.srt'))
    assert len(cues)==144 and cues==parse(base/(STEM+'.vtt'))
    return cues

def active(cues,f):
    return next((i for i,(a,b,_) in enumerate(cues,1) if a*30<=f*1000<b*30),0)

def compare_video(name):
    """MSE=0 on all three native 8-bit planes proves pixel identity.
    Compare all decoded pairs, including successive frames between 2 s samples.
    """
    tag=TAGS[name]
    path=LOG/(tag+'.psnr')
    graph=(f'[0:v:0]trim=start_frame={OLD_CUT},setpts=PTS-STARTPTS[a];'
           f'[1:v:0]trim=start_frame={CUT},setpts=PTS-STARTPTS[b];'
           f'[a][b]psnr=stats_file={path}:stats_version=2:shortest=1[out]')
    args=['ffmpeg','-nostdin','-loglevel','info','-nostats','-xerror','-filter_complex_threads','3',
          '-threads','3','-i',OLD/name,'-threads','3','-i',OUT/name,
          '-filter_complex',graph,'-map','[out]','-an','-f','null','-']
    with (LOG/(tag+'.decode.log')).open('w') as log:
        sp.run(args,check=True,stderr=log)
    stats=path.read_text().splitlines()[1:]
    assert len(stats)==N-CUT==OLD_N-OLD_CUT
    old_captions,new_captions=captions(OLD),captions(OUT)
    rows=[]
    for i,s in enumerate(stats):
        a=OLD_CUT+i
        b=CUT+i
        # PSNR is infinite only for an exact match. A rounded MSE alone
        # would miss a single changed pixel.
        assert s.startswith('n:'+str(i+1)+' ') and s.count(':inf')==4,(tag,a,b,s)
        if i%60==0 or b==N-1:
            p,q=active(old_captions,a),active(new_captions,b)
            assert p==q
            rows.append(dict(old_frame=a,new_frame=b,old_time=clock(a),new_time=clock(b),
                           caption=p or 'off',identical_Y_U_V=True))
    table(WORK/(tag+'_2s.tsv'),rows)
    print(tag,'all',len(stats),'frames equal.',len(rows),'listed pairs',flush=True)

def pictures():
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(compare_video, FILES))

def card_list():
    rows=[]
    with Path('work/v5/card_checks.tsv').open() as source:
        for r in csv.DictReader(source, delimiter='\t'):
            name=r['card']
            a,b=int(r['first_frame']),int(r['stop_frame'])
            assert b-a>=150
            if name=='title':
                a,b,c,d=0,TITLE,210,TITLE
            else:
                a+=DELTA
                b+=DELTA
                c=a+(15 if name.startswith('card') else 23)
                d=c+int(r['settled_frames'])
                assert b-d==(12 if name.startswith('card') else 0)
            assert d-c>=90 and (name=='title' or d-c>=150)
            rows.append(dict(card=name,first_frame=a,stop_frame=b,first=clock(a),out=clock(b),
                         duration_s=(b-a)/FPS,read_start=clock(c),read_end=clock(d),
                         read_frames=d-c,settled_s=round((d-c)/FPS,3)))
    assert rows[-1]['stop_frame']==N and rows[1]['first_frame']==CUT
    return rows

def sidecars():
    old=captions(OLD)
    new=captions(OUT)
    rows=[]
    cards=card_list()
    for i,((a,b,text),(c,d,line)) in enumerate(zip(old,new),1):
        shift=LEAD if i<=3 else DELTA
        assert text==line and d*FPS<=N*1000
        for before,after in [(a,c),(b,d)]:
            assert abs((after-before)*FPS-shift*1000)<FPS
            assert (after*FPS+999)//1000 == (before*FPS+999)//1000+shift
        for card in cards[:-1]:
            assert c*FPS>=card['stop_frame']*1000 or d*FPS<=card['first_frame']*1000
        rows.append(dict(cue=i,old_in_ms=a,old_out_ms=b,new_in_ms=c,new_out_ms=d,
                         in_shift_ms=c-a,out_shift_ms=d-b,caption=' '.join(text.split())))
    assert ' '.join(x['caption'] for x in rows)==' '.join(
        t['display'] for t in json.loads(Path('narration.json').read_text()))
    for f in range(OLD_N):
        assert active(old,f)==active(new,f+(LEAD if f<OLD_CUT else DELTA))
    print('All 144 cue texts and all frame-level caption states match.',flush=True)
    table(WORK/'captions.tsv',rows)
    table(WORK/'cards.tsv',cards)

def decode_audio(path):
    data=sp.check_output(['ffmpeg','-nostdin','-v','error','-xerror','-i',path,
                         '-map','0:a:0','-c:a','pcm_f32le','-f','f32le','-'])
    return np.frombuffer(data,dtype='<f4').reshape(-1,2)

def sound_check(name):
    tag=TAGS[name]
    path=OUT/name
    loud=sp.run(['ffmpeg','-hide_banner','-nostats','-nostdin','-loglevel','info','-xerror',
                 '-i',path,'-vn','-af','ebur128=peak=true:framelog=verbose',
                 '-f','null','-'],stderr=sp.PIPE,check=True,text=True).stderr
    (LOG/(tag+'.loudness.log')).write_text(loud)
    summary=loud.split('Summary:')[-1]
    lufs,peak=[float(re.search(k+r':\s*(-?[0-9.]+)',summary)[1]) for k in ('I','Peak')]
    assert -16.5<lufs<-15.5 and peak<-1.5
    print(tag,lufs,'LUFS',peak,'dBTP',flush=True)
    old=decode_audio(OLD/name)
    new=decode_audio(path)
    assert (len(old),len(new))==(OLD_N*1600,N*1600)
    # All decoded samples must match on both channels, including the two
    # spoken opening lines. Insertion points account for one AAC priming unit.
    a=100*1024
    b=750*1024
    x=LEAD*1600
    y=DELTA*1600
    assert np.array_equal(old[:a],new[:a])
    assert np.array_equal(old[a:b],new[a+x:b+x])
    assert np.array_equal(old[b:],new[b+y:])
    assert np.count_nonzero(new[a:a+x])==np.count_nonzero(new[b+x:b+y])==0
    assert np.array_equal(old[OLD_CUT*1600:],new[CUT*1600:])
    for r in card_list()[:-1]:
        assert not np.any(new[r['first_frame']*1600:r['stop_frame']*1600])
    opening=new[:CUT*1600].reshape(-1,2)
    z=opening[:len(opening)//240*240].reshape(-1,240,2)
    voiced=np.flatnonzero((z**2).mean(axis=(1,2))>10**(-55/10))
    onset=voiced[0]*.005
    assert 1 < onset-TITLE/FPS < 2
    print(tag,'verified identical stereo PCM throughout. First 5 ms speech window at',onset,flush=True)
    ret=dict(lufs=lufs,true_peak_dbtp=peak,first_speech_s=round(float(onset),3),
             silent_title_and_chapter_cards=True,match_all_original_pcm_samples=True,
             inserted_silent_sample_pairs=[x,y-x],sample_pairs_after_join=len(old)-OLD_CUT*1600,
             pcm_sha256_after_join=hashlib.sha256(new[CUT*1600:]).hexdigest())
    save(LOG/(tag+'.sound.json'),ret)
    return ret

def sounds():
    sidecars()
    with ThreadPoolExecutor(3) as pool:
        results=list(pool.map(sound_check,FILES))
    assert results[0]==results[1]
def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def packets(path,n):
    """Inspect each sample in decode order, including the original AAC priming packet."""
    import mmap
    lines=sp.check_output(['ffprobe','-v','error','-show_entries',
        'packet=stream_index,pts,dts,duration,size,pos,flags','-of','csv=p=0',path],text=True)
    v,a=[],[]
    with path.open('rb') as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as m:
        for line in lines.splitlines():
            if not line: continue
            vals=line.split(',')
            kind,pts,dts,dur,size,pos=map(int,vals[:6])
            h=hashlib.sha256(m[pos:pos+size]).digest()
            if kind==0:
                assert pts%512==0 and dur==512 and dts==(len(v)-2)*512
                v.append((pts//512-len(v),vals[6],h))
            else:
                assert kind==1 and pts==dts==(len(a)-1)*1024 and dur==1024
                a.append(h)
    assert len(v)==n and len(a)==1+n*1600//1024
    assert sorted(i+item[0] for i,item in enumerate(v))==list(range(n))
    return v,a

def inspect(name):
    path=OUT/name
    tag=TAGS[name]
    v,a=probe(path)
    atoms=[]
    size=path.stat().st_size
    with path.open('rb') as f:
        while f.tell()<size:
            length=int.from_bytes(f.read(4),'big')
            atoms.append(f.read(4).decode())
            assert length>=8
            f.seek(length-8,1)
        assert f.tell()==size
    assert atoms.index('moov')<atoms.index('mdat')
    assert (v['width'],v['height'])==((1920,1080) if tag=='master' else (1280,720))
    assert v['start_pts']==a['start_pts']==0
    assert v['avg_frame_rate']==v['r_frame_rate']=='30/1'
    assert v['codec_name']=='h264' and v['pix_fmt']=='yuv420p' and v['color_space']=='bt709'
    assert v['time_base']=='1/15360' and v['duration_ts']==N*512 and int(v['nb_frames'])==N
    assert a['codec_name']=='aac' and a['sample_rate']=='48000' and a['channels']==2
    assert a['time_base']=='1/48000' and a['duration_ts']==N*1600
    assert tag!='small' or size<28_000_000
    v0,a0=packets(OLD/name,OLD_N)
    v1,a1=packets(path,N)
    assert v0[OLD_CUT][1].startswith('K') and v0[OLD_CUT:]==v1[CUT:]
    assert a1==a0[:101]+[a0[101]]*275+a0[101:751]+[a0[751]]*125+a0[751:]
    print(name,'OK, identical H.264 packets from chapter 01 and all original AAC packets',flush=True)
    return dict(filename=name,sha256=sha(path),size=size,width=v['width'],height=v['height'],
        frames=N,duration=v['duration'],atoms=atoms,video_packets_after_join=N-CUT,
        identical_video_packets_after_join=True,all_original_aac_packets_preserved=True,
        aac_packets=len(a1),**json.loads((LOG/(tag+'.sound.json')).read_text()))

def media():
    with ThreadPoolExecutor(3) as pool:
        results=list(pool.map(inspect,FILES))
    save(WORK/'delivery.json',results)
    (WORK/'delivery.sha256').write_text(''.join(f'{sha(OUT/f)}  out/{f}\n'
        for f in [*FILES, STEM+'.srt',STEM+'.vtt']))

if __name__=='__main__':
    if 'pictures' in sys.argv: pictures()
    if 'sounds' in sys.argv: sounds()
    if 'captions' in sys.argv: sidecars()
    if 'media' in sys.argv: media()
    if len(sys.argv)==1:
        from review6 import review
        pictures()
        sounds()
        media()
        review()
