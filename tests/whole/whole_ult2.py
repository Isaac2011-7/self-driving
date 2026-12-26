import sys,math,time,threading,os; sys.path.insert(0,sys.argv[1]); os.chdir(sys.argv[2])
import autopilot as a, live, world, modes
from world import Thing
modes.Lanes.FILE="lanes_test.json"; a.HERE=os.getcwd()
class Sim:
    x=y=yaw=v=0.0; ang=0.0; mem={}; t=time.perf_counter(); lead=45.0; hb=1; top=0; miny=0
    def step(s):
        n=time.perf_counter(); dt=min(.05,n-s.t); s.t=n
        g,b=s.mem.get("g",0),s.mem.get("b",0)
        s.v=max(0,s.v+(5.7*g-min(15.5,20*b)-.25-(6 if s.hb else 0))*dt); s.yaw+=s.v/2.95*math.tan(math.radians(s.ang/11.84))*dt
        s.x+=s.v*math.cos(s.yaw)*dt; s.y+=s.v*math.sin(s.yaw)*dt; s.lead+=30/3.6*dt; s.top=max(s.top,s.v*3.6); s.miny=min(s.miny,s.y)
S=Sim()
class G:
    addr=[1000,2000,3000,4000]; settings=9000
    def state(s): S.step(); return dict(x=S.x,y=S.y,z=0,yaw=S.yaw,steer=(S.ang/11.84,0))
    def get(s,ad,f): return 2 if ad==0x240 else (1.,1.,1.,1.) if f=="4f" else 0
    def put(s,ad,f,*v):
        if ad==3000+a.TARGET_PEDALS: S.mem["g"],S.mem["b"]=v[2],v[3]
        if ad==1000+a.HANDBRAKE: S.hb=v[0]
    def focused(s): return True
    def refresh(s): pass
    def feed(s): pass
    def close(s): pass
    def route(s): return [(S.x,S.y)]+[(float(q),0.) for q in range(int(S.x)+5,int(S.x)+900,5)]
class W:
    running=True; last=b"x"; tgt=0
    def read(s): return S.ang,0.,0.
    def force(s,p): S.ang+= -p*0.06     # crude motor
    def wake(s): pass
    def close(s): pass
a.Game=G; a.Wheel=W
class NoBlink:
    seen=set()
    def __init__(s,g): pass
    def step(s,now,want): NoBlink.seen.add((round(S.x/10)*10,want)) if want else None
    def off(s): pass
class NoBox:
    def __init__(s,g): pass
    def look(s,*k): return False
class Sc:
    ready=True; walls=[]; legs=None; bumps=[]; police=[]
    def look(s,*k): pass
    def way(s,x,y,*k): return None
    def close(s): pass
    def escape(s,*k): s.legs=[]
a.Blinkers=NoBlink; a.BlackBox=NoBox; a.Scout=Sc
class Feel:
    def __init__(s,g): pass
    def quiet(s): pass
    def hand_over(s): pass
a.GameFeel=Feel; a.ENGAGED='engaged_test.flag'; a.describe=lambda g: dict(name='test car',wheelbase=2.95,rear=1.39,tyre=38.0,half=2.35,width=0.95)
class F0:
    active=False; free=True; look=False; low=""; stop=False; patience=80; ours=[]; aboard=False
    def __init__(s,g): pass
a.Fares=F0
class Sc:
    ready=True; legs=None; bumps=[]; police=[]; walls=[(float(q),-9.0,.4) for q in range(0,1500,6)]+[(float(q),9.0,.4) for q in range(0,1500,6)]
    def look(s,*k): pass
    def way(s,x,y,*k): return None
    def close(s): pass
a.Scout=Sc
CARS=[[60.,0.,30/3.6],[95.,-3.3,45/3.6],[150.,0.,0.],[300.,-3.3,-40/3.6],[330.,0.,20/3.6],[420.,-3.3,-50/3.6]]; PED=(230.,0.3); T0=[None]; low=[99.]; hit=[]
def upd(w,now,x,y,reach=165):
    d=0 if T0[0] is None else now-T0[0]; T0[0]=now
    out=[]
    for c in CARS:
        c[0]+=c[2]*d
        dx,dy=abs(c[0]-S.x),abs(c[1]-S.y)
        if dx<4.75:
            low[0]=min(low[0],dy-1.95)
            if dy<1.95: hit.append((round(S.x),round(S.y,1),'car'))
        if dx<reach: out.append(Thing("car",c[0],c[1],0. if c[2]>=0 else math.pi,c[2],0.))
    p=math.hypot(max(0,abs(PED[0]-S.x)-2.35),max(0,abs(PED[1]-S.y)-.95))
    if p<.3: hit.append((round(S.x),round(S.y,1),'person'))
    out.append(Thing("person",*PED)); w.limits=[1]; w.stamp=now; w.things=out; return out
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
p=a.Autopilot(); p.mode=modes.ULTIMATE; p.want=True
def sw():
    while S.x<520 and p.want: time.sleep(.05)
    p.mode=modes.SHOWN[0]; time.sleep(6); p.finish=True
threading.Thread(target=sw,daemon=True).start(); threading.Timer(45,lambda:setattr(p,"want",False)).start()
maxgap=[0]; r=p.session(); L=p.log
print("ended:",r,"| x %.0f top %.0f km/h, y from %.1f to %.1f, hits %s, closest side %.2f"%(S.x,S.top,S.miny,max(q[2] for q in L),hit[:3],low[0]))
print("loops/s %.0f, longest pause %.0f ms"%(5*(len(L)-1)/(L[-1][0]-L[0][0]),1000*max(b[0]-c[0] for b,c in zip(L[1:],L))-50), sorted({str(q[12]).split(',')[0] for q in L}))
rv=0; ex=0; sd=0; sat=0
for q in p.log:
    w=q[7]; sat+=abs(w)>300 and q[4]>3
    if sd>=0 and w<ex-25: rv+=sd>0; sd,ex=-1,w
    elif sd<=0 and w>ex+25: rv+=sd<0; sd,ex=1,w
    elif (sd>0 and w>ex) or (sd<0 and w<ex): ex=w
print('   steering swings %d, near full lock while moving %.1f s'%(rv,sat/20))