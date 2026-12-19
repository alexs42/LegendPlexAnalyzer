"""Audit saved and live Assistant requests used for the final edit, without logging identifiers."""
from pathlib import Path
from hashlib import sha256
import json,re,subprocess as sp
from edit5 import plan
from check5 import work,master,output,small,table,digest,write_json

def fingerprint(item):
    sent=item['sent']
    sent[0]['text']=item['system_prompt']['text']
    return sha256(json.dumps(sent,sort_keys=True).encode()).hexdigest()

def messages(path):
    return json.loads(path.read_text())['assistant']

def requests():
    old=messages(next(Path('run/v3/sessions/20261218_182738_setup').glob('*/session.json')))
    old+=messages(Path('run/sessions/20261218_154207/20261218-154417-b6ad0b/session.json'))
    assert len(old)==10
    subjects=['IL-6 kit','Top standard','B4 and layout','A3','F7','G4','G4 count','IL-5','Dagger','Groups']
    approved={fingerprint(row):row for row in old}
    def takes(tag):
        p=Path('recordings/v5_'+tag)
        d=Path('run/v5/sessions')/(p/'sessions.txt').read_text().strip()
        return [r for f in sorted(d.glob('*/session.json')) for r in messages(f)]
    plate,demo,joint,decision=map(takes,['plate','demo','joint','decision'])
    logs={t:set(x.split()[-1] for x in (Path('recordings/v5_'+t)/'unmatched.log').read_text().splitlines())
          for t in ('plate','demo','joint','decision')}
    rows=[]
    for t,row,idx in zip(['plate']*3+['demo']*2+['joint']*4+['decision']*3,
                        plate+demo+joint[:4]+decision[-3:],[0,1,2,3,4,4,5,6,7,None,8,9],strict=True):
        key=fingerprint(row)
        assert row['location']=='network' and row['provider']=='openai_compatible' and row['valid']
        assert key in logs[t] and key not in approved
        prev=old[idx] if idx is not None else None
        imgs=[i['sha256'] for m in row['sent'] for i in m['images']]
        same_images=bool(prev and imgs and imgs==[i['sha256'] for m in prev['sent'] for i in m['images']])
        if prev:assert prev['system_prompt']['text']!=row['system_prompt']['text']
        name=subjects[idx] if idx is not None else 'D2 proposal'
        if idx==4:name+=' combined' if t=='joint' else ' shortcut'
        rows.append(dict(item=name,take=t,source='local',request_sha256=key,prior_sha256=fingerprint(prev) if prev else '',
            image_count=len(imgs),images_same=same_images if imgs and prev else '',image_sha256=','.join(imgs)))
        if t=='joint' and idx in (4,5):
            assert [digest(Path('recordings/v5_joint')/f'{subjects[idx]}_{i}.png') for i in range(2)]==imgs
    table('requests.tsv',rows)
    print('Original requests',len(approved),'matched',sum(r['request_sha256'] in approved for r in rows))
    print('Complete sets of identical plot images',sum(r['images_same']==True for r in rows))
    return plate[0]['model']

def privacy(model):
    rows,shots,bounds=plan()
    bad=re.compile(r'/home/|/mnt/|/Users/|\b[A-Z]:\\|#code=|file://|\b[\w.-]{1,64}@[\w.-]{1,128}\.[a-z]+|'+re.escape(model),re.I)
    def clean(text,part):
        assert not bad.search(text),part
    exposure=set()
    for t in shots:
        if t.kind!='screen':continue
        for ext in ('.json','.time.json'):
            clean(t.file(ext).read_text(),t.key)
        timeline=json.loads(t.file('.time.json').read_text())
        exposure.update(str(t.folder/'live'/name) for _,name in timeline['frames'])
    clean((work/'timing.json').read_text(),'script and overlays')
    for path in [master.with_suffix('.srt'),master.with_suffix('.vtt')]:clean(path.read_text(),path.name)
    outputs=[]
    for path in (master,output,small):
        if not path.exists():continue
        data=sp.check_output(['ffprobe','-v','error','-of','json','-show_entries','stream_tags:format_tags',path]).decode()
        clean(data,path.name)
        outputs.append(path.name)
    summary=dict(browser_shots=sum(t.kind=='screen' for t in shots),unique_browser_exposures=len(exposure),files=outputs,
                 private_strings_found=0)
    print(summary)
    write_json(work/'privacy.json',summary)
if __name__=='__main__':privacy(requests())
