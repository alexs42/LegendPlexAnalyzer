"""Run the application's fixed model check, storing its real result in the video configuration."""
from legendplex_analyzer.assistant.routes import S, _last_check, model_check, Options, make_provider
s=S.load()
name=s['provider']
assert name=='openai_compatible' and s[name]['url'].rstrip('/')=='http://127.0.0.1:18010/v1'
def run():
    if not _last_check(s):
        provider=make_provider(name,s,S.config_dir())
        options=Options(model=S.model_of(s,name),thinking=S.thinking_of(s,name),timeout=300)
        model_check.run_check(provider,options,arms=("images",),parallel=3,emit=lambda ev,d: print(d.get('done'), d.get('total'),d.get('case'),d.get('outcome'),flush=True),store=S.config_dir())
    last=_last_check(s)
    assert last and last['summary']['images']['found']>0
    print('Stored matching check',last['summary']['images'])
if __name__=='__main__':run()
