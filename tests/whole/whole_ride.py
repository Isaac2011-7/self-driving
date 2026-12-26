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
PED=(120.,.3); T={}; hit=[]; tops=dict(ride=0,wild=0); LX=330.
a.Fares.aboard=True
def upd(w,now,x,y,reach=165):
    p=math.hypot(max(0,abs(PED[0]-S.x)-2.35),max(0,abs(PED[1]-S.y)-.95))
    if p<.3: hit.append((round(S.x),round(S.y,1)))
    k='ride' if a.Fares.aboard else 'wild'; tops[k]=max(tops[k],S.v*3.6)
    if S.v<.1 and 100<S.x<PED[0]: T.setdefault('stopped at person',round(S.x,1))
    if abs(S.x-PED[0])<3: T['side at person']=round(S.y,1)
    if S.v<.1 and 200<S.x<LX: T.setdefault('red stop, nose to line',round(LX-S.x-2.35,1)); T.setdefault('t',now)
    if S.x>345: a.Fares.aboard=False
    w.things=[Thing("person",*PED)]; w.limits=[1]; w.signals=[]; w.stamp=now; return w.things
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
def nl(path,sigs):
    d=LX-path[0][0]
    if not 0<d<170: return None
    red='t' not in T or time.perf_counter()-T['t']<4
    return dict(state='red' if red else 'green',distance=d,address=1)
live.next_light=nl; live.signals=lambda g,c:[dict(address=1,state='red',raw=0)]
p=a.Autopilot(); p.mode=modes.ULTIMATE; p.want=True
threading.Timer(60,lambda:setattr(p,"want",False)).start()
def sw():
    while S.x<620 and p.want: time.sleep(.05)
    p.finish=True
threading.Thread(target=sw,daemon=True).start()
r=p.session(); T.pop('t',0)
print("ended:",r,"x %.0f"%S.x,"hits",hit[:2],T,{k:round(v) for k,v in tops.items()},sorted({(q[16],str(q[12]).split(',')[0]) for q in p.log}))
print("styles:",[(v,a.ride(v)[0].name,a.ride(v)[1]) for v in (100,55,40,20)])