"""Uncropped, retimed Playwright takes for reframing, without edit graphics.
Use only the photographed stops, per-keystroke patches and actual click centres.
"+" moves to the next click. A plain stop ends on the current pointer position.
At a discontinuous cut the pointer may re-enter at a different location.
"""
from film import rec, typed, arrow, circ
from pathlib import Path
import json,os,sys,math,re,subprocess as sp,concurrent.futures as futures
from PIL import Image, ImageDraw
from functools import lru_cache

rolls={
 '01_opening_plate': 'start+ path+ single+ chat+ introQ+ intro+ convertQ+ convert+ layoutQ+ layout standards+ form bottom+ accepted+ undone',
 '02_demo_gates': 'recent+ demo+ sample+ channels+ panel panel2+ sheet+ bands normal+ normalchat+ normalanswer sent identity facts displaced+ refit gatebefore+ gatesent gatepic gatefacts gateprop+ preview+ applied checked',
 '03_split_signals': 'split+ splitanswer g4response g4pic numbers g4ask+ pairedQ+ paired g4+ signal+ beads+ sparse+ sig2+ g4signal+ curves',
 '04_curves': 'curve+ curveal+ ceilingQ+ ceiling effect+ curvepreview+ d2 d2details leave reason choices+ review+ leftout',
 '05_results': 'table+ inwell+ adjusted+ wells+ dagger+ notation+ defineQ+ define means+ plots+ groups+ askgroup+ groupQ+ group resultplots+ returntable+ export+ exported exports',
 '06_night_and_report': 'night+ nightplots+ nightcurve+ nightgates+ nightsignal+ nightresult shift+ withheld+ shiftgates+ shiftreview report reportdecisions reportcurves reportgates'
}
target=rec/'uhd'
@lru_cache(None)
def slate(name):
    d=json.loads((rec/(name+'.json')).read_text())
    assert not re.search(r'/home/|/mnt/|/Users/|[A-Z]:\\\\|localhost|127\.0\.0\.1',d['text'],re.I),name
    return d
def pointer(name):return [round(2*i) for i in slate(name)['pointer']]
def timeline(k):
    src=rolls[k].split()
    if k=='04_curves':
        # Include a real follow-up when the model asks a question or first
        # answers without preparing the requested comparison.
        j=src.index('effect')
        extra=[]
        if (rec/'compareyes.png').exists():extra.append('compareyes')
        if (rec/'compareprompt.png').exists():extra.extend(['comparepromptQ+','compareprompt'])
        src[j:j]=extra
    f=0
    for j,code in enumerate(src):
        name=code.rstrip('+')
        nxt=src[j+1].rstrip('+') if code[-1]=='+' else None
        xy=pointer(name)
        dest=pointer(nxt) if nxt else xy
        dt=typed(name)
        n=round((len(dt[2])*.133+1.06 if dt else 1.4 if nxt else 1.45)*30)
        yield name,f,n,xy,dest,nxt,dt
        f+=n
def verify():
    for k in rolls:
        for name,f,n,xy,(x,y),nxt,dt in timeline(k):
            if nxt:
                hits=sorted([(w*h,s[:38] or t[:20] or str(a)[:15]) for a,t,s,b,c,w,h in slate(name)['elements'] if b<=x/2<=b+w and c<=y/2<=c+h])
                if not hits or hits[0][0]>120000:print('Check',name,nxt,x//4,y//4,hits[:1])
        print(k,f+n,'frames')
@lru_cache(10)
def cursor(phase):
    a=Image.new('RGBA',(181,181)); d=ImageDraw.Draw(a)
    circ(d,90,90,44,(255,204,62,57),(140,95,9,185),3)
    if phase: circ(d,90,90,27+phase*6,None,(229,161,8,246-phase*24),7)
    h=arrow().resize((78,90),Image.Resampling.LANCZOS)
    a.alpha_composite(h,(79,82))
    return a
def piece(path,name,n,xy,dest,nxt,dt):
    # Cache each clean still in the filter graph. Only the active text input
    # and pointer need a moving source. This avoids transferring raw UHD video.
    initial=rec/(name+('0' if dt else '')+'.png')
    cmd=['ffmpeg','-nostdin','-loglevel','error','-y','-filter_complex_threads','1',
         '-framerate','30','-i',str(initial),'-framerate','30','-i','work/pointer%d.png' if nxt else 'work/pointer0.png']
    x,y=xy;dx,dy=dest[0]-x,dest[1]-y
    start=n-23 if dt else 3
    z=f'clip((n-1-{start})/{n-8-start},0,1)'
    ease=f'({z}*{z}*(3-2*{z}))'
    pos=f"x='{x-90}+{dx}*{ease}':y='{y-90}+{dy}*{ease}-42*sin(PI*{ease})'"
    graph=f'[0:v]scale=out_color_matrix=bt709,format=yuv420p,loop=loop={n-1}:size=1[b];'
    graph+=f'[1:v]format=yuva420p,tpad=start_mode=clone:start={n-8}[ico];'
    if dt:
        directory,(a,b),times=dt
        cmd+=['-framerate','15/2','-i',str(directory/'%03d.png')]
        graph+='[2:v]scale=out_color_matrix=bt709,format=yuv420p,setpts=PTS+0.133/TB[typ];'
        graph+=f'[b][typ]overlay={a}:{b}[bg];[bg]'
    else:graph+='[b]'
    graph+=f'[ico]overlay={pos}[s]'
    temp=path.with_suffix('.part.mp4')
    cmd+=['-filter_complex',graph,'-map','[s]','-frames:v',str(n),'-an','-c:v','libx264','-preset','ultrafast','-crf','13','-threads','3','-g','60','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',str(temp)]
    sp.run(cmd,check=True)
    temp.replace(path)
def render(k):
    path=target/(k+'.mp4')
    tmp=path.with_suffix('.part.mp4')
    clips=Path('work')/'fullsize'/rec.name/k
    clips.mkdir(exist_ok=True,parents=True)
    log=['frame\tname\tframes\tclick_into'];segments=[]
    for name,f,n,xy,dest,nxt,dt in timeline(k):
        log.append(f"{f}\t{name}\t{n}\t{nxt or '-'}")
        destfile=clips/(name+'.mp4')
        if not os.environ.get('RESUME') or not destfile.exists():
            piece(destfile,name,n,xy,dest,nxt,dt)
        segments.append(f"file '{name}.mp4'\n")
    concat=clips/'order.txt'
    concat.write_text(''.join(segments))
    sp.run(['ffmpeg','-v','error','-nostdin','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy','-bsf:v','setts=pts=N*512:dts=N*512:duration=512','-movflags','+faststart',str(tmp)],check=True)
    d=json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(tmp)]))['streams']
    assert len(d)==1 and d[0]['width']==3840 and d[0]['height']==2160 and d[0]['pix_fmt']=='yuv420p' and int(d[0]['nb_frames'])==f+n and d[0]['avg_frame_rate']=='30/1',d
    tmp.replace(path)
    path.with_suffix('.tsv').write_text('\n'.join(log)+'\n')
    return k, f+n, round((f+n)/30,2)
if __name__=='__main__':
    if '--check' in sys.argv:verify()
    else:
        target.mkdir(exist_ok=True)
        for i in range(8):cursor(i).save(f'work/pointer{i}.png')
        with futures.ThreadPoolExecutor(max_workers=int(os.getenv('UHD_JOBS','2'))) as pool:
            jobs=[pool.submit(render,k) for k in (sys.argv[1:] or rolls)]
            for task in futures.as_completed(jobs):print(*task.result(),flush=True)
