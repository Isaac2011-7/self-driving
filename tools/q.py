import csv,sys,collections
for fn in sys.argv[1:]:
    R=list(csv.DictReader(open(fn))); F=lambda r,k: float(r[k]); t0=F(R[0],'time')
    print('==',fn[-15:],'%.0f s top %.0f'%(F(R[-1],'time')-t0,max(F(r,'speed') for r in R)*3.6),dict(collections.Counter(r['mode'] for r in R)),collections.Counter(r['why'].split(',')[0] for r in R).most_common(7))
    n=max(8,len(R)//45)
    for r in R[::n]: print('%5.1f x%.0f y%.0f yaw%4.0f v%3.0f tg%4.0f off%.1f w%4.0f/%4.0f g%.1f b%.1f %s'%(F(r,'time')-t0,F(r,'x'),F(r,'y'),F(r,'yaw')*57.3,F(r,'speed')*3.6,F(r,'target')*3.6,F(r,'off'),F(r,'wheel_wanted'),F(r,'wheel'),F(r,'gas'),F(r,'brake'),r['why'][:34]))