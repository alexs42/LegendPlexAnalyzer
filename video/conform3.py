"""Hold the result of the D2 calculation. Keep the full camera record in v3_reason."""
from pathlib import Path
import json,os
a=Path('recordings/v3_reason')
b=Path('recordings/v3_range')
def run():
    b.mkdir(exist_ok=True)
    (b/'live').mkdir(exist_ok=True)
    data=json.loads((a/'expand.time.json').read_text())
    for item in [a/'expand.json',a/'expand.jpg',a/'expand.png',a/'sessions.txt',*(a/'live'/n for t,n in data['frames'])]:
        target=b/item.relative_to(a)
        if not target.exists():os.link(item,target)
        else:assert target.samefile(item)
    # Place the final, calculated chart a little before the push begins.
    down=data['events'][0][0]
    data['duration']=down+(data['frames'][-2][0]-down)/.335
    data['frames'].append([data['duration'],data['frames'][-1][1]])
    (b/'expand.time.json').write_text(json.dumps(data,indent=2)+'\n')
if __name__=='__main__':run()
