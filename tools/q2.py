import csv,sys,collections
for fn in sys.argv[1:]:
    R=list(csv.DictReader(open(fn))); F=lambda r,k: float(r[k]); t0=F(R[0],'time'); T=max(1,F(R[-1],'time')-t0)
    st=sw=rv=0; ex=sd=0; hard=0; last=-9
    print('==',fn[-15:],'%.0f s top %.0f avg %.0f'%(T,max(F(r,'speed') for r in R)*3.6,sum(F(r,'speed') for r in R)/len(R)*3.6),dict(collections.Counter(r['mode'] for r in R)),dict(collections.Counter(r['light'] for r in R)),dict(collections.Counter(r['limit'] for r in R)))
    for r in R:
        p=1 if F(r,'gas')>.3 else -1 if F(r,'brake')>.15 else 0
        if p and st and p!=st: sw+=1
        st=p or st; w=F(r,'wheel_wanted')
        if sd>=0 and w<ex-25: rv+=sd>0; sd,ex=-1,w
        elif sd<=0 and w>ex+25: rv+=sd<0; sd,ex=1,w
        elif (sd>0 and w>ex) or (sd<0 and w<ex): ex=w
    print('per min: gas/brake changes %.0f, steering swings %.0f'%(sw/T*60,rv/T*60),'| reasons (s):',[(k,round(v/20,1)) for k,v in collections.Counter(r['why'].split(',')[0].split(' (')[0] for r in R).most_common(14)])
    for a,b in zip(R[::5],R[5::5]):
        dv=(F(b,'speed')-F(a,'speed'))/max(.05,F(b,'time')-F(a,'time'))
        if abs(dv)>7 and F(a,'time')-t0-last>1.5: last=F(a,'time')-t0; print('  jolt t%.1f %.1f m/s2 %.0f->%.0f km/h gas %s brk %s %s -> %s'%(last,dv,F(a,'speed')*3.6,F(b,'speed')*3.6,a['gas'][:4],a['brake'][:4],a['why'][:30],b['why'][:30]))