import sys,math,time,threading,os; sys.path.insert(0,sys.argv[1]); os.chdir(sys.argv[2])
import autopilot as a, live, world, modes
from world import Thing
modes.Lanes.FILE="lanes_test.json"; a.HERE=os.getcwd()
class Sim:
    x=y=yaw=v=0.0; ang=0.0; mem={}; t=time.perf_counter(); lead=45.0; hb=1; top=0; miny=0
    arm=False; rev=False; garm=False; back=0
    def step(s):
        n=time.perf_counter(); dt=min(.05,n-s.t); s.t=n
        g,b=s.mem.get("g",0),s.mem.get("b",0)
        if abs(s.v)<.05:
            if b<.02: s.arm=True
            if b>.05 and s.arm: s.rev=True
            if g<.02 and s.rev and b<.02: s.garm=True
            if g>.05 and s.rev and s.garm: s.rev=False; s.garm=False
        if s.v>.1: s.arm=False; s.rev=False
        if s.rev: s.v=min(0,s.v-(3.0*b)*dt+((8*g if s.v<-.05 else 0)+.25)*dt)
        else: s.v=max(0,s.v+(5.7*g-min(15.5,20*b)-.25)*dt)
        if s.hb: s.v=0 if abs(s.v)<.1 else s.v-math.copysign(min(abs(s.v),5*dt),s.v)
        s.yaw+=s.v/3.21*math.tan(math.radians(s.ang/450*35))*dt
        s.x+=s.v*math.cos(s.yaw)*dt; s.y+=s.v*math.sin(s.yaw)*dt; s.top=max(s.top,s.v*3.6); s.back=min(s.back,s.v*3.6)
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
a.GameFeel=Feel; a.ENGAGED='engaged_test.flag'; a.describe=lambda g: dict(name='test car',wheelbase=3.21,rear=1.57,tyre=35.0,half=2.56,width=1.11)
class F0:
    active=False; free=True; look=False; low=""; stop=False; patience=80; ours=[]; aboard=False
    def __init__(s,g): pass
a.Fares=F0
import maneuver
case=sys.argv[3]; pm={'chill':0,'mad':1,'ult':2}[sys.argv[4]]
KERB=[(float(q),-1.9,.4) for q in range(-40,400,1)]+[(float(q),1.9,.4) for q in range(-40,400,1)]
W={'pole':[(3.6,.9,.15),(3.6,0.,.15)],'bins':[(60.,1.6,.3),(90.,1.2,.3),(120.,-1.9,.3),(150.,.4,.3)],'wrong':[],'wrong0':[],'works':[(60.,-1.8,.67),(60.1,-1.2,.67),(60.9,-2.1,.27),(61.3,-1.6,.71),(61.9,-1.6,.71),(63.3,-1.6,.38),(61.2,3.1,1.18),(59.7,3.4,.15),(62.4,3.1,1.18),(64.,3.1,1.18)]}[case]+KERB
class Sc:
    ready=True; walls=W; legs=None; bumps=[]; police=[]
    def look(s,*k): pass
    def way(s,x,y,*k): return None
    def close(s): pass
    def escape(s,x,y,yaw,base,near,things,spec,sq=False):
        s.legs=maneuver.escape(x,y,yaw,base[:120],near,[(w[0],w[1],max(.05,w[2]-.18) if sq else w[2]) for w in s.walls if abs(w[0]-x)<60],things,spec); LEG.append([(d,round(t),round(l,1)) for d,t,l in s.legs])
LEG=[]; a.Scout=Sc; hit=[]; low=[9.]
if case=='wrong': S.yaw=math.pi-.05
class BB:
    def __init__(s,g): pass
    def look(s,*k): return False
a.BlackBox=BB
Q=[40.0,0.0]; QT=[None]
def upd(w,now,x,y,reach=165):
    d=0 if QT[0] is None else now-QT[0]; QT[0]=now
    if time.time()-T0>16: Q[1]=min(11.,Q[1]+2.5*d)
    Q[0]+=Q[1]*d; dx=Q[0]-S.x; low[0]=min(low[0],dx-2.4-2.56 if abs(S.y)<2 else 9)
    if dx-4.96<0 and abs(S.y)<2: hit.append((round(S.x,1),round(S.v*3.6)))
    w.things=[Thing("car",Q[0],0.,0.,Q[1],0.)]; w.limits=[1]; w.signals=[]; w.stamp=now; return w.things
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
G.route=lambda s:[(max(0.,S.x),0.)]+[(float(q),0.) for q in range(int(max(0,S.x))+5,int(max(0,S.x))+400,5)]
p=a.Autopilot(); p.mode=modes.SHOWN[pm]; p.want=True
T0=time.time()
def sw():
    while S.x<190 and p.want and time.time()-T0<55: time.sleep(.05)
    T.append(round(time.time()-T0)); p.finish=True; time.sleep(8); p.want=False
T=[]; threading.Thread(target=sw,daemon=True).start()
r=p.session(); print(case,p.mode.name,"| ended:",r,"x %.0f y %.1f after %s s, top %.0f, back %.0f km/h, contacts %s, closest %.2f, legs %s"%(S.x,S.y,T,S.top,S.back,hit[:2],low[0],LEG[:3]),sorted({str(q[12]).split(',')[0] for q in p.log}))
rv=0; ex=0; sd=0; sat=0
for q in p.log:
    w=q[7]; sat+=abs(w)>300 and q[4]>3
    if sd>=0 and w<ex-25: rv+=sd>0; sd,ex=-1,w
    elif sd<=0 and w>ex+25: rv+=sd<0; sd,ex=1,w
    elif (sd>0 and w>ex) or (sd<0 and w<ex): ex=w
print('   steering swings %d, near full lock while moving %.1f s'%(rv,sat/20))