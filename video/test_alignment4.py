"""Exercise fail-closed behavior without touching a recording, cache or deliverable."""
from copy import deepcopy
import json
import numpy as np
import align4 as align
import voice3 as v

def reject(label,fn):
    try:fn()
    except ValueError as exc:print('Rejected',label,exc)
    else:raise AssertionError(label+' was accepted')

def test():
    chapters=json.loads((v.ROOT/'final/alignment.json').read_text())['chapters']
    checks=align.validate(chapters)
    assert len(checks)==30 and max(r['error'] for r in checks)<=.15
    offset=deepcopy(chapters)
    offset['closing']['segments'][1]['words'][0]['start']+=.3
    reject('shifted boundary',lambda:align.validate(offset))
    ch=next(c for c in v.read() if c['id']=='signals')
    words,parts=align.script(ch)
    raw,_=align.recognize(v.VOICE/ch['file'],[])
    def verify(data):
        path=align.force(data,words)
        align.independent_check(data,words,parts,path,ch['file'])
        return align.word_times(path,parts,len(data)/50)
    verify(raw)
    # Delete D3a, the shortest segment, then permute D1 and D2 in the
    # original recogniser emissions. Neither test edits any input media.
    intervals=[(round(w['words'][0]['ctc_start']*50),round(w['words'][-1]['ctc_end']*50)+5) for w in chapters['signals']['segments']]
    a,b=intervals[3]
    reject('dropped D3a',lambda:verify(np.concatenate([raw[:a],raw[b:]])))
    a,b=intervals[1]
    reject('swapped D1/D2',lambda:verify(np.concatenate([raw[a:b],raw[:a],raw[b:]])))
    reject('implausible speed',lambda:verify(np.repeat(raw,4,axis=0)))
if __name__=='__main__':test()
