"""Exercise the production shell command on local eSpeak files. Archive proof separately."""
import hashlib, json, os, subprocess as sp, sys
from pathlib import Path
from voice3 import ROOT, VOICE, placeholders, read, write_json
def digest(f):
    with f.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def test():
    proof=ROOT/'placeholder'
    if proof.exists():raise FileExistsError('Proof directory already exists. Keep each test separate.')
    proof.mkdir()
    name='LegendPlex-Analyzer-explainer'
    outputs=[Path('out')/(name+ext) for ext in ('.mp4','.srt','.vtt')]
    if any(f.exists() for f in outputs):raise FileExistsError('Existing programme in out/. Test stopped before writing audio.')
    placeholders()
    hashes=json.loads((ROOT/'synthesis/input_hashes.json').read_text())
    paths=[VOICE/f for f in hashes]
    try:
        # Run with an incorrect count FIRST. Use a valid two-segment track where eight are expected.
        bad=paths[1]
        bad.rename(proof/'good_track.mp3')
        with bad.open('xb') as f:f.write(paths[0].read_bytes())
        try:
            run=sp.run(['bash','build.sh','final'],stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
            (proof/'rejection.log').write_text(run.stdout)
            print('Negative test',run.returncode,run.stdout)
            assert run.returncode and 'expected 7 internal pauses, found 1' in run.stdout and not any(f.exists() for f in outputs)
        finally:
            if digest(bad)==hashes[paths[0].name]:
                bad.rename(proof/'wrong_track.mp3')
                (proof/'good_track.mp3').rename(bad)
        sp.run(['bash','build.sh','final'],check=True)
        for path in outputs:path.rename(proof/path.name)
        for name in ['timing.json','verification.json','voice_timeline.json','framing.tsv']:
            (proof/name).write_bytes((ROOT/'final'/name).read_bytes())
        (proof/'chapters.json').write_bytes((VOICE/'chapters.json').read_bytes())
        (proof/'README.md').write_text('# Timing proof only\n\nAll ten voices in this test are local eSpeak placeholders. The production output folder is reserved for the real narration.\n')
    finally:
        for path in paths:
            if path.is_file() and digest(path)==hashes[path.name]:path.rename(proof/path.name)
    print('Test passed. Staged test files moved out of voice and out.')
if __name__=='__main__':test()
