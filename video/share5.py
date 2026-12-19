"""Create two compact 720p copies with controlled video budgets and a 48 kHz voice track."""
import subprocess as sp, json, os
from pathlib import Path
from voice5 import work,base as master
from voice3 import ff,raw,measure
from concurrent.futures import ThreadPoolExecutor
output=master.with_name(master.stem+'-720p.mp4')
small=master.with_name(master.stem+'-small.mp4')
def streams(clip):
    return json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',clip]))['streams']
def compact_track():
    path=work/'compact.m4a'
    # Encode once from the same approved PCM mix as the master.
    for ceiling in [-3.55,-4.15]:
        chain=(f'aresample=192000,alimiter=level=false:limit={10**(ceiling/20)}:attack=5:release=80:latency=1,'
               'aresample=48000,pan=stereo|c0=c0|c1=c0')
        ff([*raw(work/'speech.f32'),'-af',chain,'-ar',48000,'-ac',2,'-c:a','aac','-b:a','96k','-cutoff','20000','-aac_ms','1',path])
        lu,tp=measure(['-i',path])
        print('Compact track',lu,tp,flush=True)
        if abs(lu+16)<.5 and tp< -1.65:return path
    raise ValueError('Check small-copy voice')
def encode(destination):
    video,audio=streams(master)
    voice=work/('compact.m4a' if destination==small else 'narration.m4a')
    seconds=float(video['duration'])
    assert abs(float(streams(voice)[0]['duration'])-seconds)<.024
    budget=26_750_000 if destination==small else 76_000_000
    bitrate=int((budget-voice.stat().st_size)*8/seconds//1000)
    temp=work/destination.name
    tag='send' if destination==small else 'hd'
    for p in [1,2]:
        print(destination.name, 'pass',p,'at',bitrate,'kb/s',flush=True)
        args=['ffmpeg','-nostdin','-xerror','-v','error','-y','-threads','4','-i',master,
              '-i',voice,'-map','0:v:0','-filter_threads','2','-vf','scale=1280:720:flags=lanczos,format=yuv420p',
              '-c:v','libx264','-threads','10','-preset','medium','-b:v',str(bitrate)+'k','-g','210',
              '-pix_fmt','yuv420p','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
              '-passlogfile',work/tag,'-pass',str(p),'-progress',work/f'{tag}{p}.log']
        args+=['-an','-f','null','-'] if p==1 else ['-map','1:a:0','-c:a','copy','-movflags','+faststart',temp]
        sp.run(args,check=True)
    n=temp.stat().st_size
    if destination==small:assert n<28_000_000,n
    v,a=streams(temp)
    assert (v['width'],v['height'])==(1280,720) and a['codec_name']=='aac'
    for field in ('nb_frames','duration','avg_frame_rate','pix_fmt','start_time','codec_name'):
        assert v[field]==video[field],field
    temp.replace(destination)
    print(destination,n,'bytes')
def share():
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(encode,[output,small]))
if __name__=='__main__':share()
