"""Second-cut animation cues. Use the original bead geometry and binding sequence."""
from art import *
def plates(im,d,n,u):
    # A small multiplex example. Codes + kit example use the application's demonstration design.
    t=n-1+u
    z=step(t,.43,1.23)
    select=step(t,2.06,2.49)
    if n==1:head(d,'A multiplex bead assay','Different targets share the same well')
    if n==2:head(d,'Two size classes','Each row carries increasing amounts of classification dye')
    if n==3:head(d,'Read the bead code','Example from the simulated demonstration panel')
    rows=['A4 A5 A6 A7'.split(),'B2 B3 B4 B5'.split()]
    initial=[(382,437),(822,686),(1282,462),(1663,679),
             (368,724),(718,400),(1136,697),(1577,390)]
    rng=random.Random(41)
    for j in range(8):
        i=j%4;k=j//4
        a,b=initial[j]
        theta=rng.random()*6.28
        cx,cy=513+i*333,400+k*290
        # The two switching pairs follow opposite arcs to keep all eight
        # beads distinct even while they are moving into the size rows.
        arc=102*(1-2*k)*sin(z*pi) if i%2 else 0
        x=mix(a+32*sin(theta+t*3.8),cx,z)+arc
        y=mix(b+42*cos(theta+t*4.3),cy,z)
        r=(65+39*k)*(.7+.3*step(t,-.1,.39))
        if j!=0:
            away=step(t,2.03,2.32)
            x+=152*away
            r*=1-away
        else:
            x=mix(x,463,select);y=mix(y,556,select);r=mix(r,193,select)
        y+=sin(t*5+theta)*mix(13,3,z)
        if r>3:movebead(im,x,y,r,i)
        if t>1.33 and t<2.1:
            txt(d,x,cy+102+k*38,rows[k][i],33,blend('#112545',white,step(t,1.35,1.63)*(1-step(t,2,2.1))),600,'mm')
    if z>.55 and t<2.12:
        for k,label in enumerate(['A   Small','B   Large']):
            y=400+k*290
            txt(d,104,y,label,48,blend(night,white,step(z,.55,1)*(1-step(t,2,2.12))),600)
        line(d,[(505,299),(505+1000*step(t,1,1.62),299)],blend(night,red,step(t,1,1.45)*(1-step(t,2,2.12))),3)
        if 1<t<2.12:
            q=step(t,1.16,1.46)*(1-step(t,2,2.12))
            hue=blend('#132949',red,q)
            txt(d,1534,295,'APC intensity',33,hue,600)
            line(d,[(1758,297),(1812,297)],hue,4)
            line(d,[(1798,284),(1812,297),(1798,310)],hue,4)
    if t>2.31:
        col=blend('#112442',white,step(t,2.32,2.51))
        circ(d,463,556,220,None,blend('#14284a',red,select),3)
        line(d,[(687,556),(715+133*select,556)],blend('#122447',slate,select),3)
        circ(d,715+133*select,556,7,blend('#122447',slate,select))
        txt(d,896,417,'A4',100,col,700)
        txt(d,899,517,'A  /  Small bead',44,col,500)
        txt(d,899,579,'4  /  Dye level',44,col,500)
        if t>2.55:
            a=step(t,2.55,2.73)
            line(d,[(899,645),(1550,645)],blend('#142645',slate,a),2)
            txt(d,899,714,'In this kit',39,blend('#142442',muted,a),500)
            txt(d,1160,717,'IL-2',70,blend('#142442',red,a),700)
def comparison(im,d,u):
    # Same identity and reporter chemistry. The number of occupied sites changes.
    head(d,'Reporter brightness','Streptavidin–PE binds the biotin tags on the detection antibodies')
    for i in range(2):
        cx=520+884*i;cy=540
        q=step(u,.02,.24)
        if not q:continue
        q2=step(u,.19,.60)
        if i:flare(im,cx,cy,373,gold,int(85*q2))
        movebead(im,cx,cy,114*q,1)
        for j in range(12):
            ang=j*pi/6-pi/2
            def at(r,a=0):return cx+cos(ang+a)*r*q,cy+sin(ang+a)*r*q
            for r,w,col in [(108,9,slate),(191,8,purple)]:
                if r>109 and j not in ([0,7] if not i else [0,1,2,3,4,6,7,8,9,11]):continue
                b=r+20 if r==108 else r-16
                t=r+37 if r==108 else r-30
                line(d,[at(r),at(b)],col,w,True)
                line(d,[at(t,-.065),at(b),at(t,.065)],col,w,True)
                if r==108:continue
                circ(d,*at(153,.047),12*q,teal)
                circ(d,*at(198),6*q,white)
                k=step(u,.20+.018*j,.46+.018*j)
                if k:
                    R=211+(1-k)*59
                    circ(d,*at(R),11*k,'#ec8c47',gold,2)
                    px,py=at(R+23)
                    flare(im,px,py,68,gold,int(k*178))
                    circ(d,px,py,16*k,gold,'#ffe6a7',3)
        txt(d,cx,843,'High analyte' if i else 'Low analyte',46,white,600,'mm')
    line(d,[(960,316),(960,815)],grid,3)

def transit(im,d,n,u):
    t=n-7+u
    head(d,'Flow cytometry','Each passing bead contributes one event')
    # Two schematic paths, labelled only by the channels in the user guide.
    for y in (383,628):
        line(d,[(78,y),(690,y)],'#4f6e92',3)
        for j in range(6):
            x=(j*100+t*254)%580+86
            line(d,[(x,y+(-15 if y==628 else 15)),(x+28,y+(-15 if y==628 else 15))],slate,2)
    stream=im.crop((78,388,682,621))
    for j in range(-3,20):
        x=294+186*(t*7.3-j);r=39+19*(j%2)
        if -5<x<770:
            y=116+sin(j*9)*10
            movebead(stream,x-78,y,r,(j//2)%4)
            shine=exp(-((x-294)/46)**2)
            for a in range(5):
                X=x-78+(r+1)*cos(a*1.257);Y=y+(r+1)*sin(a*1.257)
                flare(stream,X,Y,38,gold,int(42+186*shine))
                circ(ImageDraw.Draw(stream),X,Y,4+5*shine,gold)
    im.paste(stream,(78,388),channel_mask())
    for x,col in ((294,'#70cfff'),(485,'#ff4763')):
        for j in range(18,0,-1):
            line(d,[(x,333),(x,682)],blend('#112445',col,exp(-j*.145)),j*2)
        line(d,[(x,333),(x,682)],white,2)
        flare(im,x,506,104,gold if x==294 else red,round(84+79*cos(2*pi*(t*7.3-(x-294)/186))))
    txt(d,294,743,'FSC · SSC · PE',34,slate,600,'mm')
    txt(d,485,743,'APC',34,red,600,'mm')
    # Accumulated events. A bead never moves to a different brightness bin.
    rng=random.Random(53)
    for j in range(620):
        k=j%2;dx=rng.gauss(0,19);dy=rng.gauss(0,10)
        if j<min(t*570,620):
            circ(d,1450+192*k+dx,356-70*k-.63*dx+dy,2.6,slate)
    for j in range(2):
        x=1450+j*192;y=356-70*j
        z=step(t,.47,.78)
        pts=[(x+57*cos(a)+13*sin(a),y-35*cos(a)+23*sin(a)) for a in np.linspace(0,2*pi*z,88)]
        if z:
            line(d,pts,teal,3)
            txt(d,x+86,y+5,'AB'[j],35,teal,600,'mm')
    txt(d,788,302,'Size class',44,slate,600)
    txt(d,788,362,'Forward and side scatter',31,white,400)
    line(d,[(1360,230),(1360,408),(1800,408)],muted,3)
    txt(d,1341,266,'SSC',29,muted,500,'rm');txt(d,1800,433,'FSC',29,muted,500,'rm')
    for jj,(title,sub,axis,base,col,begin) in enumerate([
            ('Bead identity','Classification within A','APC intensity',603,red,1),
            ('Amount bound','Reporter for A4','PE intensity',814,gold,1.39)]):
        e=step(t,begin,begin+.115)
        if e==0:continue
        txt(d,788,base-89,title,44,blend('#122445',col,e),600)
        txt(d,788,base-34,sub,33,blend('#122445',white,e),400)
        c=blend('#122445',muted,e)
        txt(d,1800,base+30,axis,29,c,500,'rm')
        txt(d,1339,base-110,'Beads',27,c,500,'rm')
        line(d,[(1360,base-126),(1360,base),(1800,base)],c,3)
        rr=random.Random(172+jj)
        bins=[0]*43
        for i in range(round(420*step(t,begin,begin+.51))):
            b=round(rr.gauss(21,5.9) if jj else rr.gauss(5+(i%4)*10,1.18))
            bins[max(0,min(42,b))]+=1
        for k,h in enumerate(bins):
            if h:
                x=1368+k*10
                d.rectangle((x,base-h*(2.68 if jj else 2.55),x+7,base-2),fill=col if jj or k<10 else '#c06077')
        if not jj:txt(d,1418,base-138,'A4',27,blend('#112442',col,e),600,'mm')
def assay(n,u):
    im,d=field((n-1+u)*7,'#12284a')
    if n<=3:plates(im,d,n,u)
    elif n<=5 or n==6 and u<.52:binding(im,d,n,u if n<6 else u/.52)
    elif n==6:comparison(im,d,(u-.52)/.48)
    else:transit(im,d,n,u)
    return im
def distribution(im,d,n,u):
    t=n-1+u
    head(d,'One identity, one well' if n==1 else 'The median reporter signal','Each dot represents a single gated bead')
    # Symmetric order statistics in equally spaced reporter bins. Even sample size.
    counts=[1,1,2,3,4,6,7,10,12,14,15,17,18,20,22,22,20,18,17,15,14,12,10,7,6,4,3,2,1,1]
    k=step(t,.18,.9)
    line(d,[(188,776),(1722,776)],muted,3)
    for x,a in [(201,'Dimmer'),(960,'Reporter brightness'),(1710,'Brighter')]:
        txt(d,x,837,a,36,muted,500,'mm' if x==960 else 'lm' if x<960 else 'rm')
    for y in [456,552]:
        if k<1:line(d,[(188,y),(1722,y)],blend(red,'#112441',k),3)
    if k<1:txt(d,196,410,'Identity band',34,blend(red,'#112441',k),600)
    rng=random.Random(300)
    for i,c in enumerate(counts):
        for j in range(c):
            tv=step(t,.14+i*.011+rng.random()*.09,.60+i*.011)
            phase=rng.uniform(-pi,pi)
            x=960+(i-14.5)*34
            x0=960+(x-960)*.82+rng.uniform(-20,20)
            y0=503+rng.gauss(0,14)
            y1=756-j*18
            xx=mix(x0,x,tv)+sin(pi*tv)*sin(phase)*36
            yy=mix(y0,y1,tv)+sin(pi*tv)*cos(phase)*66
            circ(d,xx,yy,mix(5,7.7,tv),blend(red,blend('#ffab38','#ffe291',i/29),tv))
    for j,(x,y) in enumerate([(231,757),(270,757),(335,757),(335,738),(1597,757),(1639,757),(1678,757),(1678,738)]):
        q=step(t,.09,.88)
        circ(d,mix(960+(x-960)*.82,x,q),mix(500-13*(j%2),y,q),7.7,blend(red,blend(gold,'#839ab8',step(t,1,1.22)),q))
    if t>1:
        h=blend('#112441',muted,step(t,1,1.22))
        for x in (282,1639):
            txt(d,x,592,'Outliers',33,h,500,'mm')
            line(d,[(x,629),(x,696)],h,3)
    q=step(t,1.04,1.42)
    if q:
        line(d,[(960,774),(960,774-q*452)],teal,6,True)
        circ(d,960,774-q*452,9,teal)
        txt(d,960,283,'Median',46,blend('#122445',teal,q),600,'mm')
        for sgn in [-1,1]:
            x=960+sgn*338
            q2=step(t,1.46,1.8)
            if q2:
                txt(d,x,398,'50%',60,blend('#112441',white,q2),600,'mm')
                line(d,[(x-sgn*200,460),(x+sgn*200,460)],blend('#112441',slate,q2),3)
# Section 9 of methods.md. Equal response at 250 for both illustrative
# shapes. Keep the vertical scale linear where the narration discusses symmetry.
def sig(x,five=False):
    b,g=(3.8,.135) if five else (1.15,1)
    c=250/(2**(1/g)-1)**(1/b)
    return 100+2000*(1-(1+(x/c)**b)**(-g))
def cal(im,d,n,u):
    low=n==7
    def X(x):
        if not x:return 303
        return 499+1219*math.log10(x)/(math.log10(18 if low else 30000))
    def Y(y):
        return 771-((y-88)*4.45 if low else y*.207)
    labels=['Standards of known concentration','Four parameters','Allowing asymmetry','Read the curve backwards','Limit of detection','Limits of quantification']
    desc=['Each dot represents one standard well','The 4PL is symmetric on these axes','Compare the two shapes at the same midpoint','From sample signal to concentration','Detail near the blank   /   Variation between wells sets the threshold','Standard recovery and predicted precision']
    head(d,labels[n-3],desc[n-3])
    txt(d,1810,162,'Illustrative fit' if not low else 'Low end',32,muted,500,'rm')
    if n in [4,5]:txt(d,1810,223,'App display   /   log–log axes',31,ice,500,'rm')
    lo,hi=X(62.5),X(1000)
    if n==8:
        a=step(u,.07,.54)
        if a:d.rectangle((lo,336,mix(lo,hi,a),771),fill='#114145')
    for j in ([100,125,150,175] if low else [500,1000,1500,2000]):
        y=Y(j)
        line(d,[(175,y),(1748,y)],grid,2)
    txt(d,159,314,'Signal',33,gold,600,'rm')
    # Log zero is undefined. C0 has a discrete position before the axis break.
    line(d,[(177,290),(177,772),(405,772)],muted,3)
    line(d,[(449,772),(1750,772)],muted,3)
    for x in (418,437):line(d,[(x-8,784),(x+8,759)],slate,4)
    txt(d,303,813,'Blank (C0)',32,white,500,'mm')
    for x in ([1,2,4,8,16] if low else [1,10,100,1000,10000]):
        line(d,[(X(x),772),(X(x),785)],muted,2)
        txt(d,X(x),813,f'{x:,}',31,muted,400,'mm')
    txt(d,960,869,'Concentration in the well   ·   pg/mL   ·   log scale',34,muted,500,'mm')
    if n>=4:
        for m in range(2 if n==5 else 1):
            col=purple if m else (slate if n==5 else white)
            stop=step(u,.03,.68 if m else .82) if n==4 or m else 1
            pts=[(499+1219*i/780,Y(sig((18 if low else 30000)**(i/780),m))) for i in range(1+int(stop*780))]
            line(d,pts,col,7 if m or n!=5 else 5)
            if n in (4,5):
                x,y=(272,446) if m else (272,345)
                line(d,[(x,y),(x+83,y)],col,6)
                txt(d,x+112,y,'5PL' if m else '4PL',44,col,600)
        if n==5 and u>.55:
            a=step(u,.55,.74)
            txt(d,1727,687,'F-test   /   Does the extra parameter help?',33,blend('#112446',white,a),500,'rm')
    if n!=5:
        for j,x in enumerate([0]+[250*4**(k-3) for k in range(7)]):
            if low and x>18:continue
            for k in [-1,1]:
                a=step(n-3+u,.018+j*.091+k*.012,.285+j*.091+k*.012)
                p=X(x)
                y=Y(sig(x))+k*((3 if x!=0 else 1.8)*4.45 if low else (6.9+sin(j*3)))
                y=mix(767,y,a)
                if n==3 and a:line(d,[(p,771),(p,y)],'#45668d',2)
                circ(d,p,y,9*a,gold,night,2)
    if n==6:
        xx,yy=X(125),Y(sig(125))
        a=step(u,0,.17);b=step(u,.18,.52);c=step(u,.52,.78)
        txt(d,219,yy-47,'Sample',37,blend('#132747',gold,a),600)
        line(d,[(174,yy),(mix(174,xx,b),yy)],gold,5)
        circ(d,175,yy,10*a,gold)
        circ(d,xx,yy,b*14,gold,night,3)
        if c:
            line(d,[(xx,yy+12),(xx,mix(yy+12,772,c))],teal,5)
            circ(d,xx,mix(yy+12,772,c),9,teal)
            txt(d,xx+28,666,'125 pg/mL',42,blend('#102042',teal,c),600)
    if n>=7:
        q=step(u,.12,.52) if low else 1
        x=X(2);y=Y(sig(2))
        if low:
            dashed(d,(179,y),(mix(179,x,q),y),red,4,10)
            if q:
                dashed(d,(x,y),(x,mix(y,772,q)),red,4,9)
                circ(d,x,y,10*q,red)
                line(d,[(x,y-12),(x,484),(x-54,484)],blend('#112345',red,q),3)
            txt(d,x-82,484,'Detection threshold',38,blend('#112345',red,q),600,'rm')
            txt(d,x-82,542,'LOD    2 pg/mL',37,blend('#112345',white,step(u,.46,.68)),600,'rm')
        else:
            dashed(d,(x,772),(x,422),red,4,9)
            txt(d,x,379,'LOD',38,red,600,'mm')
            for x,lab,at in [(lo,'LLOQ',.08),(hi,'ULOQ',.48)]:
                q=step(u,at,at+.16)
                line(d,[(x,772),(x,mix(772,336,q))],teal,4)
                txt(d,x,297,lab,37,blend('#152644',teal,q),600,'mm')
            if u>.58:txt(d,(lo+hi)*.5,708,'Quantifiable range',33,blend('#114145',teal,step(u,.58,.74)),600,'mm')
def stats(n,u):
    im,d=field((n-1+u)*8,points=False)
    if n<=2:distribution(im,d,n,u)
    elif n<=8:cal(im,d,n,u)
    else:dilute(im,d,u)
    return im
def ending(u):
    im,d=field(12+u*6)
    e=step(u,0,.27)
    r=random.Random(3)
    for j in range(210):
        k=j%2;dx=r.gauss(0,68);dy=r.gauss(0,24)-dx*.63
        circ(d,mix(604+716*k+dx,918+84*k,e),mix(308-k*134+dy,264-k*64,e),4*(1-e),gold if k else red)
    if e>.04:mark(d,960,235,80*e)
    txt(d,960,419+12*(1-e),'LegendPlex Analyzer',100,white,600,'mm')
    txt(d,960,529,'Open the demonstration plate',47,muted,400,'mm')
    line(d,[(960-422*e,612),(960+422*e,612)],teal,4)
    txt(d,960,695,'Local demo    /    http://127.0.0.1:8765',47,teal,500,'mm')
    txt(d,960,767,'Launch the app first and use the link it opens.',33,muted,400,'mm')
    txt(d,960,857,'For research use only',42,white,600,'mm')
    return im
