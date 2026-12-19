"""Build only from the snap23 exposures and the approved recorded soundtrack."""
from pathlib import Path
import json, subprocess as sp, sys, os
from concurrent.futures import ThreadPoolExecutor
import voice5, captions3, film5, edit5, qa5, check5, share5
from voice5 import work, base as movie

def mix():
    voice5.retime(True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        x=pool.submit(share5.compact_track)
        voice5.mix(work)
        x.result()
def check():
    import review5, audit5
    with ThreadPoolExecutor(max_workers=3) as pool:
        a=pool.submit(check5.media)
        b=pool.submit(sp.run,[sys.executable,'-u','review5.py'],check=True)
        audit5.cards()
        audit5.pages()
        a.result(); b.result()
    check5.sound()
    check5.sound(share5.small)

def main(op):
    if op=='mix':return mix()
    if op=='copies':return share5.share()
    if op=='check':return check()
    if op=='final':mix()
    rows,shots,bounds=edit5.plan()
    count=shots[-1].stop
    print(len(rows),'cues',len(shots),'shots.',count,'frames,',count/30,'s')
    qa5.notes(rows,shots,bounds,work,True)
    staged=work/movie.name
    captions3.captions(rows,staged)
    qa5.check_sources(shots,rows)
    if op=='proof':
        film5.render_all(shots,bounds,work/'proof',True)
        return
    tl=json.loads((work/'voice_timeline.json').read_text())
    assert tl['frames']==count and voice5.retime()==voice5.timings(tl)
    check5.sound(work/'narration.m4a')
    film5.render_all(shots,bounds,work/'reels')
    film5.join(shots,bounds,work/'reels',staged,work/'narration.m4a')
    verification=qa5.check_movie(staged,count,True)
    for suffix in ('.srt','.vtt','.mp4'):
        staged.with_suffix(suffix).replace(movie.with_suffix(suffix))
    voice5.write_json(work/'verification.json',verification)
    if op=='final':
        share5.share()
        check()
if __name__=='__main__':main(sys.argv[1] if len(sys.argv)>1 else 'final')
