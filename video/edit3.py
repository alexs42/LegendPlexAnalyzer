"""Shot boundaries follow each spoken cue, and where possible a specific phrase in it."""
from pathlib import Path
from dataclasses import dataclass
import json
from score import chapters
from captions3 import when
from voice3 import CARD
titles=list(chapters)
def F(t):return round(t*30)
def stamp(f):
    m,s=divmod(f/30,60)
    return f'{int(m):02d}:{s:05.2f}'
def estimated(rows):
    d={}
    for i,r in enumerate(rows):
        s=F(r['start']);e=s+F(r['duration'])
        inside=i and r['chapter']==rows[i-1]['chapter']
        more=i<len(rows)-1 and r['chapter']==rows[i+1]['chapter']
        d[r['id']]=dict(f=s,stop=e,on=s/30+(.35 if inside else .15),off=e/30-(.35 if more else .22))
    return d

# Subsequent shots begin after the quoted prefix, or at a fraction of the cue.
# Keep very short inserts wide. A long answer gets a little more reading time.
sequence={
'O1':('coldSheet',(.19,'coldMiss')),
'O2':('coldSnap',(.11,'coldCurve'),(.22,'coldProp')),
'S1':('start',),
'S2':('drop',(.46,'path')),
'S3':('single',),
'P1':('map',),
'P2':('chat',('Check the badge. This model runs locally.','chatPrivacy')),
'P3':('introQ',(.62,'intro')),
'P4':('missing',),
'P5':('convertQ',),
'P6':('convert',(.51,'units')),
'P7':('layoutQ',(.58,'layout')),
'P8':('fields',('Check the blue fields against your lot certificate.','sources')),
'P9':('questions',('The Assistant asks about the sample matrix.','accept')),
'P10':('earlier',('Values from before your last message are kept only when you say so.','keep'),(.745,'keepall')),
'P11':('commit',('Choose Accept all again to save the completed panel.','undo')),
'P12':('recent',),
'P13':('demo',('Find your standards in blue.','sample')),
'P14':('channels',),
'P15':('panel',('In Panel, compare the peaks with the library, or build a mix.','panel2')),
'G1':('sheet',('On Gates, scan the wells on shared axes.','bands')),
'G2':('choose',(.26,'normal'),('Back on scatter, open well A3. Both dark cores sit inside their ovals.','normalbands')),
'G3':('normalchat',('Ask the Assistant to check these gates.','normalanswer')),
'G4':('locate',('Now check well F7.','displaced')),
'G5':('refit',(.72,'what')),
'G6':('scatterSent',(.21,'gatepic'),(.63,'gatefacts')),
'G7':('preview',),
'G8':('applied',('Choose Apply. The program fits the gates to this well, rechecks identities,','checked')),
'D1':('split',('Try the same visual check on G4.','g4pic')),
'D2':('g4response',),
'D3':('pairedQ',('Ask specifically how many clouds it sees per row.','paired')),
'D3a':('numbers',),
'D4':('g4signal',('On Signals, the reporter trace has two peaks.','signal')),
'D5':('beads',('Switch the heat map to bead counts.','sparse')),
'C1':('curves',(.42,'curve')),
'C2':('ceilingQ',(.52,'ceiling')),
'C3':('d2',),
'C4':('curvepreview',(.485,'reason'),(.745,'choices')),
'C5':('review',(.43,'expand')),
'R1':('adjust',),
'R2':('wells',),
'R3':('defineQ',(.31,'define')),
'R4':('plots',('Open Plots and pick IL-10.','groups')),
'R5':('groupQ',('Ask it to compare the stimulated and unstimulated groups.','group')),
'R6':('resultplots',),
'R7':('shiftreview',(.245,'shiftgates'),('On a separate test plate, a shift in classification makes bead identity uncertain.','withheld')),
'R8':('returntable',(.21,'export'),(.47,'exports'),('Back on the demonstration plate, choose Export. Download the workbook, tables or figures.','report')),
'R9':('reportdecisions',),
'E1':('nightResult',(.66,'nightGates')),
}
# Final-only changes put the photographed states on the words that explain
# them. Keep the silent cut's sequence and framing independently reproducible.
spoken_sequence=dict(sequence)
spoken_sequence.update({
    'S2': ('drop',('Put the files for one plate in a folder, with one file per well.', 'path')),
    'P3': ('introQ',(.665,'intro')),
    'P6': ('convert',('Check the conversion in the draft. 10,000 pg/mL.','units')),
    'P7': ('layoutQ',('Now give the code. IL-6 is on bead B4.','layout')),
    'P10': ('earlier',sequence['P10'][1],
            ('Values from before your last message are kept only when you say so. Choose Keep for the top standard,','keepall')),
    'G5': ('refit',(.535,'what')),
    'G6': ('scatterSent',('You send the scatter plot,','gatepic'),
           ('You send the scatter plot, classification and reporter plots, instructions','gatefacts')),
    'C1': ('curves',('Open Curves. Each analyte has its own calibration.','curve')),
    'C2': ('ceilingQ',('Ask why the upper limit of quantification is so low.','ceiling')),
    'C4': ('curvepreview',(.538,'reason'),('Preview highlights that fit in blue. You decide whether to exclude the well. Record your reason and','choices')),
    'C5': ('review',(.57,'expand')),
    'R3': ('defineQ',(.255,'define')),
    'R7': ('shiftreview',('On a separate test plate,','shiftgates'),sequence['R7'][2]),
    'R8': ('returntable',('Back on the demonstration plate,','export'),
           (.50,'exports'),sequence['R8'][3]),
})

@dataclass
class Shot:
    key:str
    cue:str
    chapter:str
    f:int
    stop:int
    label:str
    kind:str='screen'
    box:tuple=None
    focus:tuple=None
    zoom:float=1.
    wide:float=.48
    mode:str=''
    phrase:str=''
    take:str='demo'
    event:float=None
    voiced:bool=False
    @property
    def src(self):return 'chat' if self.key=='chatPrivacy' else self.key
    @property
    def n(self):return self.stop-self.f
    @property
    def folder(self):return Path('recordings/v3_'+self.take)
    def file(self,ext):return self.folder/(self.src+ext)
    @property
    def factor(self):
        if not self.focus:return 1.
        if self.src in ('gatepic','g4pic'):return self.zoom
        x,y,X,Y=self.focus
        return min(self.zoom,1836/(2*(X-x)),958/(2*(Y-y)))
    @property
    def move(self):
        n=self.n
        if not self.focus or n<32:return n,0,0,0,0
        lead=round(n*self.wide)
        h=max(4,round(min(.14*n,14 if self.phrase else 19)))
        r=max(4,round(min(.119*n,11 if self.phrase else 16)))
        end=max(2,min(6,round(.027*n)))
        if self.src=='layout':end=min(25,round(n*.125))
        assert n-lead-h-r-end>0,self
        return lead,h,n-lead-h-r-end,r,end
def plan(timing=None):
    rows=json.loads(Path('narration.json').read_text())
    spec=json.loads(Path('plan3.json').read_text())
    if timing is None:timing=estimated(rows)
    shots=[];at=0;bounds={}
    for r in rows:
        id=r['id'];ch=r['chapter'];idx=titles.index(ch)
        r.update(timing[id])
        if ch not in bounds:
            bounds[ch]=[at,None]
            if 0<idx<9:
                card_frames=r['f']-at
                if not 0<card_frames<=CARD:raise ValueError('Bad card length')
                shots.append(Shot('card'+str(idx),'Card',ch,at,at+card_frames,chapters[ch]['kicker'],'card'))
                at+=card_frames
        assert at==r['f'] and at/30<=r['on']<r['off']<=r['stop']/30, (r,at)
        if id not in sequence:
            assert id=='E2' or idx in (1,2)
            label={1:'Sandwich immunoassay    /    Schematic',2:'Calibration    /    Schematic',9:'Demonstration plate'}[idx]
            shots.append(Shot(id,id,ch,at,r['stop'],label,'art'))
        else:
            key,*cuts=(spoken_sequence if 'display_cuts' in r else sequence)[id]
            start=at
            for point,nxt in [*cuts,(1.,None)]:
                end=F(when(r,point)) if isinstance(point,str) else at+round((r['stop']-at)*point)
                if end-start<5:raise ValueError('Too little time for '+id+' / '+key)
                shot=Shot(key,id,ch,start,end,voiced='display_cuts' in r,**spec[key])
                shots.append(shot)
                key=nxt;start=end
        at=r['stop'];bounds[ch][1]=at
    assert len(set(s.key for s in shots))==len(shots)
    assert all(a.stop==b.f for a,b in zip(shots,shots[1:]))
    return rows,shots,bounds
