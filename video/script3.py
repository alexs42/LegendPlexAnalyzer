"""Record of changes from the approved copy. A normal build reads narration.json directly."""
import json
from pathlib import Path
import voice3
def prepare():
    rows=json.loads(Path('narration_second.json').read_text())
    by_id={r['id']:r for r in rows}
    def change(k,display,spoken=None):
        by_id[k].update(display=display,spoken=spoken or display)
    for k,a,b in [('B5','eff test','F test'),('P7','bee four','B four'),('G2','ay three','A three'),('G4','eff seven','F seven'),('D1','gee four','G four'),('D5','bee ten','B ten'),('C2','dee two','D two')]:
        assert a in by_id[k]['spoken']
        by_id[k]['spoken']=by_id[k]['spoken'].replace(a,b)
    change('P8','Check the blue fields against your lot certificate. Earlier values appear beside the messages that supplied them.')
    change('P9','The Assistant asks about the sample matrix. Accept all applies only the values read from your last message.')
    change('P10','Values from before your last message are kept only when you say so. Choose Keep for the top standard, then Keep all for the rest.')
    change('P11','Choose Accept all again to save the completed panel. Undo reverses just that batch. The standards stay in place.')
    change('C3','That point sits well above the curve. Its recovery breaks the run of passing standards. The grey dashes show the fit without it.')
    change('C4','Preview highlights that fit in blue. You decide whether to exclude the well. Record your reason and choose which curves it affects.')
    change('E1','The mean includes both wells. Follow A7 alone, from its adjusted concentration back to the curve, the signal and the beads.',
           'The mean includes both wells. Follow A seven alone, from its adjusted concentration back to the curve, the signal and the beads.')
    # Minutes on the picture timeline include eight 57-frame cards and room for chapter pauses.
    # Give long or technical phrases more room than the caption-led cut.
    lengths=dict(O1=3.9,O2=6.1,A3=7.5,A5=7.25,A6=8.4,B2=8.15,B7=7.6,B9=7.6,
                 P6=8.5,P7=11.2,P8=8.4,P9=8.7,P10=12.0,P11=9.7,G3=9.4,G6=10.1,
                 D3=10.4,C2=10.5,C3=10.3,C4=10.9,R3=9.0,R8=12.6,E1=10.8)
    at=0
    last=None
    for r in rows:
        ch=r['chapter']
        if ch!=last and ch not in ('LegendPlex Analyzer','Closing'):at+=voice3.CARD
        last=ch
        dur=round(lengths.get(r['id'],r['duration'])*30)
        r.update(start=round(at/30,6),duration=round(dur/30,6))
        at+=dur
    assert 510*30<=at<=585*30
    print(at,'frames',round(at/30,2),'s.',sum(len(r['spoken'].split()) for r in rows),'words')
    chapters=voice3.chapters(rows)
    for c in chapters:print(c['id'],len(c['segment_ids']),c['characters'])
    voice3.write_json('narration.json',rows)
    voice3.write_json('voice/chapters.json',chapters)
if __name__=='__main__':prepare()
