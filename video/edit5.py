"""Snap23 shot allocation on the previously aligned word clocks."""
import json, os
from pathlib import Path
from edit3 import Shot as Base, F, chapters, titles, stamp, spoken_sequence, when
from voice5 import retime
from cards5 import TITLE,CHAPTER,END

# Reuse all unaffected word cuts, directing the exceptions at the recorded phrase.
sequence=dict(spoken_sequence)
sequence.update(
    O2=('coldProp',('Follow the signal through LegendPlex Analyzer,','coldSnap'),(.795,'coldCurve')),
    S1=('launch',(90/258,'start')),
    G6=('scatterSent',('You send the scatter plot,','gatepic'),
        ('You send the scatter plot, classification and reporter plots,','gatefacts')),
    R8=('returntable',('Back on the demonstration plate,','export'),
        ('Back on the demonstration plate, choose Export. Download the workbook,','exports'),
        ('Back on the demonstration plate, choose Export. Download the workbook, tables or figures.','report')),
)

class Shot(Base):
    @property
    def folder(self):
        batch=os.getenv('V5_BATCH','')
        if batch and not batch.replace('_','').replace('-','').isalnum():raise ValueError('Invalid batch name')
        return Path('recordings/v5_'+(batch+'_' if batch else '')+self.take)
    @property
    def move(self):
        if not self.focus:return self.n,0,0,0,0
        # Short head and tail moves keep the enlarged text on screen.
        if self.key in ('exports','report','keep','earlier','fields','gatepic','coldProp','coldSnap','curve','gatefacts','export','units','intro','keepall','expand','reason','choices','defineQ'):
            wide=round(self.n*self.wide)
            ease=9 if self.n>90 and self.key!="exports" else 7
            return wide,ease,self.n-wide-ease*2-2,ease,2
        return super().move

def specification():
    plan=json.loads(Path('plan3.json').read_text())
    for k,v in plan.items():
        v['take']='plate' if v['take'] in ('plate','folder','kit','finish') else 'demo'
    def frame(k,box,focus=None,**kw):
        plan[k].update(box=box,focus=focus,**kw)
    plan['launch']=dict(label='Launching LegendPlex Analyzer',take='opening')
    frame('start',None,[626,41,935,178],zoom=2.05,label='Stanic Lab   /   Internal-use software')
    frame('coldSnap',[266,180,415,346],[164,86,462,416],zoom=1.6,wide=.435,label='F7   /   Preview the new gates')
    frame('fields',[463,333,711,385],[459,329,715,387],wide=.45,label='Check the analyte and bead code')
    frame('keep',[[0,[630,178,670,200]],[.72,None]],[6,176,718,203],zoom=1.32,wide=.43,event=.925)
    frame('gatefacts',None,[739,113,952,260],wide=.41)
    frame('numbers',None,[739,113,952,236])
    plan['g4signal']['focus']=[449,355,583,506]
    frame('curves',None,label='A calibration for each analyte')
    plan['curve']['wide']=.52
    plan['curve']['box']=[283,173,407,268]
    plan['exports']['wide']=.394
    plan['report']['wide']=.422
    plan['undo']['box']=[[0,[651,72,691,98]],[.175,None],[.57,[29,119,105,446]]]
    plan['intro'].update(phrase=r'Understood: a single-analyte IL-6 kit[.]',focus=[733,103,957,250])
    plan['convert'].update(focus=[733,103,957,214])
    frame('layout',[[0,[27,265,107,449]],[.22,[166,106,572,125]]],[4,81,719,127],phrase='',zoom=1.28)
    frame('questions',[736,280,954,362],[733,278,957,364])
    plan['demo']['box']=[30,110,139,467]
    plan['normalanswer'].update(phrase=r'The gates of well A3 look good[.]|the dark cores.*?inside the ovals|No changes proposed[.]',focus=[733,103,957,311])
    first_joint={'coldProp','coldSnap','coldCurve','refit','what','scatterSent','gatepic','gatefacts','preview','applied','checked'}
    for cue,views in sequence.items():
        if cue[0] in 'DCRE':
            first_joint.update([views[0],*[name for point,name in views[1:]]])
    for k in first_joint:plan[k]['take']='joint'
    for cue,views in sequence.items():
        if cue[0] in 'RE' or cue in ('C3','C4','C5'):
            for k in [views[0],*[name for point,name in views[1:]]]:plan[k]['take']='decision'
    plan['refit'].update(phrase='ovals sit to the left of both clusters.*?miss this well[.]',focus=[733,103,957,213])
    frame('coldProp',[737,196,954,289],[732,196,957,289])
    plan['gatefacts']['focus']=[739,113,952,273]
    plan['locate']['box']=[69.5,114,85.5,130]
    plan['g4response'].update(phrase=r'each bead code shows one compact *reporter cloud in its row[.]',focus=[733,103,957,247])
    plan['ceiling'].update(phrase=r'includes standard well D2, which reads far out of line',focus=[733,103,957,249])
    plan['d2']['box'][0][1]=[334,198,379,239]
    for k in ('d2','curvepreview'):plan[k]['focus']=[164,110,532,305]
    # The results change notice occupies 29 points above the table in this session.
    frame('adjust',[[0,[240,100,399,124]],[.2431,[164,194,520,225]],
                    [.4387,[296,101,398,123]],[.5751,[164,194,520,225]]],[161,98,526,227])
    frame('wells',[[0,[482,101,523,123]],[.2652,[470,194,526,218]],
                   [.65,[256,194,312,218]]],[162,126,527,219])
    plan['define'].update(focus=[733,103,957,261])
    plan['plots']['box']=[724,155,836,239]
    frame('groups',[[0,[161,124,615,327]],[.45,[623,124,949,327]]],[626,126,946,325])
    plan['group'].update(phrase=r'Medians and maxima.*?quantifiable samples only[.]|median *8[.]65|median *1320')
    frame('resultplots',[[0,[161,124,615,327]],[.52,[373,245,532,317]]],[163,126,612,325])
    plan['nightResult']['box'][1][1]=[515,193,571,219]
    frame('nightGates',[636,149,940,162],[604,119,948,266])
    frame('report',[185,226,774,287],[181,221,779,292])
    frame('reportdecisions',[[0,[184,2,776,187]],[.32,[185,118,775,160]],
                             [.69,[185,160,775,184]]],[323,118,778,189],zoom=2.12)
    return plan

def plan(timing=None):
    rows=json.loads(Path('narration.json').read_text())
    spec=specification()
    if timing is None:timing=retime()
    shots=[Shot('title','Title',titles[0],0,TITLE,'StanicLab','brand')]
    at=TITLE;bounds={}
    for r in rows:
        key=r['id'];ch=r['chapter'];idx=titles.index(ch)
        r.update(timing[key])
        if ch not in bounds:
            bounds[ch]=[at,None]
            if 0<idx<9:
                assert r['f']-at==CHAPTER
                shots.append(Shot('card'+str(idx),'Card',ch,at,at+CHAPTER,chapters[ch]['kicker'],'card'))
                at+=CHAPTER
        assert at==r['f'] and at/30<=r['on']<r['off']<=r['stop']/30, (r,at)
        if key not in sequence:
            assert key=='E2' or idx in (1,2)
            label={1:'Sandwich immunoassay    /    Schematic',2:'Calibration    /    Schematic',9:'Demonstration plate'}[idx]
            shots.append(Shot(key,key,ch,at,r['stop'],label,'art' if key!='E2' else 'brand'))
        else:
            take,*cuts=sequence[key]
            start=at
            for point,nxt in [*cuts,(1.,None)]:
                end=F(when(r,point)) if isinstance(point,str) else at+round((r['stop']-at)*point)
                if end-start<5:raise ValueError('Too little time for '+key+' / '+take)
                shot=Shot(take,key,ch,start,end,voiced=True,**spec[take])
                shots.append(shot)
                take=nxt;start=end
        at=r['stop'];bounds[ch][1]=at
    assert shots[-1].n==END
    assert len(set(s.key for s in shots))==len(shots)
    assert all(a.stop==b.f for a,b in zip(shots,shots[1:]))
    return rows,shots,bounds
