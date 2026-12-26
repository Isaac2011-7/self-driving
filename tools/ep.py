import csv,sys,math
# every stretch of being blocked or stuck: where, how long, what the car did
for fn in sys.argv[1:]:
    R=list(csv.DictReader(open(fn))); F=lambda r,k: float(r[k]); t0=F(R[0],'time'); bad=('blocked','obstacle','backing','steering','looking for','squeezing th','turning care')
    i=0; print('==',fn[-15:])
    while i<len(R):
        if R[i]['why'].startswith(bad):
            j=i; last=i
            while j<len(R) and F(R[j],'time')-F(R[last],'time')<2:
                if R[j]['why'].startswith(bad): last=j
                j+=1
            T=F(R[last],'time')-F(R[i],'time')
            if T>1.5:
                seq=[]
                for r in R[i:last+1]:
                    w=r['why'].split(',')[0][:16]
                    if not seq or seq[-1][0]!=w: seq.append([w,0])
                    seq[-1][1]+=.05
                print('t%.0f-%.0f (%.0f s) %s at %.1f %.1f yaw %.0f v %.0f->%.0f moved %.0f m:'%(F(R[i],'time')-t0,F(R[last],'time')-t0,T,R[i]['mode'],F(R[i],'x'),F(R[i],'y'),math.degrees(F(R[i],'yaw')),F(R[i],'speed')*3.6,F(R[last],'speed')*3.6,math.dist((F(R[i],'x'),F(R[i],'y')),(F(R[last],'x'),F(R[last],'y')))),' '.join('%s %.1f;'%(a,b) for a,b in seq[:14]))
            i=last+1
        else: i+=1