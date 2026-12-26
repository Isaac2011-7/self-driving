import sys,json,glob,math,collections,os; sys.path.insert(0,'.')
import scenery,citymap
real={tuple(map(int,k.split(','))) for k,v in json.load(open('lanes.json'))['cells'].items() if v[2]>=2}
lane=set()
for r in scenery.roads():
    if r['type']!='Driving': continue
    p=r['points']
    for (ax,ay),(bx,by) in zip([q[:2] for q in p],[q[:2] for q in p][1:]):
        n=max(1,int(math.dist((ax,ay),(bx,by))))
        for k in range(n): lane.add((round(ax+(bx-ax)*k/n),round(ay+(by-ay)*k/n)))
print('real traffic spots',len(real),'lane centre spots',len(lane))
A=collections.defaultdict(set); B=collections.defaultdict(set); files=glob.glob('scenery_w_*.json'); n=0
for f in files:
    d=json.load(open(f)); names=d['names']
    for x,y,r,g,nm in scenery._clear_streets([(q[0],q[1],q[2],q[3],names[q[4]]) for q in d['rows']]):
        k=names.index(nm) if 0 else nm
        n+=1; m=int(r+.6)+1
        for a in range(round(x)-m,round(x)+m+1):
            for b in range(round(y)-m,round(y)+m+1):
                if (a-x)**2+(b-y)**2<(r+.6)**2:
                    if (a,b) in real: A[k].add((a,b))
                    if (a,b) in lane: B[k].add((a,b))
print('files',len(files),'circles',n)
for k in sorted(set(A)|set(B),key=lambda k:-len(A[k])-len(B[k]))[:45]: print('%5d real %5d lane  %s'%(len(A[k]),len(B[k]),k))