from art import *
import sys
fn=assay if sys.argv[1]=='A' else stats
thumb=Image.new('RGB',(1440,3*270))
for j in range(8 if sys.argv[1]=='A' else 9):
    im=fn(j+1,.84)
    thumb.paste(im.resize((480,270),Image.Resampling.LANCZOS),(j%3*480,j//3*270))
thumb.save('work/'+sys.argv[1]+'.jpg',quality=95)
