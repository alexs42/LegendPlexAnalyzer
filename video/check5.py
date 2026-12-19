"""Offline final QC. Compare decoded AAC with both ends of each original passage."""
from pathlib import Path
import csv, math, re, json, sys, subprocess as sp, hashlib
import numpy as np
import voice3 as v
import voice4
from voice3 import RATE,FRAME,write_json
from share5 import work,master,output,small

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def table(filename,rows):
    with (work/filename).open('w',newline='') as f:
        out=csv.DictWriter(f,fieldnames=rows[0].keys(),delimiter='\t',lineterminator='\n')
        out.writeheader()
        out.writerows(rows)

def timestamp(x):
    m,s=divmod(x,60)
    return f'{int(m):02d}:{s:06.3f}'

def subs(path):
    def secs(d):
        h,m,s=d.replace(',','.').split(':')
        return round(3600*int(h)+60*int(m)+float(s),3)
    def parse(ext):
        cues=[]
        for line in path.with_suffix('.'+ext).read_text().strip().split('\n\n'):
            if line=='WEBVTT':continue
            rows=line.splitlines()
            if ext=='srt':assert int(rows.pop(0))==len(cues)+1
            start,stop=map(secs,rows.pop(0).split(' --> '))
            assert 1<=len(rows)<=2 and max(map(len,rows))<=42
            assert start<stop and (not cues or cues[-1][1]<=start)
            cues.append((start,stop,' '.join(rows)))
        return cues
    a,b=parse('srt'),parse('vtt')
    assert a==b
    script=json.loads(Path('narration.json').read_text())
    assert ' '.join(t for _,_,t in a)==' '.join(r['display'] for r in script)
    return a

def edge_similarity(x,y):
    # Compare the same decoded samples, not RMS alone. Normalisation removes level changes.
    x=x.astype('d');y=y.astype('d')
    return float((x@y)/(np.linalg.norm(x)*np.linalg.norm(y)))

def maxdn(y):
    return round(20*math.log10(max(1e-10,float(np.max(np.abs(y))))),2)

def sound(path=master):
    compact=path in (small,work/'compact.m4a')
    envelopes=[]
    def edge(a,b):
        # Also check the 5ms RMS envelope. Some quiet consonants lose
        # phase coherence at the compact copy's much lower AAC bitrate.
        u,v=[np.sqrt(np.mean(x.reshape(-1,240)**2,axis=1)) for x in (a,b)]
        envelopes.append(edge_similarity(u,v))
        return edge_similarity(a,b)
    t=json.loads((work/'voice_timeline.json').read_text())
    cues=subs(master if path in (master,small,output) else work/master.name)
    samples=v.decode(path)
    assert abs(len(samples)-t['frames']*FRAME)<1024
    segments=t['segments']
    timing=json.loads((work/'timing.json').read_text())
    assert len(segments)==len(timing['cues'])==67
    fade=t['fade_samples']
    previous=0; result=[]; last_off=-1; cardgaps=[]; cards=[]; joins=[]
    script={r['id']:r['display'] for r in timing['cues']}
    for item in t['chapters']:
        src=v.VOICE/item['file']
        assert digest(src)==item['sha256']
        audio=v.decode(src)
        assert len(audio)==item['samples']
        last_b=0
        if item['content_frame']!=item['start_frame']:
            ca=item['start_frame']*FRAME; cb=item['content_frame']*FRAME
            cards.append(maxdn(samples[ca:cb]))
        for k,key in enumerate(item['segment_ids']):
            row=segments[key]
            a,b=row['source_in_sample'],row['source_out_sample']
            ma,mb=row['audio_in_sample'],row['audio_out_sample']
            p,q=row['f']*FRAME,row['stop']*FRAME
            shots=[s for s in timing['cuts'] if s['cue']==key]
            assert shots[0]['f']*FRAME==p and shots[-1]['stop']*FRAME==q
            hold=row.get('hold',{}); extra=hold.get('samples',0)
            assert p<=ma<mb<=q and a==last_b and b-a+extra==mb-ma
            last_b=b
            words=row['words']
            assert words[0]['start']==row['source_start'] and words[-1]['end']==row['source_end']
            left=min(words[0]['ctc_start'],row['source_start'])
            right=max(words[-1]['ctc_end'],row['source_end'])
            assert a+fade<round(left*RATE)<round(right*RATE)<b-fade,key
            assert abs(ma-a+round(row['source_start']*RATE)-row['on']*RATE)<1
            assert abs(ma-a+extra+round(row['source_end']*RATE)-row['off']*RATE)<1
            assert row['on']-last_off>=.35
            last_off=row['off']
            start=round(row['audible_on']*RATE)
            end=round(row['audible_off']*RATE)
            assert ma+fade<start<end<mb-fade
            source_start=start-ma+a
            source_stop=end-ma+a-extra
            # Include the leading and trailing consonants even for short words.
            window=round(.35*RATE)
            head=edge(audio[source_start:source_start+window],samples[start:start+window])
            tail=edge(audio[source_stop-window:source_stop],samples[end-window:end])
            chunk=samples[ma:mb]
            if extra:
                pos=hold['begin']
                assert hold['source_sample']==a+pos-ma
                assert maxdn(samples[pos+1024:pos+extra-1024])<-70
                chunk=np.concatenate((samples[ma:pos],samples[pos+extra:mb]))
                joins.extend(maxdn(samples[x-144:x+144]) for x in (pos,pos+extra))
            whole=edge_similarity(audio[a:b],chunk)
            for word in words:
                for left,right in [('start','end'),('ctc_start','ctc_end')]:
                    lo,hi=round(word[left]*RATE),round(word[right]*RATE)
                    assert a+fade<=lo<=hi<=b-fade,(key,word)
                    if extra:assert not lo<hold['source_sample']<hi
                    delay=extra if extra and lo>=hold['source_sample'] else 0
                    assert p<ma+lo-a+delay<=ma+hi-a+delay<q,(key,word)
            if whole<.985 or min(head,tail)<(.90 if compact else .96) or min(envelopes)<.965:
                raise ValueError(f'{key} audio mismatch: {head}, {tail}, {whole}, envelope {min(envelopes)}')
            # Independent measurement of decoded quiet, 5 ms RMS above -55 dBFS.
            part=samples[p:q]
            rms=np.mean(part[:len(part)//240*240].reshape(-1,240)**2,1)
            nz=np.flatnonzero(rms>10**(-55/10))
            first=p+int(nz[0])*240; last=p+(int(nz[-1])+1)*240
            assert first>p and last<q
            gap=(first-previous)/RATE if previous else None
            if gap is not None:
                assert gap>=.35,(key,gap)
                if k==0 and item['content_frame']!=item['start_frame']:cardgaps.append(gap)
            previous=last
            joins.extend(maxdn(samples[max(i-144,0):i+144]) for i in (ma,mb))
            captions=[(x,y,s) for x,y,s in cues if p/RATE<=x<q/RATE]
            assert ' '.join(s for x,y,s in captions)==script[key],key
            assert abs(captions[0][0]-row['audible_on'])<=.00051
            assert abs(captions[-1][1]-row['audible_off'])<=.00051
            assert all(any(abs(cut-x)<.00051 for cut in row['display_cuts']) for x,_,_ in captions[1:])
            result.append(dict(id=key,file=src.name,src_in=round(a/RATE,5),first_word=row['source_start'],
                 last_word=row['source_end'],src_out=round(b/RATE,5),picture_in=round(p/RATE,5),
                 aligned_in=row['on'],aligned_out=row['off'],picture_out=round(q/RATE,5),
                 audio_in=round(ma/RATE,5),audio_out=round(mb/RATE,5),
                 measured_first=round(first/RATE,5),measured_last=round(last/RATE,5),
                 gap_before=round(gap,4) if gap else None,
                 first_350ms_r=round(head,6),last_350ms_r=round(tail,6),full_r=round(whole,6),
                 lead_ms=round((start-p)/48,2),tail_ms=round((q-end)/48,2),
                 words=len(words),caption_count=len(captions)))
        assert last_b==len(audio)
    assert len(cards)==9 and len(cardgaps)==8 and max(cards)<-65
    assert max(joins)<-60, max(joins)
    summary=dict(rows=len(result),words=sum(s['words'] for s in result),envelope_min=round(min(envelopes),6),
         edges_min=min(min(s['first_350ms_r'],s['last_350ms_r']) for s in result),
         whole_min=min(s['full_r'] for s in result),min_gap=min(s['gap_before'] for s in result[1:]),
         min_lead_ms=min(s['lead_ms'] for s in result),min_tail_ms=min(s['tail_ms'] for s in result),
         card_gaps=[round(x,4) for x in cardgaps],peak_card_dBFS=max(cards),peak_join_dBFS=max(joins),
         captions=len(cues),max_reference_error=max(r['error'] for r in t['references']))
    print(summary,flush=True)
    if path in (master,small):
        tag='small_' if path==small else ''
        table(tag+'segment_checks.tsv',result)
        write_json(work/(tag+'audio_checks.json'),summary)
    return summary

def media():
    results=[]
    for path,dimensions in [(master,(1920,1080)),(output,(1280,720)),(small,(1280,720))]:
        data=json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',path]))
        video,audio=data['streams']
        assert (video['width'],video['height'])==dimensions
        assert video['codec_name']=='h264' and video['pix_fmt']=='yuv420p'
        assert video['r_frame_rate']==video['avg_frame_rate']=='30/1'
        assert audio['codec_name']=='aac' and audio['channels']==2 and audio['sample_rate']=='48000'
        assert float(video['start_time'])==float(audio['start_time'])==0.
        assert abs(float(video['duration'])-float(audio['duration']))<.024
        with path.open('rb') as f:
            atoms=[]
            while f.tell()<path.stat().st_size:
                start=f.tell()
                size=int.from_bytes(f.read(4),'big')
                name=f.read(4).decode('ascii')
                if size==1:size=int.from_bytes(f.read(8),'big')
                assert size>=8
                atoms.append(name)
                f.seek(start+size)
        assert atoms.index('moov')<atoms.index('mdat')
        lu,tp=v.measure(['-i',path])
        assert abs(lu+16)<.5 and tp<-1.5
        asum=sp.check_output(['ffmpeg','-nostdin','-v','error','-i',path,'-map','0:a','-c:a','copy','-f','hash','-hash','sha256','-']).decode().strip()
        results.append(dict(filename=path.name,size=path.stat().st_size,sha256=digest(path),frames=int(video['nb_frames']),
            seconds=float(video['duration']),atoms=atoms,lufs=lu,true_peak_dbtp=tp,aac_hash=asum))
        print(results[-1],flush=True)
    assert results[2]['size']<28_000_000
    assert results[0]['aac_hash']==results[1]['aac_hash']
    assert results[0]['frames']==results[1]['frames']==results[2]['frames']
    for row in results:
        assert row['frames']==json.loads((work/'voice_timeline.json').read_text())['frames']
    write_json(work/'delivery.json',results)
    for rec in (work/'originals.sha256').read_text().splitlines():
        hashval,name=rec.split('  ',1)
        if name.startswith('out/LegendPlex-Analyzer-explainer'):name=name.replace('out/','out/previous/')
        assert digest(Path(name))==hashval,name
    sp.run(['sha256sum','--quiet','-c',work/'snap23.sha256'],check=True)
    with (work/'decode.log').open('w') as sink:
        for path in (master,output,small):
            print(path.name,file=sink,flush=True)
            sp.run(['ffmpeg','-nostdin','-xerror','-v','error','-threads','7','-i',path,'-progress','pipe:1','-f','null','-'],stdout=sink,stderr=sink,check=True)
            for stream,step in [('v',1/30),('a',1024/48000)]:
                pts=np.array(sp.check_output(['ffprobe','-v','error','-select_streams',stream,'-show_entries','packet=pts_time','-of','csv=p=0',path]).decode().replace(',','').split(),dtype='d')
                pts.sort()
                assert np.max(np.abs(np.diff(pts)-step))<.00001
                print(stream, len(pts), 'continuous packets',file=sink,flush=True)

if __name__=='__main__':
    if sys.argv[1]=='sound':sound()
    elif sys.argv[1]=='test':sound(work/'narration.m4a')
    elif sys.argv[1]=='media':media()
