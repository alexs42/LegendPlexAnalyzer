"""Decode the full-size reels and show the click position at each recorded stop."""
from pathlib import Path
import csv,subprocess as sp,json,os,math
base=Path(os.environ.get('TAKES','recordings'))/'uhd'
reels=sorted(base.glob('[0-9][0-9]_*.tsv'))
assert len(reels)==6
for i,index in enumerate(reels):
    src=index.with_suffix('.mp4')
    data=json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(src)]))['streams']
    assert len(data)==1
    v=data[0]
    assert (v['codec_name'],v['width'],v['height'],v['avg_frame_rate'],v['pix_fmt'])==('h264',3840,2160,'30/1','yuv420p')
    rows=list(csv.DictReader(index.open(),delimiter='\t'))
    wanted=[];f=0
    for row in rows:
        assert int(row['frame'])==f
        f+=int(row['frames'])
        wanted.append('eq(n\\,%d)'%(f-3))
    assert int(v['nb_frames'])==f
    print(src.stem,len(rows),'shots,',f,'frames,',round(int(v['bit_rate'])/1e6,1),'Mb/s')
    vf='select='+'+'.join(wanted)+',scale=280:158:flags=area,tile=5x%d'%math.ceil(len(wanted)/5)
    sp.run(['ffmpeg','-nostdin','-loglevel','error','-xerror','-y','-threads','4','-i',str(src),'-filter_threads','2','-vf',vf,'-q:v','2','-fps_mode','passthrough',f'work/roll{i+1}.jpg'],check=True)
