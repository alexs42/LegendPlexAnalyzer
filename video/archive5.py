"""Read-through for the 10 original responses, local provider only. No application files changed."""
from pathlib import Path
import hashlib, json, os
from legendplex_analyzer.assistant.providers.openai_compatible import OpenAICompatibleProvider as Local
from legendplex_analyzer.assistant.providers.base import Reply
from legendplex_analyzer.assistant.tasks import _text_of
from legendplex_analyzer.__main__ import main
from model_check import S
root=Path(os.environ['VIDEO'])
take=Path(os.environ['TAKES'])
cfg=S.load()
assert cfg['provider']=='openai_compatible' and cfg[cfg['provider']]['url'].rstrip('/')=='http://127.0.0.1:18010/v1'
cache=[]
for archive in [next((root/'run/v3/sessions/20261218_182738_setup').glob('*/session.json')),
                root/'run/sessions/20261218_154207/20261218-154417-b6ad0b/session.json']:
    for r in json.loads(archive.read_text())['assistant']:
        assert r['provider']=='openai_compatible' and r['location']=='network' and r['valid'] and len(r['replies'])==1
        r['sent'][0]['text']=r['system_prompt']['text']
        cache.append((r['sent'],r))
assert len(cache)==10
# Later pickups can also reuse any completed, valid snap23 response to an
# identical request. All sources are prior, isolated camera sessions.
for archive in sorted((root/'run/v5/sessions').glob('*/*/session.json')):
    if Path(os.environ['LEGENDPLEX_ANALYZER_SESSIONS']) in archive.parents: continue
    for r in json.loads(archive.read_text())['assistant']:
        if r['provider']!='openai_compatible' or r['location']!='network' or not r['valid'] or len(r['replies'])!=1:continue
        r['sent'][0]['text']=r['system_prompt']['text']
        cache.append((r['sent'],r))
live=Local.complete
def cached(self,messages,images,schema,options):
    sig=_text_of(messages)
    sha=hashlib.sha256(json.dumps(sig,sort_keys=True).encode()).hexdigest()
    for old,r in cache:
        if sig!=old or options.thinking!=r['thinking_requested'] or self.resolve_model(options.model)!=r['model']:continue
        text=r['replies'][0]
        with (take/'matches.jsonl').open('a') as f:
            print(json.dumps(dict(request_sha256=sha,id=r['id'],source=r['time'],task=r['task'],well=r['args'].get('well'),message=r['message'],images=old[-1]['images'])),file=f)
        return Reply(json.loads(text),text,r['usage'],r['seconds'],r['model'],r['thinking_used'],r['notes'])
    with (take/'unmatched.log').open('a') as f:print('Fresh call at 127.0.0.1:18010',sha,file=f)
    return live(self,messages,images,schema,options)
Local.complete=cached
raise SystemExit(main())
