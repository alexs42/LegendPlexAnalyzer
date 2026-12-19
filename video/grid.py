from PIL import Image,ImageDraw
from pathlib import Path
import sys
import score
def grid(group,iw,cols,rows,prefix):
    ih=iw*9//16
    work=Path('work')
    for i in range(0,len(group),cols*rows):
        m=Image.new('RGB',(iw*cols,(ih+22)*rows),'#161c2a')
        d=ImageDraw.Draw(m)
        for j,f in enumerate(group[i:i+cols*rows]):
            with Image.open(f) as im:
                x,y=j%cols*iw,j//cols*(ih+22)
                m.paste(im.resize((iw,ih),Image.Resampling.LANCZOS),(x,y))
                d.text((x+8,y+ih+2),f.stem,fill='white')
        m.save(work/(prefix+str(i//(rows*cols))+'.jpg'),quality=94,subsampling=0)
if __name__=='__main__':
    if sys.argv[1]=='proof':grid([Path(f"work/{c['id']}-{i}.jpg") for c in score.cues for i,a in enumerate(score.parts(c)) if Path(f"work/{c['id']}-{i}.jpg").exists() and c['id'][0] in sys.argv[2]],368,4,4,'samples')
    else:grid(sorted(Path('REVIEW_FRAMES').glob('*.jpg')),384,4,5,'check')
