"""Offline silent or narrated online edit, with matched picture, mix and caption checks."""
import sys,subprocess as sp
from pathlib import Path
import voice3,qa3,film3,edit3,captions3

def main(op):
    final=op=='final'
    work=voice3.ROOT/('final' if final else 'silent')
    work.mkdir(exist_ok=True,parents=True)
    voice3.read()
    # Validate ALL stems before encoding any pictures or replacing a deliverable.
    timing=voice3.prepare(work) if final else None
    rows,shots,bounds=edit3.plan(timing)
    count=shots[-1].stop
    if not final:assert 510*30<=count<=585*30,count
    print(len(rows),'segments in',len(bounds),'chapters.',len(shots),'shots.',count,'frames,',count/30,'s')
    qa3.check_sources(shots,rows)
    qa3.notes(rows,shots,bounds,work,final)
    movie=Path('out')/('LegendPlex-Analyzer-explainer.mp4' if final else 'third_cut_silent.mp4')
    staged=work/movie.name
    captions3.captions(rows,staged)
    if op!='review':
        audio=voice3.mix(work) if final else None
        film3.render_all(shots,bounds,work/'reels')
        film3.join(shots,bounds,work/'reels',staged,audio)
        result=qa3.check_movie(staged,count,final)
        for suffix in ('.srt','.vtt','.mp4'):
            staged.with_suffix(suffix).replace(movie.with_suffix(suffix))
    else:
        result=qa3.check_movie(movie,count)
        for suffix in ('.srt','.vtt'):
            assert staged.with_suffix(suffix).read_bytes()==movie.with_suffix(suffix).read_bytes()
    voice3.write_json(work/'verification.json',result)
    if not final:
        qa3.extract(movie,shots,bounds,work)
        sp.run([sys.executable,'player_test3.py'],check=True)
    print('Verified',movie,'with matching SRT and WebVTT')
if __name__=='__main__':
    try:main(sys.argv[1])
    except (ValueError,FileNotFoundError) as err:raise SystemExit('BUILD FAILED — '+str(err))
