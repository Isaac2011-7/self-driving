import csv,sys,collections,math
for fn in sys.argv[1:]:
    R=list(csv.DictReader(open(fn))); F=lambda r,k: float(r[k]); t0=F(R[0],'time'); T=F(R[-1],'time')-t0
    print('==',fn,'%.0f s top %.0f avg %.0f km/h'%(T,max(F(r,'speed') for r in R)*3.6,sum(F(r,'speed') for r in R)/len(R)*3.6),dict(collections.Counter(r['mode'] for r in R)))
    st=None; sw=0; big=collections.Counter()
    for a,b in zip(R,R[1:]):
        p=1 if F(b,'gas')>.3 else -1 if F(b,'brake')>.15 else 0
        if p and st and p!=st: sw+=1
        st=p or st
        d=(F(b,'target')-F(a,'target'))*3.6
        if d<-15: big[(a['why'].split(',')[0][:22]+' -> '+b['why'].split(',')[0][:22])]+=1
    print('gas<->brake switches per min %.0f'%(sw/T*60),'| target drops >15 km/h by cause:',big.most_common(8))
    print('time by reason',[(k,round(v/20,1)) for k,v in collections.Counter(r['why'].split(',')[0] for r in R).most_common(12)])
    k=max(0,len(R)-1); 
    q=[r for i,r in enumerate(R) if i%10==0 and (r['why'].startswith(('back','steer','look','block','obst','turn')) or i%40==0)]
    for r in q[:75]: print(fn[-10:-4],'%5.1f v%3.0f tg%4.0f off%.1f w%4.0f/%4.0f g%.1f b%.1f %s'%(F(r,'time')-t0,F(r,'speed')*3.6,F(r,'target')*3.6,F(r,'off'),F(r,'wheel_wanted'),F(r,'wheel'),F(r,'gas'),F(r,'brake'),r['why'][:40]))