"""Edit decision list. Coordinates in half-size monitor space (960 x 540).
One cue can contain multiple camera moves, cuts, pointer moves and clicks."""
import json,math,re
from pathlib import Path
from collections import OrderedDict
from dataclasses import dataclass
fps=30
cues=[]
chapters=OrderedDict()
@dataclass
class View:
    src:str
    focus:tuple
    box:tuple=None
    end:tuple=None
    to:tuple=None
    click:bool=False
    part:float=1.
    start:tuple=None
    side:tuple=None
def S(src,focus,box=None,end=None,to=None,click=False,part=1.,start=None,side=None):
    return View(src,focus,box,end,to,click,part,start,side)
def chapter(name,kicker,color,card=True):
    global chapterName
    chapterName=name
    chapters[name]=dict(kicker=kicker,color=color,num=len(chapters))
    if card: cue('card'+str(len(chapters)-1),'','Chapter title',length=2.4)
def cue(i,s,what,*views,length=None):
    assert i not in (x['id'] for x in cues)
    n=round(30*(length if length else max(3.,len(s.split())*.393+.24)))
    f=cues[-1]['stop'] if cues else 0
    c=dict(id=i,chapter=chapterName,text=s,what=what,start=f/30,duration=n/30,f=f,n=n,stop=f+n,views=views)
    cues.append(c)
def write():
    from directions import actions
    def stamp(f):
        m,s=divmod(f/30,60)
        return f'{int(m):02d}:{s:05.2f}'
    segments=[]
    md=['# LegendPlex Analyzer','', '## From beads to concentrations', '', 'Review cut for a research audience. All plates are simulated. Read the quoted lines only. The short chapter cards are silent. The spoken master is `narration.json`.','']
    shots=['# First cut · shot list','','Times are minutes and seconds. Source names refer to the lossless takes in `recordings/` or the generated animation cues.','','| In | Out | Voice ID | Picture | Take |','|---|---|---|---|---|']
    for ch in chapters:
        group=[c for c in cues if c['chapter']==ch]
        a,b=group[0]['f'],group[-1]['stop']
        md+=['## '+stamp(a)+'  '+('Cold open' if ch=='LegendPlex Analyzer' else ch),'']
        print(f'{stamp(a)}  {stamp(b-a)}  {ch}')
        for c in group:
            if c['text']:
                segments.append({k:(round(c[k],6) if type(c[k])==float else c[k]) for k in ('id','chapter','text','start','duration')})
                notes=' · '.join(dict.fromkeys(description(c,j,v) for j,v in enumerate(c['views']))) or c['what']
                md.extend(['**'+stamp(c['f'])+'  ·  '+c['id']+'**  '+notes,'','> '+c['text'],''])
            for j,(start,stop,view) in enumerate(parts(c)):
                src=view.src if view else ('Title' if not c['text'] else 'Motion graphics')
                target=description(c,j,view) if view else (c['what'] if c['text'] else ch+' · '+chapters[ch]['kicker'])
                if view and view.side:src=view.side[0]+' + '+src
                shots.append(f"| {stamp(start)} | {stamp(stop)} | {c['id'] if c['text'] else '—'} | {target} | {src} |")
    print('Total',stamp(b),b,'frames,',len(segments),'segments,',sum(len(c['text'].split()) for c in segments),'words')
    Path('narration.json').write_text(json.dumps(segments,ensure_ascii=False,indent=2)+'\n')
    Path('script.md').write_text('\n'.join(md))
    Path('shotlist.md').write_text('\n'.join(shots)+'\n')
def description(c,j,v):
    from directions import actions,details
    if c['id'] in details:
        assert len(details[c['id']])==len(c['views'])
        return details[c['id']][j]
    return actions[v.src]
def parts(c):
    if not c['views']:return [(c['f'],c['stop'],None)]
    tot=sum(v.part for v in c['views']);acc=0;out=[];start=c['f']
    for v in c['views']:
        acc+=v.part
        stop=c['f']+round(c['n']*acc/tot)
        out.append((start,stop,v));start=stop
    return out
blue='#7dadff';red='#ff7785';gold='#ffb547';teal='#2ee6cc';purple='#ba9cff';ice='#9fd0ff'
chapter('LegendPlex Analyzer','From beads to concentrations',teal,False)
# OPEN
cue("O1","Can you trust a concentration when the gate misses the beads?","Follow the evidence",S("displaced",(335,270,512),end=(344,259,405)),S("sheet",(597,398,531),end=(597,401,390)),S("displaced",(324,262,488),end=(346,265,402)),length=5.3)
cue("O2","Follow the signal through LegendPlex Analyzer, and see how you can put the Assistant to work.","From gates to results",S("preview",(333,266,510)),S("applied",(330,293,485)),S("nightsignal",(366,283,547)),S("nightcurve",(509,219,677)),S("night",(728,438,507)),S("gateprop",(741,274,443),(737,238,216,82),part=1.62),length=7.4)
chapter('The assay','How a bead carries two signals',red)
cue('A1','Imagine holding a whole panel of protein measurements in a single well. How do you tell them apart?','Mixed capture beads drift into two rows.')
cue('A2','Start with size. Here you have small beads and large beads, each with different levels of red classification dye.','Two size classes and a gradient of internal dye.')
cue('A3','Together, size and brightness give you a bead code. Your kit tells you which analyte goes with that code.','Isolate a single identity. The kit maps the code to the analyte.')
cue('A4','Look closer. Each bead population carries a capture antibody for its own target. Watch the analyte bind.','A magnified bead surface with capture antibodies and binding analyte.')
cue('A5','A biotinylated detection antibody binds a second site on the captured analyte. Now you have a sandwich.','Detection antibodies land on occupied sites. Identify the biotin tag.')
cue('A6','Streptavidin coupled to phycoerythrin binds the biotin. The more analyte you capture, the brighter the reporter signal.','Streptavidin–PE attaches to the tags. Compare reporter brightness.')
cue('A7','As each bead passes through the cytometer, you use forward and side scatter to separate the size classes.','Bead transit across the beam. Scatter separates A and B.')
cue('A8','Within each size, the classification dye gives you identity. The reporter tells you how much analyte that bead bound.','Classification peaks and reporter readings build alongside scatter.')
chapter('The statistics','How a signal becomes a concentration',teal)
cue('B1','Take the beads of one identity in one well. Line them up by reporter brightness, and a distribution takes shape.','A cloud from a single classification band becomes a dot histogram.')
cue('B2','For a compact population like this, you normally use the median of the main group. Half the readings sit on either side.','Trace the median through the ordered reporter readings.')
cue('B3','To turn that signal into a concentration, you need standards from this plate. Each standard well contributes its own point.','Known concentrations along the horizontal log axis. Paired standard wells rise into place.')
cue('B4','Fit a four parameter logistic curve. On a logarithmic concentration axis, you can see its symmetric rise between the plateaus.','Draw the four-parameter logistic fit with linear signal axis.')
cue('B5','A five parameter curve can bend asymmetrically. With enough levels, an eff test helps the program choose between the fits.','Overlay the five-parameter logistic alternative.')
cue('B6','Now bring back your sample. Trace its signal across to the fitted curve, then drop straight down to read the concentration.','Inverse prediction from sample signal to in-well concentration.')
cue('B7','How low can you go? The estimated limit of detection tells you when a signal can be distinguished from blank noise.','Estimated detection threshold near the blank.')
cue('B8','Quantification asks more. Standard recovery and predicted precision help set the lower and upper limits of the range you see in teal.','The quantifiable interval aligns with passing standard levels.')
cue('B9','Finally, multiply the concentration in the well by your dilution factor. That gives you the estimate for the original sample.','Animate the dilution correction on an illustrative sample.')
chapter('Opening a plate','Start with the cytometer files',ice)
cue('S1','You can run LegendPlex Analyzer in your browser, on your computer. Everything you see here uses simulated plates.','Start page · the path through the analysis',
    S('start',(439,178,898),(28,54,462,104),end=(340,158,720)),
    S('start',(492,249,949),(35,168,887,148),to=(682,251)))
cue('S2','Put the files for one plate in a folder, with one file per well. You can drop them here, or enter the path.','Opening an FCS folder',
    S('start',(242,426,552),(41,441,317,87),to=(204,496),part=.37),
    S('path',(210,424,449),(43,401,315,34),to=(322,416),click=True,part=.63))
cue('S3','Open the files. Here the program finds a single classification peak. That fits a kit for one analyte.','What the files show',
    S('single',(321,112,687),(8,39,640,39),end=(330,88,670),to=(237,85)))
chapter('Plate','Build a plate by conversation',blue)
cue('P1','Your map is still empty. You could import a layout, or you can switch on the optional Assistant.','Plate map  /  Assistant',
    S('single',(265,195,614),(28,120,271,173),to=(192,169),part=.35),
    S('single',(774,318,416),(813,333,86,23),to=(871,342),part=.29),
    S('single',(780,76,405),(886,6,69,24),to=(920,18),click=True,part=.36))
cue('P2','Check the badge. This model runs locally. On Plate, you send text, including sample labels. Keep personal details out of chat.','Assistant  /  Where your data go',
    S('chat',(774,91,455),(780,41,83,22),end=(782,86,419),to=(846,64)),
    S('chat',(757,456,424),(734,500,221,37),to=(830,493)),length=9.266666666666667)
cue('P3','Tell it what kit you used. Watch what happens when you type that you only measured interleukin six.','Assistant  /  Identify the kit',
    S('introQ',(746,450,438),(736,446,185,52),to=(937,459),click=True,part=.55),
    S('intro',(742,180,440),(735,102,219,119),to=(798,149),part=.45))
cue('P4','The files can’t tell you a bead code from a lone peak. You need that assignment from your kit.','Assistant  /  Missing information',
    S('intro',(242,137,527),(87,133,260,18),end=(202,138,423),to=(192,153)),
    S('intro',(491,132,442),(453,108,164,19),to=(532,125)))
cue('P5','Give the top standard in nanograms per milliliter. Ask for picograms per milliliter in the panel.','Assistant  /  Different units',
    S('convertQ',(739,448,454),(736,445,185,53),to=(937,459),click=True))
cue('P6','Look at the conversion. Ten nanograms per milliliter becomes ten thousand picograms per milliliter. The draft still lacks a code.','10 ng/mL  =  10,000 pg/mL',
    S('convert',(730,159,467),(736,121,217,27),end=(746,158,416),to=(835,151),part=.5),
    S('convert',(242,150,473),(86,134,171,30),end=(212,147,406),to=(203,164),part=.5),length=7.7)
cue('P7','Make the link explicit. Interleukin six is on bead bee four. Describe your duplicate standards and put the blank in row A.','Assistant  /  Connect bead, analyte and wells',
    S('layoutQ',(737,451,454),(736,446,185,51),to=(937,459),click=True,part=.77),
    S('layout',(201,365,459),(30,253,71,222),to=(79,285),part=.23))
cue('P8','Check the blue fields against your lot certificate. The tags tell you which values came from you and which came from the files.','Sources  /  You said  ·  From the files',
    S('bottom',(653,352,473),(462,285,251,114),end=(652,351,421),to=(539,384),part=.46),
    S('full',(570,135,458),(449,108,227,18),to=(548,124),part=.24),
    S('full',(206,184,429),(123,189,110,20),to=(202,206),part=.30))
cue('P9','See “Please check”? The matrix and sample dilutions still need your attention. You can inspect each replacement before you commit.','Please check  /  Sample details',
    S('full',(735,319,453),(736,267,218,124),to=(808,318)),
    S('full',(294,166,529),(85,135,381,53),to=(168,145)))
cue('P10','Try Accept all. That saves the panel, standard layout and sample assignments together. Notice the warning about missing dilution factors.','Accept all  /  A single revision',
    S('full',(545,126,423),(544,81,64,30),to=(576,96),click=True,part=.25),
    S('accepted',(345,117,714),(10,37,633,31),end=(322,110,656),to=(351,66),part=.75))
cue('P11','One Undo takes the whole set back. Watch the analyte and top standard clear.','Undo  /  Back to the starting point',
    S('accepted',(675,97,420),(650,71,44,28),to=(672,84),click=True,part=.36),
    S('undone',(567,303,529),(464,258,249,87),to=(583,328),part=.64),length=5.733333333333333)
cue('P12','Here’s where you can resume a saved session. Now open the demonstration plate for a complete map.','Demonstration plate  /  Simulated data',
    S('recent',(696,401,532),(641,338,288,87),to=(814,386),part=.4),
    S('recent',(480,392,489),(390,419,177,33),to=(478,435),click=True,part=.28),
    S('demo',(343,290,820),to=(155,130),part=.32))
cue('P13','Find your standards in blue. Pick a sample to see its group and dilution, or calculate a dilution from volumes.','Wells  /  Standards and samples',
    S('demo',(244,191,520),(137,109,56,54),end=(242,191,485),to=(165,137),click=True,part=.26),
    S('sample',(758,187,439),(692,122,250,136),to=(876,232),part=.41),
    S('sample',(758,385,443),(693,328,252,119),to=(820,392),part=.33))
cue('P14','Under Channels, check which detector reads the classification dye and which reads the reporter. Each choice comes with an explanation.','Channels  /  Classification and reporter',
    S('sample',(762,105,429),(728,92,48,23),to=(751,104),click=True,part=.21),
    S('channels',(732,329,463),(692,276,250,155),end=(747,351,429),to=(802,397),part=.79))
cue('P15','In Panel, compare the peaks with the library, or build a mix. Match every bead to its analyte and lot specific top standard.','Panel  /  From bead code to analyte',
    S('panel',(752,186,450),(694,120,247,144),to=(890,253),part=.49),
    S('panel2',(727,223,476),(691,120,251,158),end=(740,219,440),to=(882,220),part=.51))
chapter('Gates','When the ovals miss the beads',red)
cue('G1','On Gates, scan the wells on shared axes. Switch from scatter to classification to compare the peaks across your plate.','Contact sheet  /  Shared axes',
    S('sheet',(558,317,891),end=(541,301,864),to=(568,232),part=.29),
    S('sheet',(366,99,538),(282,64,70,24),to=(315,77),click=True,part=.25),
    S('bands',(382,155,602),(279,64,74,26),end=(355,155,495),to=(309,166),part=.46))
cue('G2','Back on scatter, open well ay three. Both dark cores sit inside their ovals. Each red band picks out one identity.','A3  /  Scatter and classification',
    S('sheet',(344,158,506),(300,131,70,55),to=(335,158),click=True,part=.26),
    S('normal',(341,309,446),(296,231,112,154),to=(381,277),part=.35),
    S('normal',(725,180,470),(634,118,306,118),to=(663,160),part=.39))
cue('G3','Ask the Assistant to check these gates. It sees the dense cores inside the ovals and recommends no change.','Assistant  /  A3 passes visual review',
    S('normalchat',(746,383,436),(736,377,218,27),to=(845,390),click=True,part=.31),
    S('normalanswer',(748,184,462),(736,104,219,155),end=(759,185,407),to=(787,258),part=.69))
cue('G4','Now check well eff seven. Can you spot the difference? Both clusters sit above and to the right of their gates.','F7  /  Displaced clusters',
    S('displaced',(261,144,571),(69,114,17,16),to=(77,122),part=.22),
    S('displaced',(330,267,531),(283,189,132,149),end=(341,261,424),to=(367,235),part=.55),
    S('displaced',(749,384,444),(736,377,218,27),to=(845,390),click=True,part=.23))
cue('G5','The Assistant spots the displacement too. Open What was sent to see the evidence behind this review.','Assistant  /  Inspect the request',
    S('refit',(744,177,445),(735,120,218,76),end=(750,181,425),to=(794,200),part=.58),
    S('gatebefore',(745,305,445),(738,345,74,25),to=(773,358),click=True,part=.42))
cue('G6','You send the scatter plot, classification and reporter plots, instructions and measurements. Your raw files stay out of the request.','What was sent  /  Pictures and measurements',
    S('gatesent',(729,276,508),(739,190,212,180),to=(819,282),part=.39),
    S('gatepic',(730,220,511),(739,121,211,194),to=(827,247),part=.29),
    S('gatefacts',(740,206,440),(738,122,213,22),part=.32))
cue('G7','Here’s its proposal. Preview the refit. Look for the dashed outlines around the clusters. Your current gates are still in place.','F7  /  Preview the proposed ovals',
    S('gateprop',(755,280,419),(737,238,216,82),to=(769,305),click=True,part=.36),
    S('preview',(342,264,489),(282,188,137,151),end=(345,262,409),to=(388,245),part=.64))
cue('G8','Choose Apply. The program fits the gates to this well, rechecks identities, and shows you which other results changed.','Apply  /  Review the effect',
    S('preview',(745,278,440),(793,295,44,21),to=(814,305),click=True,part=.23),
    S('applied',(331,290,456),(272,218,113,158),to=(341,271),part=.39),
    S('checked',(435,106,624),(156,70,560,28),to=(637,83),part=.38))
# Selected exchange close-ups have an adjoining view of the relevant well or field.
def pair(cue_id,idx,src,x,y,width):
    v=next(c for c in cues if c['id']==cue_id)['views'][idx]
    v.side=(src,x,y,width)
    v.focus=(960-v.focus[2]/2,v.focus[1],v.focus[2])
    if v.end:v.end=(960-v.end[2]/2,v.end[1],v.end[2])
pair('P2',1,'chat',267,243,366)
pair('P3',0,'chat',229,199,313)
pair('P3',1,'intro',175,330,279)
pair('P5',0,'convertQ',174,332,271)
pair('P6',0,'convert',586,408,281)
pair('P7',0,'layoutQ',591,410,294)
pair('G3',0,'normalchat',319,287,202)
pair('G3',1,'normalanswer',319,287,202)
pair('G4',2,'displaced',345,264,221)
pair('G5',0,'refit',345,264,222)
pair('G5',1,'gateprop',345,264,222)
pair('G6',0,'refit',345,264,237)
pair('G6',1,'refit',598,173,267)
pair('G6',2,'refit',311,246,347)
pair('G7',0,'gateprop',345,264,218)
pair('G8',0,'preview',345,264,214)
chapter('Signals','A split the model missed',gold)
cue('D1','Try the same visual check on gee four. Look at the reporter plots. You can see paired clouds along each row.','G4  /  Two reporter populations',
    S('split',(507,157,644),(280,98,35,26),to=(298,111),part=.19),
    S('split',(748,386,451),(736,377,218,27),to=(845,390),click=True,part=.27),
    S('g4pic',(739,222,495),(843,131,100,170),to=(895,193),part=.54))
cue('D2','This time the model misses the split. It says each row has just one cloud.','Assistant  /  Check the first answer',
    S('g4response',(737,219,459),(736,229,218,40),to=(854,271)))
cue('D3','Ask specifically how many clouds it sees per row. Now it reports two. Check that against the measurements.','Assistant  /  A focused follow-up',
    S('pairedQ',(744,439,450),(736,445,185,51),to=(937,459),click=True,part=.63),
    S('paired',(733,192,467),(736,105,218,83),to=(809,190),part=.37))
cue('D3a','Here are the well measurements that accompany those pictures.','G4  /  What was sent   ·   Bead B9',S('numbers',(737,282,450),(737,229,216,126)))
cue('D4','On Signals, the reporter trace has two peaks. You can keep the main population, choose a group, or include all beads.','G4  /  Choose the population',
    S('g4signal',(471,453,419),(445,389,122,144),to=(500,489),part=.39),
    S('signal',(369,221,514),(170,175,429,73),end=(346,215,469),to=(425,209),part=.61))
cue('D5','Switch the heat map to bead counts. In bee ten, the signal is visible, but too few beads contributed for a concentration.','B10  /  Too few beads',
    S('signal',(736,214,452),(702,128,38,23),to=(721,139),click=True,part=.22),
    S('beads',(743,217,438),(861,187,29,23),to=(875,198),click=True,part=.29),
    S('sparse',(687,451,577),(441,384,508,150),to=(884,448),part=.49))
pair('D1',1,'split',321,290,238)
pair('D1',2,'g4',777,203,358)
pair('D2',0,'g4',775,200,366)
pair('D3',0,'g4',775,200,366)
pair('D3',1,'g4',775,200,366)
pair('D3a',0,'g4',774,298,369)
pair('O2',5,'displaced',345,264,218)
chapter('Curves','One standard changes the range',purple)
cue('C1','Open Curves. Each analyte has its own calibration. Look at that narrow teal strip for interleukin five.','IL-5  /  A narrow quantifiable range',
    S('curves',(536,204,851),end=(497,208,702),to=(416,170),part=.39),
    S('curves',(448,179,450),(386,118,113,110),to=(441,172),click=True,part=.29),
    S('curve',(363,228,494),(288,173,111,132),to=(383,189),part=.32))
cue('C2','Ask why the upper limit of quantification is so low. The Assistant points to standard well dee two.','Assistant  /  Explain the upper limit',
    S('ceilingQ',(745,447,439),(736,445,185,51),to=(937,459),click=True,part=.65),
    S('ceiling',(738,158,464),(736,105,218,107),to=(803,216),part=.35))
cue('C3','That point sits well above the curve. Its recovery breaks the run of passing standards. Preview the fit without it.','D2  /  Compare the fits',
    S('ceiling',(325,238,410),(340,221,41,33),to=(370,245),part=.35),
    S('effect',(733,313,445),(738,259,215,87),to=(769,328),click=True,part=.28),
    S('curvepreview',(325,247,439),(260,210,209,104),to=(364,264),part=.37))
cue('C4','The dashed line shows the alternative. You decide whether to exclude the well. Record your reason and choose which curves it affects.','D2  /  Scope and reason',
    S('d2',(442,251,501),(365,193,248,91),to=(549,232),part=.30),
    S('reason',(734,275,449),(778,193,167,107),to=(882,265),part=.27),
    S('choices',(750,244,458),(781,176,162,140),to=(850,302),click=True,part=.43))
cue('C5','Here the simulated error affects every analyte. Review the changes, confirm, and watch the range expand.','D2  /  Before and after',
    S('review',(479,115,456),(298,23,364,127),to=(586,137),part=.38),
    S('review',(480,441,466),(299,492,136,26),to=(367,505),click=True,part=.23),
    S('leftout',(465,218,457),(281,142,399,157),to=(651,168),part=.39))
pair('C2',0,'curve',353,230,269)
pair('C2',1,'d2',432,246,278)
pair('C3',1,'d2',432,246,278)
chapter('Results and export','What can you report?',teal)
cue('R1','On Results, compare the concentration in the well with the value adjusted for dilution. Watch the same row change.','Concentrations  /  Change the basis',
    S('table',(384,134,517),(240,100,59,24),to=(271,112),click=True,part=.23),
    S('inwell',(348,183,446),(162,192,355,32),to=(345,113),click=True,part=.38),
    S('adjusted',(348,183,446),(162,192,355,32),to=(397,212),part=.39))
cue('R2','Switch from replicate means to individual wells. A greater than sign gives you a bound. What about that dagger?','Reading the table  /  Bounds and marks',
    S('adjusted',(409,145,430),(401,99,125,25),to=(504,112),click=True,part=.34),
    S('wells',(475,173,415),(470,192,51,27),to=(482,214),part=.30),
    S('wells',(321,173,411),(252,192,57,28),to=(280,206),click=True,part=.36))
cue('R3','Ask the Assistant. The analyte was detected, but the estimate falls below the lower limit of quantification.','Assistant  /  What does † mean?',
    S('defineQ',(742,442,440),(736,445,185,51),to=(937,459),click=True,part=.44),
    S('define',(730,176,433),(736,106,218,119),to=(851,229),part=.56))
cue('R4','Open Plots and pick interleukin ten. You can compare groups and check whether different dilutions agree after adjustment.','IL-10  /  Groups and dilution agreement',
    S('plots',(717,213,497),(724,155,113,100),to=(780,205),click=True,part=.25),
    S('groups',(383,245,555),(174,132,422,217),to=(449,317),part=.40),
    S('groups',(728,247,538),(618,124,330,234),to=(810,244),part=.35))
cue('R5','Ask it to compare the stimulated and unstimulated groups. Read each dilution separately. Which samples actually contribute to the medians?','Assistant  /  LPS and Unstimulated',
    S('groupQ',(740,446,444),(736,445,185,51),to=(937,459),click=True,part=.53),
    S('group',(740,188,457),(736,105,218,158),to=(822,266),part=.47))
cue('R6','Only quantifiable samples count here. The stimulated group reads higher. Notice how many unstimulated results fall below the quantifiable range.','1:2 medians   /   LPS  1,320   ·   Unstimulated  8.65 pg/mL',
    S('group',(735,186,465),(736,125,218,131),part=.54),
    S('groups',(387,242,555),(370,278,147,67),to=(467,311),part=.46))
cue('R7','On a separate test plate, a shift in classification makes bead identity uncertain. The program withholds those concentrations and tells you why.','Dye shift  /  Identity uncertain',
    S('shiftreview',(183,228,416),(4,196,145,60),to=(74,229),part=.27),
    S('shiftgates',(724,180,455),(633,119,307,103),to=(874,179),part=.32),
    S('withheld',(381,159,507),(161,84,450,125),to=(417,201),part=.41))
cue('R8','Back on the demonstration plate, choose Export. Download the workbook, tables or figures. The report keeps open issues visible.','Export  /  Data, figures and report',
    S('returntable',(735,92,450),(742,5,60,26),to=(772,18),click=True,part=.25),
    S('export',(480,208,451),(299,152,362,97),to=(630,175),click=True,part=.25),
    S('exports',(480,434,451),(297,380,365,129),to=(616,418),part=.2),
    S('report',(479,250,585),(221,224,518,65),to=(466,281),part=.3))
cue('R9','Read the decision log. You can see the gate change you accepted and the reason you left out a standard.','Report  /  Decision log',
    S('reportdecisions',(479,105,573),(220,125,518,68),end=(477,104,541),part=.23),
    S('reportdecisions',(539,142,437),(361,127,375,42),end=(540,145,406),part=.40),
    S('reportdecisions',(466,156,399),(361,169,260,23),end=(483,158,361),part=.37))
pair('R3',0,'notation',270,213,218)
pair('R3',1,'notation',270,213,218)
pair('R5',0,'groups',364,251,412)
pair('R5',1,'groups',364,251,412)
pair('R6',0,'groups',364,251,412)
chapter('Closing','From beads to concentrations',teal,False)
cue('E1','Pick a result and follow it back. There’s your curve, your signal, and the beads behind the number.','Chain of evidence',
    S('night',(755,437,428),(765,388,184,78),to=(903,453),part=.26),
    S('night',(590,443,493),(433,385,329,147),end=(541,448,464),to=(544,481),part=.43),
    S('nightgates',(349,319,516),end=(326,329,404),part=.31))
cue('E2','Try it yourself with the demonstration plate in LegendPlex Analyzer.','For research use',length=5.3)
if __name__=='__main__':write()
