"""Sidecar captions. Keep the display text intact and break at phrases or clauses."""
from functools import lru_cache
from pathlib import Path
import re, math
weak=set('the a an this those these your and of with to into that on from in at you when how per for than or where which as no up'.split())
def penalty(words,i):
    if i==len(words) or i==0:return 0
    w=words[i-1]
    if w[-1] in '.?!':return 0
    if w[-1]==',':return 6
    if w.lower() in weak or w.isnumeric() or w[-1].isdigit() and words[i].endswith('/mL'):return 130
    if words[i].lower() in ('and','when','with','as','or','which','from','then','but','before','to','so','through','how','that'):return 13
    return 32
# Preferred caption changes at spoken clauses. Use display tokens, never ASR spelling.
breaks={
 'B7':['The estimated limit of detection'],
 'B8':['asks more.','and predicted precision'],
 'P2':['runs locally.','including sample labels.'],
 'P5':['10 ng/mL.'],
 'P6':['in the draft.','10,000 pg/mL.'],
 'P10':['you say so.','the top standard,'],
 'P13':['in blue.','group and dilution,'],
 'G2':['well A3.','their ovals.'],
 'D2':['the split.'],
 'D3':['sees per row.','reports two.'],
 'R4':['pick IL-10.','compare groups and check'],
 'R7':['separate test plate,','identity uncertain.'],
 'R8':['choose Export.','or figures.'],
}
def chunks(text,duration,markers=None):
    words=text.split()
    count=len(words)
    def line(i,j):return ' '.join(words[i:j])
    @lru_cache(None)
    def wrap(a,b):
        options=[]
        if len(line(a,b))<=42:options.append((0,line(a,b)))
        for m in range(a+1,b):
            s,t=line(a,m),line(m,b)
            if max(len(s),len(t))<=42:
                options.append((3+.15*penalty(words,m)+.017*(len(s)-len(t))**2,s+'\n'+t))
        return min(options) if options else (math.inf,None)
    @lru_cache(None)
    def best(a):
        if a==count:return 0,[]
        results=[]
        for b in range(a+1,count+1):
            l=len(line(a,b))
            if l>85:break
            wrapscore,t=wrap(a,b)
            if t is None:continue
            length=duration*l/len(text)
            cost=24+wrapscore+penalty(words,b)+max(0,1.65-length)**2*80+max(0,length-5.6)**2*20
            score,rest=best(b)
            results.append((cost+score,[(a,b,t)]+rest))
        return min(results)
    if markers:
        parts=[];a=0
        for marker in markers+[text]:
            b=len(text[:text.index(marker)+len(marker)].split())
            t=wrap(a,b)[1]
            if not t:raise ValueError('Invalid caption break in '+text)
            parts.append((a,b,t));a=b
    else:parts=best(0)[1]
    assert ' '.join(' '.join(t.split()) for a,b,t in parts)==text
    return [(a/count,t) for a,b,t in parts]
def word_extent(w):
    # Approximate duration at the script read rate, accounting for pronounced display abbreviations.
    word=w.strip(',.?!')
    weight={'pg/mL':4,'ng/mL':4,'10,000':2,'10':1,'IL-6':2.8,'IL-10':2.8,'IL-5':2.8}.get(word)
    if not weight:weight=2 if re.fullmatch('[A-Z][0-9]+',word) else .49+len(word)*.11
    return weight+(.52 if w[-1] in '.?!' else .21 if w[-1]==',' else 0)
def when(r,prefix):
    """Estimate phrase boundaries inside a measured speech interval, preferring actual short rests."""
    words=r['display'].split()
    n=len(prefix.split())
    assert ' '.join(words[:n])==prefix,(prefix,r['id'])
    if 'display_cuts' in r:
        return r['display_cuts'][n-1]
    weights=[word_extent(w) for w in words]
    t0,t1=r['on'],r['off']
    t=t0+(t1-t0)*sum(weights[:n])/sum(weights)
    window=min(.49,.095*(t1-t0))
    pauses=[((a+b)/2,b-a) for a,b in r.get('quiet',[]) if abs((a+b)/2-t)<window]
    if pauses:
        best=min(pauses,key=lambda x:abs(x[0]-t)-min(.28,x[1]))
        return best[0]
    return t
def stamp(ms,sep):
    sec,m=divmod(ms,1000);h,sec=divmod(sec,3600);mm,s=divmod(sec,60)
    return f'{h:02d}:{mm:02d}:{s:02d}{sep}{m:03d}'
def captions(rows,path):
    cues=[]
    for r in rows:
        a=r.get('audible_on',r['on']);b=r.get('audible_off',r['off'])
        items=chunks(r['display'],b-a,breaks.get(r['id']) if 'display_cuts' in r else None)
        starts=[a]
        for i,(ratio,part) in enumerate(items[1:],1):
            prefix=' '.join(' '.join(q.split()) for _,q in items[:i])
            starts.append(when(r,prefix))
        starts.append(b)
        for (x,t),lo,hi in zip(items,starts,starts[1:]):
            begin,end=round(lo*1000),round(hi*1000)
            assert begin<end and (not cues or begin>=cues[-1][1]),(r['id'],lo,hi)
            cues.append((begin,end,t))
    assert ' '.join(' '.join(t.split()) for a,b,t in cues)==' '.join(r['display'] for r in rows)
    for ext,sep in [('srt',','),('vtt','.')]:
        text='WEBVTT\n\n' if ext=='vtt' else ''
        for i,(a,b,t) in enumerate(cues,1):
            if ext=='srt':text+=f'{i}\n'
            text+=f'{stamp(a,sep)} --> {stamp(b,sep)}\n{t}\n\n'
        Path(path).with_suffix('.'+ext).write_text(text)
    print('Sidecars',len(cues),'cues, longest line',max(len(l) for a,b,t in cues for l in t.splitlines()),
          'shortest cue',min(b-a for a,b,t in cues)/1000,'s')
