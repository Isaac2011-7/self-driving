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
Sc.bumps=[(200.,1.)]; Sc.police=[(440.,0.,20.,15.)]; V=[]; pm=int(sys.argv[3])
def upd(w,now,x,y,reach=165): V.append((S.x,S.y,S.v*3.6)); w.things=[]; w.limits=[1]; w.signals=[]; w.stamp=now; return []
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
Sc.walls=[]
LINE=[(float(q),0.) for q in range(0,700)]+[(700+12*math.sin(k/12),12-12*math.cos(k/12)) for k in range(19)]+[(712.,12.+q) for q in range(1,300)]
at=[0]
def route(s):
    at[0]=min(range(max(0,at[0]-3),min(len(LINE),at[0]+60)),key=lambda i: math.dist(LINE[i],(S.x,S.y)))
    return [(S.x,S.y)]+LINE[at[0]+4::5]
G.route=route
p=a.Autopilot(); p.mode=modes.SHOWN[pm]; p.want=True; threading.Timer(85,lambda:setattr(p,"want",False)).start()
def sw():
    while S.y<120 and p.want: time.sleep(.05)
    p.want=False
threading.Thread(target=sw,daemon=True).start(); r=p.session()
top=lambda a_,b_: round(max([v for x,y,v in V if a_<=x<b_ and y<5] or [0]))
off=max(min(math.dist((x,y),q) for q in LINE[680:820]) for x,y,v in V if x>690 and y<60)
print(p.mode.name,"| before bump",top(0,190),"on bump",top(198,203),"after",top(210,330),"in police box",top(420,460),"after it",top(470,690),"| slowest in turn",round(min(v for x,y,v in V if x>690)),"off the turn line %.2f m"%off,"| signals at",sorted(NoBlink.seen)[:12],sorted({str(q[12]).split(',')[0] for q in p.log}))