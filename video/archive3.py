"""Reuse the three snap21 replies for the panel pickup only on byte-matching requests."""
import os,sys,json
from pathlib import Path
from legendplex_analyzer.assistant.providers.openai_compatible import OpenAICompatibleProvider as Local
from legendplex_analyzer.assistant.providers.base import Reply
from legendplex_analyzer.assistant.tasks import _text_of
from legendplex_analyzer.__main__ import main
root=Path(os.environ['VIDEO'])
archive=next((root/'run/v3/sessions/20261218_182738_setup').glob('*/session.json'))
take=root/os.environ['TAKES']
history=json.loads(archive.read_text())['assistant']
cache=[]
for i,r in enumerate(history):
    assert r['provider']=='openai_compatible' and r['location']=='network' and r['valid'] and len(r['replies'])==1
    r['sent'][0]['text']=r['system_prompt']['text']
    cache.append((r['sent'],r))
live=Local.complete
def cached(self,messages,images,schema,options):
    sig=_text_of(messages)
    for old,r in cache:
        if sig!=old or options.thinking!=r['thinking_requested']:continue
        text=r['replies'][0]
        with (take/'matches.jsonl').open('a') as f:
            print(json.dumps(dict(id=r['id'],source=r['time'],task=r['task'],well=r['args'].get('well'),message=r['message'],images=old[-1]['images'])),file=f)
        return Reply(json.loads(text),text,r['usage'],r['seconds'],r['model'],r['thinking_used'],r['notes'])
    with (take/'unmatched.log').open('a') as f:print('Fresh call at 127.0.0.1:18010',sig[-1]['text'][:60],file=f)
    return live(self,messages,images,schema,options)
Local.complete=cached
raise SystemExit(main())
