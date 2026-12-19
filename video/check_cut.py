"""Decode every frame to check for blank frames and stalls, including between QA stills."""
from score import cues,parts
import json,subprocess as sp
from pathlib import Path
import numpy as np
raw=sp.check_output(['ffmpeg','-nostdin','-v','error','-xerror','-threads','4','-i','out/first_cut.mp4','-filter_threads','2','-vf','scale=128:72:flags=fast_bilinear,format=gray','-pix_fmt','gray','-f','rawvideo','pipe:1'])
v=np.frombuffer(raw,dtype=np.uint8).reshape((-1,72,128))
assert len(v)==cues[-1]['stop']
# Ignore the title rail, progress rule and subtitle band.
region=v[:,6:60,1:-1]
sd=np.concatenate([z.std(axis=(1,2)) for z in np.array_split(region,80)])
duplicates=np.flatnonzero(np.all(region[1:]==region[:-1],axis=(1,2)))+1
flat=np.flatnonzero(sd<4)
same=[(int(x[0]),int(x[-1])) for x in np.split(duplicates,np.where(np.diff(duplicates)>1)[0]+1) if len(x)>=45]
for c in cues:
    assert sum(b-a for a,b,v in parts(c))==c['n']
report=dict(frames=len(v),shots=sum(len(parts(c)) for c in cues),low_contrast_frames=flat.tolist(),frozen_ranges=same,frame_rate=30)
Path('work/playback.json').write_text(json.dumps(report,indent=2))
print('frames',len(v),'low contrast',len(flat),flat[:8],'holds over 1.5 s',same)
