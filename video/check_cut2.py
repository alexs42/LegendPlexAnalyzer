"""Inspect every frame between the review stills, including chapter joins."""
from edit2 import *
import subprocess as sp
import numpy as np
raw=sp.check_output(['ffmpeg','-nostdin','-v','error','-xerror','-threads','4','-i','out/second_cut.mp4','-filter_threads','2','-vf','scale=128:72:flags=area,format=gray','-pix_fmt','gray','-f','rawvideo','pipe:1'])
v=np.frombuffer(raw,dtype=np.uint8).reshape((-1,72,128))
assert len(v)==at
region=v[:,4:62,1:-1]
sd=np.concatenate([z.std(axis=(1,2)) for z in np.array_split(region,80)])
flat=np.flatnonzero(sd<4)
duplicates=np.flatnonzero(np.all(region[1:]==region[:-1],axis=(1,2)))+1
same=[(int(x[0]),int(x[-1]),next(t.src for t in tasks if t.f<=x[0]<t.stop)) for x in np.split(duplicates,np.where(np.diff(duplicates)>1)[0]+1) if len(x)>=45]
report=dict(frames=len(v),shots=len(tasks),low_contrast_frames=flat.tolist(),steady_view_ranges=same,frame_rate=30)
Path('work/v2/playback.json').write_text(json.dumps(report,indent=2))
print('frames',len(v),'low contrast',len(flat),flat[:8],'holds over 1.5 s',same)
assert not len(flat)
