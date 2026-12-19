"""Make edit proofs or encode selected complete shots while the camera is still rolling."""
import sys
from edit5 import plan
from film5 import render_all
from qa5 import check_sources
from voice5 import work
def available(op,selectors):
    r,s,b=plan()
    todo=[t for t in s if t.kind=='screen' and t.file('.json').is_file() and t.file('.time.json').is_file() and (not selectors or {t.key,t.take,t.cue,t.cue[0]}&selectors)]
    ok=[]
    for t in todo:
        try:check_sources([t],r)
        except Exception as e:print('REVIEW',t.key,str(e)[:130])
        else:ok.append(t)
    if op!='check':render_all(ok,b,work/('proof' if op=='proof' else 'reels'),op=='proof')
    print('Source checks',len(ok),'of',len(todo))
if __name__=='__main__':available(sys.argv[1],set(sys.argv[2:]))
