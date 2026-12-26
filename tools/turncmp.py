import sys,json,math; sys.path.insert(0,'.')
import turns,citymap
from driver import Driver,resample
R,T,J,H,car=turns.main('rec_turns.jsonl'); t0=R[0]['t']; m=citymap.load(); good=[]
for q in T:
    if any(-4<h[0]-q['t']<q['secs']+4 for h in H) or q['v_out']<20 or q['v_before']<25: continue
    good.append(q)
print('clean turns',len(good),'of',len(T)); tot=[0,0]; rows=[]
for q in good:
    i=min(range(len(R)),key=lambda k:abs(R[k]['t']-t0-q['t'])); a=i
    while a>0 and R[i]['t']-R[a]['t']<4: a-=1
    b=i
    while b<len(R)-1 and R[b]['t']-R[i]['t']<q['secs']+1.5: b+=1
    P=[]
    for r in R[a:b+300]:
        if not P or math.dist(P[-1],(r['x'],r['y']))>1: P.append((r['x'],r['y']))
        if len(P)>240: break
    # how fast ULTIMATE would take exactly his line
    d=Driver(); d.wheelbase,d.rear,d.ratio=car['wheelbase'],car['rear'],450/car['tyre']; d.side,d.brake=7.0,7.5; d.racing=True; d.bold=True
    path=resample(P,1.0,260); s=0; v=R[a]['v']; t=0; vmin=99; n=0
    L=sum(r['v']/30 for r in R[a:b])
    while s<L and s<len(path)-12 and t<40:
        d.path=path[max(0,int(s)-3):]+[(path[-1][0]+(path[-1][0]-path[-4][0])*k,path[-1][1]+(path[-1][1]-path[-4][1])*k) for k in range(1,60)]
        k=int(s); h=math.atan2(path[k+1][1]-path[k][1],path[k+1][0]-path[k][0])
        _,want=d.plan(path[k][0],path[k][1],h,v,47.0)
        v+=max(-9*.1,min(4.5*.1,want-v)); v=max(v,1.5); s+=v*.1; t+=.1
        vmin=min(vmin,v)
    his=R[b]['t']-R[a]['t']; tot[0]+=his; tot[1]+=t
    off=[]
    for k in (i-15,min(range(i,b),key=lambda z:R[z]['v']),b-20):
        l=m.lane_at(R[k]['x'],R[k]['y'],R[k]['yaw']); off.append(None if not l or not l['on_lane'] else round(l['offset'],1))
    rows.append((q,his,t,vmin*3.6,off))
for q,his,t,vm,off in rows: print('t%5.1f %4d deg r%5.1f | him: %3d ->%3d ->%3d km/h side %4.1f brake %.2f over %2d m gas again at %s | %4.1f s, ultimate %4.1f s slowest %2.0f | lane offset in/apex/out %s'%(q['t'],q['angle'],q['r_min'] or 0,q['v_before'],q['v_min'],q['v_out'],q['side'],q['brake'],q['brake_m'],q['gas_at'],his,t,vm,off))
print('total him %.0f s, ultimate on the same lines %.0f s'%tuple(tot))
json.dump([q for q,*_ in rows],open('good_turns.json','w'))