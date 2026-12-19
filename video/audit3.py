"""Independent checks on encoded timestamps, subtitle text and the decoded voice mix."""
import json, subprocess, sys, re
from pathlib import Path
import numpy as np
from voice3 import decode, RATE, FRAME, write_json

def probe(movie, data):
    silent=data.name=='silent'
    timeline=json.loads((data/'timing.json').read_text())
    rows=timeline['cues']
    frames=rows[-1]['stop']
    # DTS and PTS are read from the muxed MP4, including every transition between reels.
    get=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
        'packet=pts_time,dts_time','-of','csv=p=0',movie],text=True)
    packets=np.fromstring(get.replace('\n',',' ).strip(','),sep=',').reshape(-1,2)
    assert len(packets)==frames
    assert np.min(np.diff(packets[:,1]))>.03332
    delta=max(abs(np.sort(packets[:,0])-np.arange(frames)/30))
    assert delta<.00001,delta
    def read_cues(ext):
        values=[]
        def seconds(s):
            h,m,ss=s.replace(',','.').split(':')
            return int(h)*3600+int(m)*60+float(ss)
        txt=movie.with_suffix(ext).read_text()
        for block in txt.strip().split('\n\n'):
            if block=='WEBVTT':continue
            lines=block.splitlines()
            if lines[0].isnumeric():lines.pop(0)
            a,b=map(seconds,lines.pop(0).split(' --> '))
            assert a<b and (not values or a>=values[-1][1])
            assert 1<=len(lines)<=2 and max(map(len,lines))<=42
            values.append((a,b,' '.join(lines)))
        return values
    caps=read_cues('.srt')
    assert caps==read_cues('.vtt')
    for r in rows:
        entries=[(a,b,t) for a,b,t in caps if a>=r['on']-.001 and b<=r['off']+.001]
        assert ' '.join(t for a,b,t in entries)==r['display']
        assert abs(entries[0][0]-r['on'])<.001 and abs(entries[-1][1]-r['off'])<.001
    assert ' '.join(t for a,b,t in caps)==' '.join(r['display'] for r in rows)
    report=dict(frames=frames,max_frame_time_error_s=float(delta),caption_count=len(caps),segments=len(rows),
        longest_line=max(map(len,movie.with_suffix(".srt").read_text().splitlines())),peak_characters_per_second=round(max(len(t)/(b-a) for a,b,t in caps),1))
    if not silent:
        audio=decode(movie)
        assert abs(len(audio)-frames*FRAME)<1024
        cards=[c for c in timeline['cuts'] if c['kind']=='card']
        assert len(cards)==8
        card_peaks=[float(np.max(abs(audio[c['f']*FRAME:c['stop']*FRAME]))) for c in cards]
        assert max(card_peaks)<.001,card_peaks
        log=json.loads((data/'voice_timeline.json').read_text())
        count=0
        for ch in log['chapters']:
            for a,b in ch['pauses']:
                x=ch['start_frame']*FRAME-ch['trim_samples']
                s=x+round((a+.06)*RATE)
                e=x+round((b-.06)*RATE)
                assert np.max(abs(audio[s:e]))<.01
                count+=1
        assert count==57
        ref=json.loads(Path('work/v3/silent/timing.json').read_text())['cuts']
        cuts=timeline['cuts']
        assert [t['key'] for t in cuts]==[t['key'] for t in ref]
        changed=sum(t['stop']-t['f']!=u['stop']-u['f'] for t,u in zip(cuts,ref))
        report.update(quiet_separators=count,chapter_card_peaks=card_peaks,shots=len(cuts),changed_durations=changed)
    print(movie,report)
    write_json(data/'audit.json',report)
if __name__=='__main__':
    folder=Path('work/v3')
    probe(Path('out/third_cut_silent.mp4'),folder/'silent')
    if 'placeholder' in sys.argv:probe(folder/'placeholder/LegendPlex-Analyzer-explainer.mp4',folder/'placeholder')
    if 'final' in sys.argv:probe(Path('out/LegendPlex-Analyzer-explainer.mp4'),folder/'final')
