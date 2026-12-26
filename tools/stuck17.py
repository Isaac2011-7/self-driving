import sys,csv,math,collections; sys.path.insert(0,'.')
import scenery,citymap,maneuver
R=list(csv.DictReader(open('drives/drive-1222-125449.csv'))); t0=float(R[0]['time']); F=lambda r,k:float(r[k])
last=None
for r in R:
    t=F(r,'time')-t0
    if t>10 and t<40 and (last is None or t-last>1.0): last=t; print('t%.0f x%.1f y%.1f yaw%.0f v%.1f gas %.2f brk %.2f wheel %.0f/%.0f %s'%(t,F(r,'x'),F(r,'y'),math.degrees(F(r,'yaw')),F(r,'speed')*3.6,F(r,'gas'),F(r,'brake'),F(r,'wheel_wanted'),F(r,'wheel'),r['why'][:30]))
r=min(R,key=lambda q:abs(F(q,'time')-t0-60)); x,y,h=F(r,'x'),F(r,'y'),F(r,'yaw'); c,s=math.cos(h),math.sin(h)
print('at',x,y,math.degrees(h)); print(citymap.load().lane_at(x,y,h) and {k:v for k,v in citymap.load().lane_at(x,y,h).items() if k in('offset','width','type','on_lane')})
L=[]
for w in scenery.walls_near(x,y,14):
    a,b=(w[0]-x)*c+(w[1]-y)*s,-(w[0]-x)*s+(w[1]-y)*c; g=math.hypot(max(0,abs(a)-2.42),max(0,abs(b)-1.04))-w[2]
    L.append((round(g,2),round(a,1),round(b,1),w[2],scenery.what_at(w[0],w[1],.5)[:1]))
for q in sorted(L)[:12]: print('  gap %.2f ahead %.1f right %.1f r %.2f %s'%q)
base=[(x+i*c,y+i*s) for i in range(60)]
W=[w for w in scenery.walls_near(x,y,60)]; print('way out:',maneuver.escape(x,y,h,base,0,W,[],dict(wheelbase=2.94,rear=1.39,tyre=38.0,half=2.42,width=1.04)))
print('can back up:',[round(maneuver.clear(x,y,h,(-1,a,6.0),0.0,W,[],dict(wheelbase=2.94,rear=1.39,tyre=38.0,half=2.42,width=1.04)),1) for a in(-35,0,35)])