"""The only new pictures are before the first chapter. All exposures come from v5."""
from functools import lru_cache
from PIL import Image, ImageDraw

from art import field, step, txt, textwidth, line, white, muted, chapters
from cards5 import title_lines, emblem, lattice, teal
from edit5 import Shot, specification
from film5 import background, camera, header, meta, B

CH = 'LegendPlex Analyzer'
SPEC = specification()
RULE_END = 111
FADES = [(0,63),(75,102),(126,156),(180,210)]

def title(f):
    # Keep the old full-colour tile, type, final positions and well pattern.
    t = f/30
    im, d = field(.7*t, '#143059')
    lattice(d, t)

    def fade(box, draw, indices):
        a = step(f, *indices)
        if a == 0: return
        before = im.crop(box) if a < 1 else None
        draw()
        if before is not None:
            im.paste(Image.blend(before, im.crop(box), a), box)

    fade((90,180,600,900), lambda: emblem(im,347,540,478), FADES[0])
    x = 664
    fade((636,278,1260,405), lambda: txt(d,x,344,title_lines[0],84,teal,600), FADES[1])
    if f > 84:
        length = round(224*step(f,84,RULE_END))
        line(d,[(x+4,422),(x+4+length,422)],teal,5,True)
    size = 68
    while textwidth(title_lines[1],size,600)>1150: size -= 1
    fade((636,462,1860,594),lambda: txt(d,x,528,title_lines[1],size,white,600), FADES[2])
    fade((636,598,1840,713),lambda: txt(d,x,642,title_lines[2],53,muted,400), FADES[3])
    return im

# In the original edit the first cue starts on a locator, the second on the
# proposal. Keep the F7 selection, gate close-up, proposal and preview on voice.
SHOTS = [
    (321,'start','Start page'),
    (372,'demo','Demonstration plate   /   Plate map'),
    (414,'coldSheet',None),
    (435,'coldMiss',None),
    (484,'coldProp',None),
    (574,'coldSnap',None),
    (642,'coldCurve',None),
    (693,'coldProp',None),
]
END = 763

@lru_cache(None)
def exposure(key, n):
    return Shot(key,'Intro',CH,0,n,voiced=True,**SPEC[key])

def views():
    yield from (title(f) for f in range(SHOTS[0][0]))
    for (start,key,label), stop in zip(SHOTS,[s[0] for s in SHOTS[1:]]+[END]):
        n = stop-start
        t = exposure(key, n)
        fixed = None
        if key in ('start','demo'):
            # No pointer, zoom, or hover on the two lead-in views. F7 is
            # already selected in the photographed demonstration plate.
            name = meta(t.file('.time.json'))['frames'][0][1]
            fixed = background(t.folder/'live'/name)
        elif key == 'coldMiss':
            # Cut directly from the outlined well to the same enlarged scatter.
            fixed = camera(exposure(key,89),62)
        elif start == 693:
            # Return to the settled, unclicked proposal from the same take.
            fixed = camera(exposure(key,90),60)
        for i in range(n):
            im = fixed.copy() if fixed is not None else camera(t,i)
            im.paste(header(CH,label or t.label,t.mode))
            d = ImageDraw.Draw(im)
            d.rectangle((0,B,1919,1079),fill='#22324f')
            width = round(1920*(start+i+1-SHOTS[0][0])/(END-SHOTS[0][0]))
            d.rectangle((0,B,width-1,1079),fill=chapters[CH]['color'])
            yield im
