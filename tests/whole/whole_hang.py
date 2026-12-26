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

world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
block=[False]
def upd(w,now,x,y,reach=165):
    if block[0]: time.sleep(4)
    w.things=[]; w.limits=[1]; w.stamp=now; return []
world.World.update=upd
p=a.Autopilot(); p.mode=modes.ULTIMATE; p.want=True; t={}
def hang():
    time.sleep(4); block[0]=True; t0=time.perf_counter()
    while S.mem.get("g",0)>0.05 or time.perf_counter()-t0<.05: time.sleep(.01)
    t['gas gone after s']=round(time.perf_counter()-t0,2)
threading.Thread(target=hang,daemon=True).start()
r=p.session(); print('freeze test:',t,'| pedals',S.mem,'|',r)