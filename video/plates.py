from legendplex_analyzer.engine import panels, simulate
from pathlib import Path
import shutil, os, yaml
cfg=Path("run/config/config.yaml")
cfg.touch(mode=0o600)
shutil.copyfile("../cfg/legendplex-analyzer/config.yaml",cfg)
os.chmod(cfg,0o600)
d=yaml.safe_load(cfg.read_text())['assistant']
assert d['provider']=='openai_compatible' and d['openai_compatible']['url'].rstrip('/')=='http://127.0.0.1:18010/v1'
root=Path('run/data/plates')
for key in ('single','mix4'):
    files,_=simulate.make_plate(simulate.DESIGNS[key],folder=Path('run')/key)
    (root/key).mkdir(exist_ok=True)
    for f in files: shutil.copyfile(f,root/key/f.name)
# Match the dye-shift regression test in tests/test_engine_release.py.
p=panels.validate(dict(name='Pair',top_confirmed=True,standards=dict(levels=8,step=4),
                 beads=[dict(id=c,analyte=f'X{i}',top=10000) for i,c in enumerate(['B8','B9'])]))
design=dict(simulate.DEMO_DESIGN,panel=p,donors=['S1','S2'],groups=['Stim'],dilutions=[2],replicates=1,
            concentrations={'X0':{'Stim':800},'X1':{'Stim':270}},donor_sd_log10=0.,bead_weights={'B8':1.35},beads_per_analyte=(370,485))
simulate.make_plate(design,'lin20',7,[dict(kind='class_shift',well='A3',factor=1.16)],folder=root/'dye-shift')
