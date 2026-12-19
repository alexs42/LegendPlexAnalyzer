"""Rebuild the extended opening from the archived v5 film and snap23 exposures."""
import json
import re
import subprocess as sp
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OUT = Path('out')
OLD = OUT / 'previous-2'
WORK = Path('work/v6')
MEDIA = WORK / 'media'
STEM = 'LegendPlex-Analyzer-explainer'
FILES = [STEM + suffix + '.mp4' for suffix in ('', '-720p', '-small')]
FPS, SR = 30, 48000
TITLE = 321
OLD_CUT, OLD_N = 507, 16752
LEAD, DELTA = 176, 256
CUT, N = OLD_CUT + DELTA, OLD_N + DELTA
assert LEAD * 1600 == 275 * 1024 and DELTA * 1600 == 400 * 1024

def ff(*args):
    sp.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-y', *map(str,args)], check=True)

def probe(path):
    data = sp.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_data',
                            '-of', 'json', path])
    return json.loads(data)['streams']

def sound(name):
    return MEDIA / ('small.m4a' if name == FILES[2] else 'master.m4a')

def extend_audio(name):
    """Retain AAC priming, both utterances together, and the entire original track.
    Duplicate only quiet AAC frames, well inside the two silent regions.
    """
    target = sound(name)
    plain = target.with_suffix('.aac')
    padded = target.with_suffix('.extended.aac')
    ff('-i', OLD/name, '-map', '0:a:0', '-c', 'copy', '-f', 'adts', plain)
    data = plain.read_bytes()
    units, i = [], 0
    while i < len(data):
        assert data[i:i+2] == b'\xff\xf1'
        size = (int.from_bytes(data[i+3:i+6], 'big') >> 5) & 8191
        assert size >= 7 and i+size <= len(data)
        units.append(data[i:i+size])
        i += size
    assert len(units) == OLD_N*1600//1024 + 1
    for k in (101, 751):
        assert len(units[k]) == 13 and len({u[7:] for u in units[k-4:k+5]}) == 1
    units[751:751] = [units[751]] * ((DELTA-LEAD)*1600//1024)
    units[101:101] = [units[101]] * (LEAD*1600//1024)
    padded.write_bytes(b''.join(units))
    ff('-itsoffset', '-0.021333333', '-f', 'aac', '-i', padded,
       '-c', 'copy', '-bsf:a', 'aac_adtstoasc', '-movie_timescale', SR, target)
    a, = probe(target)
    print(target, a['start_pts'], a['duration_ts'], a['nb_frames'])
    assert a['start_pts'] == 0 and a['duration_ts'] == N*1600
    assert int(a['nb_frames']) == len(units)

def audio():
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(extend_audio, [FILES[0], FILES[2]]))

def captions():
    for ext in ('.srt','.vtt'):
        src = OLD / (STEM+ext)
        def offset(m):
            h,minute,s,ms = map(int, m.group(1,2,3,5))
            t = ((h*60+minute)*60+s)*1000+ms
            shift = LEAD if t*FPS < OLD_CUT*1000 else DELTA
            # SRT and WebVTT store integer milliseconds. Choose the nearest
            # value that preserves the first frame at or after each boundary.
            frame = (t*FPS + 999)//1000 + shift
            t += round(shift*1000/FPS)
            t = min(frame*1000//FPS, max(t,(frame-1)*1000//FPS+1))
            s,ms = divmod(t,1000)
            minute,s = divmod(s,60)
            h,minute = divmod(minute,60)
            return f'{h:02}:{minute:02}:{s:02}{m[4]}{ms:03}'
        text,n = re.subn(r'(\d\d):(\d\d):(\d\d)([,.])(\d\d\d)', offset, src.read_text())
        assert n == 288
        (MEDIA / src.name).write_text(text)

def publish_captions():
    captions()
    for ext in ('.srt','.vtt'):
        name = STEM+ext
        (MEDIA/name).replace(OUT/name)

def intro(name):
    return MEDIA/('open'+name[len(STEM):])

def video_args(name):
    from opening6 import SHOTS
    cuts = ','.join(str(f/FPS) for f,_,_ in SHOTS)
    return ['-c:v','libx264','-threads','5','-preset',
            'veryfast' if name==FILES[0] else 'medium',
            '-crf',str([14,17,27][FILES.index(name)]),
            '-g','360','-force_key_frames',cuts,
            '-pix_fmt','yuv420p','-color_primaries','bt709','-color_trc','bt709',
            '-colorspace','bt709','-movie_timescale',str(SR),'-movflags','+faststart']

def check_intro(name):
    v, = probe(intro(name))
    assert int(v['nb_frames']) == CUT and v['duration_ts'] == CUT*512
    old, _ = probe(OLD/name)
    print(intro(name), intro(name).stat().st_size, 'bytes', flush=True)
    assert old['extradata'] == v['extradata'], (old['extradata'], v['extradata'])

def render():
    from opening6 import views, SHOTS, END
    assert SHOTS[0][0] == TITLE and END == CUT
    name = FILES[0]
    args = ['ffmpeg','-nostdin','-v','error','-y','-filter_threads','2',
            '-f','rawvideo','-pix_fmt','rgb24','-s','1920x1080','-r','30',
            '-i','pipe:0','-an','-vf','scale=out_color_matrix=bt709:flags=accurate_rnd+full_chroma_int,format=yuv420p',
            *video_args(name),intro(name)]
    with sp.Popen(args,stdin=sp.PIPE) as enc:
        for i,im in enumerate(views()):
            enc.stdin.write(im.tobytes())
            if i % 150 == 0: print('Opening frame',i)
        enc.stdin.close()
        assert enc.wait() == 0
    check_intro(name)

def copy_intro(name):
    ff('-filter_threads','2','-i',intro(FILES[0]),'-an',
       '-vf','scale=1280:720:flags=lanczos,format=yuv420p',*video_args(name),intro(name))
    check_intro(name)

def copies():
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(copy_intro, FILES[1:]))

def mux(name):
    tail = MEDIA / (name+'.tail.mp4')
    check_intro(name)
    # Start both fragments on IDRs. The copied tracks already have the exact
    # same parameter sets. Avoid converting H.264 packets to Annex B and back.
    ff('-ss','16.900','-i',OLD/name,'-map','0:v:0','-c','copy',tail)
    t, = probe(tail)
    assert int(t['nb_frames']) == OLD_N-OLD_CUT and t['start_pts']==0
    join = intro(name).with_suffix('.ffconcat')
    join.write_text(f"ffconcat version 1.0\nfile '{intro(name).name}'\nduration {CUT/FPS:.6f}\nfile '{tail.name}'\n")
    dest = MEDIA / name
    ff('-f','concat','-safe','0','-auto_convert','0','-i',join,'-i',sound(name),
       '-map','0:v:0','-map','1:a:0','-c','copy','-movie_timescale',SR,
       '-movflags','+faststart',dest)
    v,a = probe(dest)
    print(name,dest.stat().st_size,'bytes',v['duration_ts'],a['duration_ts'])
    assert v['start_pts']==a['start_pts']==0 and v['duration_ts']==N*512
    assert a['duration_ts']==N*1600 and int(v['nb_frames'])==N
    if name == FILES[-1]: assert dest.stat().st_size < 28_000_000

def assemble():
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(mux,FILES))
    captions()
    for name in [*FILES,STEM+'.srt',STEM+'.vtt']:
        (MEDIA / name).replace(OUT / name)

if __name__ == '__main__':
    stages = {'audio':audio, 'render':render, 'copies':copies, 'mux':assemble,
              'captions':publish_captions}
    for action in (('audio','render','copies','mux') if sys.argv[1]=='all' else sys.argv[1:]):
        stages[action]()
