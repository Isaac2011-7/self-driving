import sys,csv,math; sys.path.insert(0,'.')
import scenery,citymap,importlib.util
m=citymap.load()
def at(fn,T):
    R=list(csv.DictReader(open('drives/drive-1222-%s.csv'%fn))); t0=float(R[0]['time']); r=min(R,key=lambda q:abs(float(q['time'])-t0-T)); return float(r['x']),float(r['y']),float(r['yaw']),r['why'],float(r['speed'])*3.6
for fn,T in (('111637',37),('111637',43),('111637',58),('112052',6),('112052',12),('112052',25),('112108',3),('112108',7),('112146',4),('112146',17),('112146',22),('112146',28)):
    x,y,h,why,v=at(fn,T); c,s=math.cos(h),math.sin(h); L=[]
    la=m.lane_at(x,y,h) or {}
    for w in scenery.walls_near(x,y,22):
        a,b=(w[0]-x)*c+(w[1]-y)*s,-(w[0]-x)*s+(w[1]-y)*c
        if -2.5<a<16 and abs(b)-w[2]<1.45: L.append((round(a,1),round(b,1),round(w[2],2),scenery.what_at(w[0],w[1],.6)[:1]))
    print('%s t%s at %.1f %.1f v%.0f %s | lane offset %s width %s'%(fn,T,x,y,v,why[:30],round(la.get('offset',9),1),la.get('width')))
    for q in sorted(L)[:9]: print('     ahead %.1f right %.1f r %.2f %s'%q)