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
    active=False; free=True; look=False; low=""; stop=False; patience=80; ours=[]
    def __init__(s,g): pass
a.Fares=F0
import fares as FM
STOPS=[(60,1.5),(150,1.5),(210,1.5)]; CASE=sys.argv[4]; ST=dict(sum=False,at=0,i=0,since=None,log=[])
class F1(FM.Fares):
    def __init__(s,g): s.free=True; s.look=False; s.low='repairs 20%' if CASE=='low' else ""; s.stop=False; s.patience=80
    active=True                 # as in the game: the finished ride stays listed while its summary is open
    @property
    def over(s): return ST['sum']
    @property
    def leg(s): return None if ST['sum'] else (ST['i']//2,'to_destination' if ST['i']==1 else 'to_pickup')
    @property
    def aboard(s): return ST['sum'] or ST['i']==1
    @property
    def ours(s): x,y=STOPS[min(ST['i'],2)]; return [dict(cx=x,cy=y,yaw=-math.pi/2,id=0)] if s.look else []
a.Fares=F1
def route(s):
    if ST['i']>=3 or ST['sum']: return []
    x,y=STOPS[ST['i']]
    if abs(S.v)<.04 and abs(S.x-x)<1.5 and abs(S.y-y)<.8:
        ST['since']=ST['since'] or time.perf_counter()
        if time.perf_counter()-ST['since']>2: ST['log'].append((round(S.x-x,2),round(S.y-y,2))); ST['i']+=1; ST['since']=None; ST['sum']=ST['i']==2; ST['at']=time.perf_counter(); return route(s)
    return [(S.x,S.y)]+[(float(q),0.) for q in range(int(S.x)+5,x,5)]+[(float(x),0.)]
G.route=route
def upd(w,now,x,y,reach=90): w.limits=[1]; w.things=[]; w.stamp=now; return []
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
import rides
class FR:
    found=None
    def __init__(s,g): pass
    def screen(s):
        return ("summary",dict(next_task=True,accept_action="NavCancel",accepting_allowed=True,back_enabled=True)) if ST['sum'] else ("road",{})
KEYS=[]
def key(scan,up):
    KEYS.append((hex(scan),"up" if up else "down",round(time.perf_counter()-ST['at'],1) if ST['sum'] or up else "NOT ON SUMMARY",round(S.v,2)))
    if up and CASE=='ok': ST['sum']=False
rides.Rides=FR; real=rides.NextRide
a.NextRide=lambda: real(make=G,key=key)
p=a.Autopilot(); p.mode=modes.MODES[int(sys.argv[3])]; p.want=True
threading.Timer(60 if CASE=='ok' else 38,lambda:setattr(p,"want",False)).start()
def done():
    while ST['i']<3 and p.want: time.sleep(.2)
    time.sleep(2); p.want=False
threading.Thread(target=done,daemon=True).start()
r=p.session(); print("top km/h: to pick-up %.0f, with passenger %.0f |"%tuple(max(q[4]*3.6 for q in p.log if a_<=q[1]<b_) for a_,b_ in ((0,60),(62,150))),p.mode.name,"stops made",ST['log'],"| ended:",r,"| top %.1f over %d"%(S.top,p.over),sorted({q[12] for q in p.log}))
print('  CASE',CASE,'keys',KEYS,'last texts',[q[12] for q in p.log][-1:],'x %.0f'%S.x)
