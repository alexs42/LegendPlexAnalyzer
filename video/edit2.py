"""Narration, time in whole frames, and task apertures on a 960 x 540 proxy.
Rectangles are edges (left, top, right, bottom). An aperture is a contiguous
piece of the same real frame. It lifts off its original location, enlarges
and returns there. The intact, dimmed window remains behind it.
"""
from score import chapters,cues as first
from pathlib import Path
import os, json, math
from dataclasses import dataclass
fps=30
def F(seconds):return int(round(fps*seconds))
def stamp(f):
    m,s=divmod(f/fps,60)
    return f'{int(m):02d}:{s:05.2f}'
spoken={r['id']:r['text'] for r in json.loads(Path('narration_first.json').read_text())}
spoken.update(P5='Give just the top standard, ten nanograms per milliliter. Ask for picograms per milliliter.',
              P6='Check the conversion in the draft. Ten thousand picograms per milliliter. The bead code is still missing.',
              P7='Now give the code. Interleukin six is on bead bee four. Put duplicate standards in columns one and two, with blanks in row A.',
              P9='The Assistant asks about the sample matrix. Check the dilutions and inspect each replacement before you commit.')
forms={'eff test':'F-test','bee four':'B4','ay three':'A3','eff seven':'F7','gee four':'G4','bee ten':'B10','dee two':'D2',
       'interleukin six':'IL-6','Interleukin six':'IL-6','interleukin ten':'IL-10','interleukin five':'IL-5',
       'four parameter':'four-parameter','five parameter':'five-parameter','lot specific':'lot-specific','greater than sign':'greater-than sign'}
def display(i):
    s=spoken[i]
    for a,b in forms.items():s=s.replace(a,b)
    if i=='P5':s='Give just the top standard, 10 ng/mL. Ask for pg/mL.'
    if i=='P6':s='Check the conversion in the draft. 10,000 pg/mL. The bead code is still missing.'
    if i=='P7':s=s.replace('columns one and two','columns 1 and 2')
    return s
@dataclass
class Task:
    src:str
    dur:float
    label:str
    box:tuple=None
    focus:tuple=None
    zoom:float=0
    wide:float=.48
    offset:float=0
    mode:str=''
    kind:str='screen'
    hold:float=0
    @property
    def n(self):return F(self.dur)
    @property
    def move(self):
        if not self.focus:return self.n,0,0,0,0
        a=round(self.n*self.wide)
        h=max(2,round(min(.14*self.n,19)))
        r=max(2,round(min(.119*self.n,16)))
        t=max(2,min(6,round(.027*self.n)))
        if self.hold:
            # Keep the marked lines on the window from the opening frames.
            # Slightly faster ramps give long replies time at reading size.
            h=14;r=11;t=4
            a=min(a,max(round(self.n*.34),self.n-h-r-t-F(self.hold)))
        if self.src=="layout":t=32  # The two duplicate columns stay visible after reading.
        assert a>0 and self.n-a-h-r-t>0,self
        return a,h,self.n-a-h-r-t,r,t
    @property
    def factor(self):
        if not self.focus:return 1
        if self.src in ("gatepic","g4pic"):return self.zoom
        x,y,X,Y=self.focus
        return min(self.zoom,1824/((X-x)*S),846/((Y-y)*S))
    @property
    def folder(self):
        if self.reel in ('plate','setup','tour') and os.getenv('PLATE_TAKE'):return Path(os.environ['PLATE_TAKE'])
        if self.src in override and not os.getenv('TAKES'):return Path(override[self.src])
        if self.src in ('defineQ','pairedQ','groupQ','ceilingQ') and not os.getenv('TAKES'):return Path('recordings/retake_inputs')
        return Path(os.getenv('TAKES','recordings/retake_'+self.reel))
    def file(self,ext):return self.folder/(self.src+ext)
S=1568/960
override=json.loads(Path('conform2.json').read_text()) if Path('conform2.json').exists() else {}
titles=list(chapters)
tasks=[]; cues=[]; at=0
def chapter(n):
    global ch,at
    ch=titles[n]
    if n in range(1,9):
        push('card'+str(n),1.9,chapters[ch]['kicker'],kind='card')
def push(src,dur,label,box=None,focus=None,z=2.14,w=.48,off=0,mode='',kind='screen',hold=0):
    global at
    task=Task(src,dur,label,box,focus,z,w,off,mode,kind,hold)
    task.reel=reel;task.chapter=ch;task.f=at;task.stop=at+task.n
    tasks.append(task)
    if kind!='screen':cue(src,at,task.stop)
    at=task.stop
    return task
def cue(k,i,j):
    cues.append(dict(id=k,chapter=ch,text=display(k) if k in spoken else '',spoken=spoken.get(k,''),f=i,n=j-i,stop=j,start=i/30,duration=(j-i)/30))
def say(ids,*cuts):
    a=cues[-1]['stop'] if cues else 0
    keys=ids.split()
    assert len(keys)==len(cuts)+1
    for key,k in zip(keys,(*cuts,None)):
        b=at if k==None else a+F(k)
        assert a<b<=at,(key,a,b,at)
        cue(key,a,b)
        a=b
def art(n,times):
    chapter(n)
    for j,sec in enumerate(times):push('AB'[n-1]+str(j+1),sec,'Sandwich immunoassay    /    Schematic' if n==1 else 'Calibration    /    Schematic',kind='art')
def screen(*args,**kwargs):
    kwargs.setdefault('mode',mode)
    return push(*args,**kwargs)
def answer(src,dur,label,box,focus,hold=4,z=2.52):
    screen(src,dur,label,box,focus,z,.419,hold=hold)
mode=''
reel='archive'
chapter(0)
screen('coldSheet',.8,'F7   /   Find the well',(560,381,626,430))
screen('coldMiss',3.4,'F7   /   Missed clusters',(284,188,506,383),(164,86,591,473),1.34,.43)
say('O1')
screen('coldSnap',.7,'F7   /   Preview the fit',(252,180,424,348))
screen('coldCurve',.7,'F7   /   Read the curve',(171,105,755,335))
mode='Plot images + measurements'
screen('coldProp',5.3,'F7   /   Assistant proposal',(736,266,954,350),(732,265,957,351),2.38,.43)
say('O2')
mode=''
art(1,[6.9,7.3,5.7,6.6,6.8,7.8,6.9,7.5])
art(2,[7.6,6.8,7.7,8,7.9,8,6.4,8.4,6.2])
reel='plate'
chapter(3)
screen('start',7.3,'From beads to concentration',[(0,(27,54,404,118)),(1.48,(37,172,193,314)),(2.82,(216,172,386,314)),(3.93,(397,172,563,314)),(4.92,(576,172,757,314)),(6.06,(767,172,918,314))],(33,166,926,319),1.24)
say('S1')
screen('drop',4.4,'One FCS file per well',(45,442,355,538),(34,337,366,540),1.79)
screen('path',5.3,'Open a folder',(46,403,353,433),(36,343,363,441),2.22)
say('S2')
screen('single',6.6,'One classification peak',(9,38,670,79),(0,36,675,81),1.63)
say('S3')
chapter(4)
screen('map',7.1,'Set up the plate',[(0,(17,108,676,500)),(2.7,(811,332,906,356)),(4.7,(886,5,955,31))])
say('P1')
mode='Text & table facts'
screen('chat',3.8,'Assistant   /   On your network',(735,40,875,62),(731,36,959,86),2.44)
screen('chat',5.1,'Assistant   /   What leaves the page',(736,499,953,535),(731,446,960,540),2.58,off=3.8)
say('P2')
reel='setup'
screen('introQ',4.45,'Describe the kit',(737,446,953,495),(731,446,960,540),2.38)
answer('intro',6.5,'The first draft',(737,135,953,173),(733,104,957,219))
screen('missing',4.45,'Check the bead assignment',(586,289,710,337),(461,283,713,392),2.19)
say('P3 P4',7.5)
screen('convertQ',6.6,'Set the units',(737,445,953,495),(731,446,960,540),2.36)
say('P5')
screen('convert',4.9,'Check the conversion',(737,147,953,185),(733,112,957,231),2.41,.41,hold=1.4)
screen('units',4.8,'Top standard and bead code',(462,302,711,407),(459,298,715,433),2.23)
say('P6')
screen('layoutQ',6.4667,'Add B4 and duplicate standards',(737,445,953,495),(731,446,960,540),2.43)
screen('layout',6.1,'Review the proposed map',(737,135,953,159),(733,104,957,279),2.45,.423,hold=1.6)
screen('fields',4.5,'Check the lot values',(462,302,711,409),(459,298,715,413),2.26)
screen('sources',4.15,'Check the source tags',[(0,(84,108,717,137)),(1.98,(123,191,229,210))],(7,108,717,213),1.56)
say('P7 P8',11.95)
screen('questions',4.3,'Confirm the sample matrix',(741,333,948,378),(736,323,953,380),2.55)
screen('replacements',3.6,'Inspect replacements',(84,135,658,191),(8,107,717,213),1.56)
say('P9')
screen('accept',8.4,'Accept all entries',[(0,(542,82,607,108)),(4.11,(10,37,720,70))],(0,35,728,103),1.5,.49)
say('P10')
screen('undo',6.4,'Undo the set',[(0,(651,72,690,97)),(3.24,(460,268,714,351))],(459,267,714,351),2.09,.53)
say('P11')
mode=''
reel='tour'
screen('recent',4.9,'Recent sessions',[(0,(645,338,925,440)),(2.61,(392,418,567,452))])
reel='landmarks'
screen('demo',5.25,'Duplicate standard columns',[(0,(31,110,139,498)),(3.36,(138,111,192,162))])
screen('sample',5.4,'A3   /   Group and dilution',[(0,(690,162,944,259)),(2.5,(693,322,942,445))],(690,159,944,445),1.8)
say('P12 P13',7.2)
screen('channels',7.8,'Classification and reporter channels',(690,277,944,434),(690,275,945,435),2.39)
say('P14')
screen('panel',4.6,'Panel   /   Check the peaks',(690,121,944,263),(689,94,946,264),2.06)
screen('panel2',4.6,'Panel   /   Match each code to its analyte',(690,189,942,315),(691,192,944,347),2.32)
say('P15')
chapter(5)
screen('sheet',4.2,'Compare scatter across wells',[(0,(175,132,949,529)),(2.49,(281,64,350,89))])
screen('bands',4.0,'Compare classification peaks',(303,135,625,280),(303,132,625,283),1.97)
say('G1')
screen('choose',2.1,'Select A3',(302,132,369,184))
screen('normal',3.6,'A3   /   Scatter',(286,226,415,390),(163,92,591,473),1.35)
screen('normalbands',3.5,'A3   /   Classification bands',(636,117,718,237),(605,91,948,267),2)
say('G2')
reel='archive'
mode='Plot images + measurements'
screen('normalchat',2.5,'Ask for a visual review',(737,375,952,402))
answer('normalanswer',7.7,'A3   /   Gate review',(737,233,953,258),(733,103,957,262))
say('G3')
screen('locate',2.1,'Find F7',(73,115,97,141))
screen('displaced',6.9,'F7   /   Look above the ovals',(269,184,427,348),(164,87,462,419),1.55)
say('G4')
answer('refit',7.35,'F7   /   The Assistant’s finding',(737,159,953,196),(733,104,957,296))
screen('what',2.1,'Open What was sent',(737,348,813,369))
say('G5')
screen('scatterSent',1.9,'F7   /   Scatter image',(745,113,945,292))
screen('gatepic',5.1,'F7   /   Reporter panels 3 and 5',(844,126,945,298),(844,126,945,298),4.98,.42)
screen('gatefacts',4.3,'F7   /   Measurements for A4',(738,111,952,186),(739,113,952,260),2.52)
say('G6')
screen('preview',8.5,'F7   /   Preview the refit',[(0,(744,324,794,346)),(3.43,(267,181,430,350))],(164,86,462,422),1.63)
say('G7')
screen('applied',4.9,'F7   /   Apply to this well',[(0,(793,324,836,346)),(3.62,(253,217,412,372))])
screen('checked',3.7,'Review the effects on other wells',(158,68,615,98),(151,69,729,98),1.89)
say('G8')
chapter(6)
screen('split',2.3,'Check the gates of G4',(736,376,953,401))
screen('g4pic',5.75,'G4   /   Two clouds per row',(844,126,945,298),(844,126,945,298),4.98,.41)
say('D1')
answer('g4response',6.8,'G4   /   Check the first answer',(737,244,953,281),(733,103,957,309),3.46)
say('D2')
screen('pairedQ',4.46667,'Ask about the reporter rows',(737,445,953,495),(731,446,960,540),2.4)
answer('paired',8.6667,'G4   /   Count the clouds',(737,138,953,162),(733,103,957,311),4.5)
say('D3')
screen('numbers',4.9,'G4   /   A4 · IL-2 measurements',(738,111,952,186),(739,113,952,309),2.5)
say('D3a')
mode=''
screen('g4signal',4.1,'G4   /   A4 · IL-2',(441,382,566,532),(449,386,582,538),2.24)
screen('signal',4.55,'Choose a population',(169,175,598,249),(165,174,602,249),2)
say('D4')
screen('beads',4.15,'Bead count   /   B10',(862,187,891,211),(616,120,950,349),1.93)
screen('sparse',5,'B10   /   Too few beads',(444,386,953,535),(449,388,954,539),1.96)
say('D5')
chapter(7)
reel='justcurve'
screen('curves',3.1,'Find IL-5',(387,89,499,212),(386,88,499,214),1.92,.4)
screen('curve',4.4,'IL-5   /   Quantifiable range',(283,147,404,298),(164,92,763,357),1.83)
say('C1')
mode='Plot images + measurements'
screen('ceilingQ',5.2,'Ask about the upper limit',(737,445,953,495),(731,446,960,540),2.39)
answer('ceiling',7.5,'IL-5   /   Why does the range stop here?',(737,136,953,172),(733,104,957,296))
say('C2')
screen('d2',3.7,'D2   /   Check the recovery',(327,197,391,254),(163,86,533,337),1.84)
screen('curvepreview',6.8,'D2   /   Compare the fits',[(0,(742,344,797,368)),(3.95,(262,167,479,285))],(164,86,532,337),2.04)
mode=''
screen('reason',3.5,'D2   /   Record a reason',(781,277,941,334),(777,164,946,331),2.28)
screen('choices',3.45,'D2   /   Choose the affected curves',(781,235,942,288),(776,143,946,317),2.35)
say('C3 C4',8.4)
screen('review',3,'Check the proposed changes',(299,23,660,103),(290,16,670,179),2.02)
screen('expand',6.4,'Confirm and check the new range',[(0,(302,493,434,518)),(2.69,(283,141,689,298))],(164,120,763,357),1.81,.56)
say('C5')
chapter(8)
reel='outro'
screen('adjust',8.45,'Compare the same row',[(0,(240,69,398,95)),(2.05,(161,164,520,199)),(3.7,(295,72,395,94)),(4.85,(161,164,520,199))],(163,69,525,196),2.27,.415)
say('R1')
screen('wells',6.6,'Bounds and estimates',[(0,(479,72,527,94)),(1.75,(462,164,518,192)),(4.29,(255,164,311,191))],(163,96,518,191),2.48)
say('R2')
mode='Text & table facts'
reel='justresults'
screen('defineQ',3.25,'What does the dagger mean?',(737,445,953,495),(731,446,960,540),2.35)
answer('define',7.5,'Below the lower limit',(737,125,953,150),(733,104,957,226))
say('R3')
mode=''
reel='outro'
screen('plots',2.7,'Select IL-10',(724,127,838,241))
screen('groups',5.5,'Groups and dilution agreement',[(0,(160,96,615,359)),(2.33,(622,96,949,360))],(626,98,946,357),1.88)
say('R4')
mode='Text & table facts'
reel='justresults'
screen('groupQ',4.2,'Compare IL-10 by group',(737,445,953,495),(731,446,960,540),2.4)
answer('group',7.4,'IL-10   /   1:2   ·   LPS 1,320   ·   Unstimulated 8.65',(736,150,953,236),(733,105,957,261))
mode=''
reel='outro'
screen('resultplots',7,'IL-10   /   LPS and unstimulated',[(0,(160,96,615,359)),(3.35,(373,259,532,350))],(163,99,612,358),1.97)
say('R5 R6',9.8)
screen('shiftreview',2.2,'Separate test plate   /   A3',(3,196,148,253))
screen('shiftgates',3.45,'A3   /   Shifted classification peaks',(637,108,741,221),(605,86,947,266),2.08)
screen('withheld',3.95,'Identity uncertain',(161,82,614,235),(162,84,615,237),2.08)
say('R7')
screen('returntable',2.1,'Return to the demonstration plate',(741,5,800,29))
screen('export',3.5,'Workbook and tables',(296,152,661,244),(290,150,670,341),2.14)
screen('exports',4.1,'Figures   /   SVG, PDF and PNG',(296,378,662,511),(290,371,670,523),2.18)
screen('report',4.65,'Report   /   Open issues',(223,226,736,284),(207,222,755,293),1.99)
say('R8')
screen('reportdecisions',8.2,'Decision log   /   F7 and D2',[(0,(220,1,740,193)),(3.34,(222,128,737,169)),(5.7,(222,168,737,193))],(204,0,757,203),1.99)
say('R9')
chapter(9)
screen('nightResult',4.9,'A7   /   A10 · IL-10   /   748 pg/mL',[(0,(514,162,574,191)),(1.12,(764,390,954,463)),(2.68,(438,388,763,534))],(449,387,957,540),1.95)
screen('nightGates',3.65,'A7   /   A10 · IL-10',(634,115,941,139),(605,91,947,267),1.94)
say('E1')
push('E2',5.7,'Demonstration plate',kind='art')
assert [i['id'] for i in cues if i['text']]==list(spoken)
assert all(a['stop']==b['f'] for a,b in zip(cues,cues[1:]))
def actors(t):return [x for x in cues if x['f']<t.stop and x['stop']>t.f]
def who(t):return ' / '.join(k['id'] for k in actors(t))
def narration():
    return [dict(id=c['id'],chapter=c['chapter'],display=c['text'],spoken=c['spoken'],start=round(c['start'],6),duration=round(c['duration'],6)) for c in cues if c['text']]
if __name__=='__main__':
    print(len(tasks),len(spoken),at,at/30)
    for t in tasks:
        if t.kind=='screen':
            a,b,c,d,e=t.move
            if min(a,c)<24 and t.focus:print(t.src,a,c)
    for ch in chapters:
        print(ch,sum(t.n for t in tasks if t.chapter==ch)/30)
