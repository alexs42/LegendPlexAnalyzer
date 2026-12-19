"""Local English Wav2Vec2 CTC recognition and alignment of the ten recorded chapters."""
import hashlib, json, re, sys
from pathlib import Path
from difflib import SequenceMatcher
import numpy as np
import voice3 as v

MODEL = v.ROOT / 'local/wav2vec'
CACHE = v.ROOT / 'local/ctc'
SHA = 'e46614273f03ff4b87923a965e417fa72004825522cb007c9c25633b8475490d'
VOCAB = json.loads((MODEL/'vocab.json').read_text())
LABELS = {n:c for c,n in VOCAB.items()}
def model():
    import onnxruntime as rt
    path=MODEL/'model.onnx'
    with path.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=SHA:
            raise ValueError('Unexpected Wav2Vec2 model file')
    opt=rt.SessionOptions()
    opt.intra_op_num_threads=6
    opt.inter_op_num_threads=1
    return rt.InferenceSession(str(path),opt,providers=['CPUExecutionProvider'])

def recognize(path,net):
    # Chunk on the 20 ms grid with 3 seconds of extra context either side.
    # Use only central predictions. Audio origin is the same decoded MP3 as the edit.
    key=hashlib.sha256(path.read_bytes()).hexdigest()
    filename=CACHE/f'{path.stem}-{key}-{SHA[:8]}.npy'
    if filename.is_file():
        return np.load(filename),key
    if not net: net.append(model())
    signal=np.frombuffer(v.ff(['-xerror','-i',path,'-ar',16000,'-ac',1,'-f','f32le','pipe:1']),'<f4')
    if not np.isfinite(signal).all() or signal.std()<1.e-4:
        raise ValueError(f'{path} has unusable speech')
    n=(len(signal)-400)//320+1
    pred=[]
    for start in range(0,n,850):
        end=min(n,start+850)
        a=max(0,start-150)
        b=min(n,end+150)
        x=signal[320*a:320*b+80]
        x=(x-x.mean())/np.sqrt(x.var()+1.e-7)
        logits=net[0].run(None,{'input_values':x[None,:]})[0][0]
        assert len(logits)==b-a
        pred.append(logits[start-a:end-a])
    y=np.vstack(pred)
    if not np.isfinite(y).all(): raise ValueError(f'{path} recogniser failed')
    CACHE.mkdir(exist_ok=True,parents=True)
    np.save(filename,y)
    return y,key

def greedy(y):
    seq=y.argmax(axis=1)
    return [(LABELS[int(seq[i])],int(i)) for i in np.flatnonzero((seq!=0)&(seq!=np.r_[-1,seq[:-1]]))]

def warm():
    net=[]
    for c in v.read():
        y,key=recognize(v.VOICE/c['file'],net)
        print(c['id'],len(y)/50,''.join(c for c,i in greedy(y)).replace('|',' '),flush=True)


def norm(w):
    return re.sub("[^A-Z']",'',w.upper().replace('’',"'"))

def force(y,words):
    """Viterbi path through CTC blank, repeated characters and word delimiters."""
    target='|'.join(words)+'|'
    ids=np.zeros(2*len(target)+1,dtype=np.int32)
    ids[1::2]=[VOCAB[c] for c in target]
    # A skip across a blank is legal only for distinct successive nonblanks.
    jump=(ids!=0)&(ids!=np.roll(ids,2))
    jump[:2]=False
    d=np.full(len(ids)+2,-np.inf,dtype=np.float32)
    d[2]=0.
    choices=np.zeros((len(y),len(ids)),dtype=np.uint8)
    for t,row in enumerate(y-y.max(1,keepdims=True)):
        left=np.where(jump,d[:-2],-np.inf)
        x=d[1:-1]
        stay=d[2:]
        choices[t]=np.where(left>np.maximum(stay,x),2,x>stay)
        d[2:]=row[ids]+np.maximum(np.maximum(stay,x),left)
    if not np.isfinite(d[-2:]).any():raise ValueError('No complete CTC path')
    state=len(ids)-1-int(d[-2]>d[-1])
    path=np.empty(len(y),dtype=int)
    for t in reversed(range(len(y))):
        path[t]=state
        state-=int(choices[t,state])
    enter=np.searchsorted(path,np.arange(1,len(ids),2))
    leave=np.searchsorted(path,np.arange(2,len(ids),2))
    if state!=0 or not (enter<leave).all():raise ValueError('Incomplete CTC alignment')
    result=[]
    j=0
    for w in words:
        i=j
        j+=len(w)
        result.append(dict(text=w,first=int(enter[i]),last=int(leave[j-1]),delimiter=int(enter[j]),
            chars=enter[i:j].tolist(),support=round(float(np.mean([VOCAB[c] in y[m:k].argmax(1) for c,m,k in zip(w,enter[i:j],leave[i:j])])),4)))
        j+=1
    return result

def script(c):
    parts=[[norm(w) for w in row.split()] for row in c['text'].split(v.PAUSE)]
    offsets=np.cumsum([0]+[len(row) for row in parts])
    return sum(parts,[]),list(zip(c['segment_ids'],offsets[:-1].tolist(),offsets[1:].tolist(),strict=True))


def independent_check(y,words,parts,aligned,name):
    """Map unprompted ASR words to script, including substitutions and split compounds.
    A forced path alone is insufficient: even wrong text can be forced through CTC.
    """
    tokens=greedy(y)
    decoded=''.join(c for c,k in tokens).replace('|',' ').split()
    match=SequenceMatcher(None,words,decoded,autojunk=False)
    mapped={i+k:j+k for i,j,size in match.get_matching_blocks() for k in range(size)}
    if match.ratio()<.8:
        raise ValueError(f'{name}: wrong or incomplete recording ({match.ratio():.1%} word match)')
    results={}
    for key,i,j in parts:
        first,last=aligned[i],aligned[j-1]
        lo=0 if i==0 else (aligned[i-1]['last']+first['first'])//2
        hi=len(y) if j==len(words) else (last['last']+aligned[j]['first'])//2
        heard=''.join(c for c,k in tokens if lo<=k<hi).replace('|',' ').strip()
        similarity=SequenceMatcher(None,''.join(words[i:j]),heard.replace(' ',''),autojunk=False).ratio()
        n=sum(k in mapped for k in range(i,j))
        coverage=np.mean([q['support'] for q in aligned[i:j]])
        for test,description in [
            (n>=.55*(j-i),'too few matching words'),
            (similarity>=.78,'transcript mismatch'),
            (coverage>=.78,'poor acoustic support'),
            (min(first['support'],last['support'])>=.55,'unreliable first or last word'),
            (any(k in mapped for k in range(i,i+3)) and any(k in mapped for k in range(j-3,j)),'missing edge'),
        ]:
            if not test:raise ValueError(f'{name} / {key}: {description}, decoded "{heard}"')
        results[key]=dict(recognised=heard,exact_matches=n,word_count=j-i,
                          character_match=round(similarity,5),ctc_support=round(float(coverage),5))
    return results

def word_times(seq,parts,duration):
    """Two clocks, both in decoded source seconds. Preserve the underlying emissions.

    Wav2Vec2 labels are sparse, with 20 ms stride. Internal word boundaries divide
    the unlabelled interval, limiting carry across a sentence break. To compare
    with the voice tool's punctuation-inclusive clock we calibrate ONE set of
    onset/release parameters for the voice, shared by all words and chapters.
    Reference timestamps are never used as edit points. The acoustic interval
    below is independent of these conventions and protects consonants at edits.
    """
    words=[]
    for i,w in enumerate(seq):
        left=w['first']/50
        right=w['last']/50
        start=max(0.,left-.03)
        if i: start=max((seq[i-1]['last']/50+left)/2,start)
        end=min(duration,right+.08)
        if i+1<len(seq): end=min(end,(right+seq[i+1]['first']/50)/2)
        words.append(dict(word=w['text'].lower(),start=round(start,4),end=round(end,4),
                          ctc_start=left,ctc_end=right,support=w['support']))
    for key,i,j in parts:
        first,last=seq[i],seq[j-1]
        # The onset anchor falls in the head of the first word. Vowel attacks
        # and initial words have clear onsets. Bound the lag for consonants.
        onset=first['first']/50
        if i and first['text'][0] not in 'AEIOU':
            onset+=min(.20,(first['delimiter']-first['first'])/100)
        if j<len(seq):
            nxt=seq[j]
            vowel=next((k for c,k in zip(nxt['text'],nxt['chars']) if c in 'AEIOUY'),nxt['first'])
            attack=min(.14,(vowel-nxt['first'])/50)
            # Allocate trailing CTC blank to the final word/punctuation. Longer
            # words get a longer release. Reserve the incoming consonant attack.
            tail=.39+.03*min(6,max(0,len(last['text'])-6))-attack
            end=min(nxt['first']/50-.06,last['delimiter']/50+tail)
        else:
            end=min(duration-.025,last["last"]/50+.16)
        words[i]['start']=round(onset,4)
        words[j-1]['end']=round(end,4)
        length=end-onset
        rate=(j-i)/length if length>0 else 0
        if not (1.0<length<20 and 1.1<rate<5.7 and 7<len(' '.join(q['word'] for q in words[i:j]))/length<24):
            raise ValueError(f'{key}: implausible {length:.3f} seconds for {j-i} words')
    prev=0.
    for w in words:
        if not prev<=w['start']<w['end']<=duration or w['end']-w['start']>1.85:
            raise ValueError(f'Invalid word order or timing: {w} after {prev}')
        prev=w['end']
    return words

def references():
    checks=[]
    for line in (v.VOICE/'KNOWN_BOUNDARIES.md').read_text().splitlines():
        if not line.startswith('- '):continue
        name,rest=line[2:].split('.mp3: ')
        left,right=rest.split(' (previous')
        times=lambda s:[float(x) for x in re.findall(r'\d+\.\d+',s)]
        starts,ends=times(left),times(right)
        offset=1 if left.startswith('segment 2 starts') else 0
        checks.extend((name,i+offset,'start',t) for i,t in enumerate(starts))
        checks.extend((name,i,'end',t) for i,t in enumerate(ends))
    if len(checks)!=30 or len({e[0] for e in checks})!=5:
        raise ValueError(f'Incomplete reference file ({len(checks)} endpoints)')
    return checks

def validate(chapters):
    checked=[]
    for name,idx,edge,value in references():
        row=chapters[name]['segments'][idx]
        obs=row['words'][0 if edge=='start' else -1][edge]
        error=round(abs(obs-value),5)
        if error>.15:
            raise ValueError(f"{name}/{row['id']} {edge}: {obs} differs from {value} by {error:.3f} s")
        checked.append(dict(chapter=name,segment=row['id'],edge=edge,reference=value,aligned=obs,
                            error=error))
    return checked

def align(work):
    net=[]
    chapters={}
    for c in v.read():
        path=v.VOICE/c['file']
        y,key=recognize(path,net)
        text,parts=script(c)
        raw=force(y,text)
        scores=independent_check(y,text,parts,raw,c['file'])
        duration=len(v.decode(path))/v.RATE
        words=word_times(raw,parts,duration)
        segments=[dict(id=k,words=words[i:j],**scores[k]) for k,i,j in parts]
        chapters[c['id']]=dict(sha256=key,duration=duration,segments=segments)
        print(c['file'],len(segments),'segments,',len(words),'words, minimum character match',
              min(s['character_match'] for s in segments),flush=True)
    checks=validate(chapters)
    print(len(checks),'reference endpoints, max error',max(x['error'] for x in checks),'s')
    v.write_json(work/'alignment.json',dict(model='Xenova/wav2vec2-base-960h',model_sha256=SHA,
                 method='CPU ONNX, unprompted transcript match and CTC forced alignment at 20 ms',
                 chapters=chapters,references=checks))

if __name__=='__main__':
    if sys.argv[1:]==['warm']: warm()
    else:align(Path(sys.argv[1]))
