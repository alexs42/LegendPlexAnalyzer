"""Encode the compact picture against a decimal byte budget. Copy the verified AAC unchanged."""
from pathlib import Path
import json, subprocess as sp
from voice3 import ROOT
work=ROOT/'final'
master=Path('out/LegendPlex-Analyzer-explainer.mp4')
output=master.with_name(master.stem+'-720p.mp4')
def share():
    info=json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',master]))
    video,audio=info['streams']
    duration=float(video['duration'])
    bitrate=int((56_500_000*8/duration-int(audio['bit_rate']))//1000)
    temp=work/output.name
    for p in [1,2]:
        print('720p pass',p,'at',bitrate,'kb/s',flush=True)
        args=['ffmpeg','-nostdin','-xerror','-v','error','-y','-threads','4','-i',master,
              '-map','0:v:0','-filter_threads','3','-vf','scale=1280:720:flags=lanczos,format=yuv420p',
              '-c:v','libx264','-threads','14','-preset','medium','-b:v',str(bitrate)+'k','-g','180',
              '-pix_fmt','yuv420p','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
              '-passlogfile',work/'share','-pass',str(p),'-progress',work/f'pass{p}.log']
        args+=['-an','-f','null','-'] if p==1 else ['-map','0:a:0','-c:a','copy','-movflags','+faststart',temp]
        sp.run(args,check=True)
    n=temp.stat().st_size
    if n>=60_000_000:raise ValueError(f'Send copy too large ({n} bytes)')
    streams=json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',temp]))['streams']
    v,a=streams
    assert (v['width'],v['height'])==(1280,720) and a['codec_name']=='aac'
    for field in ('nb_frames','duration','avg_frame_rate','pix_fmt','start_time','codec_name'):
        assert v[field]==video[field],field
    temp.replace(output)
    print(output,n,'bytes')
if __name__=='__main__':share()
