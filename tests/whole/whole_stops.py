"""Stops as they are in the real game: python whole_stops.py CODE OUT MODE CASE   (real time, up to about 100 s)

The road pushes the car on (0.6 m/s^2, as at the missed pick-up of 22 Dec, 17:18), the boxes are at the kerb, 2.8 m
beside the lane. After a drop-off the game lists the finished ride until its summary is closed, and stands still.
  slope   pick-up, drop-off, V on the summary, next pick-up
  past    it slides past the pick-up and somebody takes the place: the GPS leads round, it has to come back
  near    the next pick-up is 12 m from the drop-off"""
import sys,math,time,threading,os; sys.path.insert(0,sys.argv[1]); os.chdir(sys.argv[2])
import autopilot as a, live, world, modes, rides
import fares as FM
from world import Thing
modes.Lanes.FILE="lanes_test.json"; a.HERE=os.getcwd(); CASE=sys.argv[4]; PUSH=.6
STOPS=dict(slope=[90,220,330],past=[90,220],near=[60,170,182])[CASE]; KERB=2.8
ST=dict(i=0,since=None,log=[],leg=None,over=False,free=True,at=0,slid=CASE!="past",taken=False,arrived=None,contacts=[])
class Sim:
    x=y=yaw=v=0.0; ang=0.0; mem={}; t=time.perf_counter(); hb=1; top=0; arm=rev=garm=False
    def step(s):
        n=time.perf_counter(); dt=min(.05,n-s.t); s.t=n
        if ST["over"]: return                                  # the summary pauses the game
        g,b=s.mem.get("g",0),s.mem.get("b",0)
        if abs(s.v)<.05:
            if b<.02: s.arm=True
            if b>.05 and s.arm: s.rev=True
            if g<.02 and s.rev and b<.02: s.garm=True
            if g>.05 and s.rev and s.garm: s.rev=False; s.garm=False
        if s.v>.1: s.arm=s.rev=False
        # reversing as measured on 22 Dec: 11 m/s^2 per full brake pedal, the gas then brakes with 14; a car that
        # stands with all pedals up stays standing on this slope
        a_=PUSH-.1+(-11.0*b if s.rev else 5.7*g)
        stop=(14*g if s.rev and s.v<-.05 else 0 if s.rev else min(15.5,20*b))+(5.0 if s.hb else 0)+(1.0 if abs(s.v)<.02 and g+b<.02 else 0)
        new=s.v+a_*dt; new=max(0,new-stop*dt) if new>0 else min(0,new+stop*dt)
        s.v=new; s.yaw+=s.v/2.94*math.tan(math.radians(s.ang/450*38))*dt
        s.x+=s.v*math.cos(s.yaw)*dt; s.y+=s.v*math.sin(s.yaw)*dt; s.top=max(s.top,s.v*3.6)
        i=min(ST["i"],len(STOPS)-1)
        if ST["i"]<len(STOPS) and ST["arrived"] is None and math.dist((s.x,s.y),(STOPS[i],KERB))<20: ST["arrived"]=n
        if not ST["slid"] and s.x>STOPS[0]-4 and abs(s.y)<5: ST["slid"]=ST["taken"]=True; s.x+=11
        if ST["taken"] and math.dist((s.x,s.y),(STOPS[0],KERB))>30: ST["taken"]=False
S=Sim()
class G:
    addr=[1000,2000,3000,4000]; settings=9000; pid=1
    def state(s): S.step(); return dict(x=S.x,y=S.y,z=0,yaw=S.yaw,steer=(S.ang/11.84,0))
    def get(s,ad,f): return 2 if ad==0x240 else (1.,1.,1.,1.) if f=="4f" else 0
    def put(s,ad,f,*v):
        if ad==3000+a.TARGET_PEDALS: S.mem["g"],S.mem["b"]=v[2],v[3]
        if ad==1000+a.HANDBRAKE: S.hb=v[0]
    def focused(s): return True
    def refresh(s): pass
    def feed(s): pass
    def close(s): pass
def game():
    """Boarding, the summary and the next ride, as the game does them."""
    i=ST["i"]
    if i>=len(STOPS) or ST["over"]: return
    ST["leg"]=("ride%d"%(i//2),"to_destination" if i%2 else "to_pickup")
    if abs(S.v)<.04 and a.parking.correct((S.x,S.y,S.yaw),(STOPS[i],KERB,0))[0]:
        n=time.perf_counter(); ST["since"]=ST["since"] or n
        if n-ST["since"]>2:
            ST["log"].append((round(S.x-STOPS[i],2),round(S.y-KERB,2),round(n-ST["arrived"],1))); ST["i"]+=1; ST["since"]=ST["arrived"]=None
            if i%2: ST["over"]=True; ST["leg"]=None; ST["at"]=n
    else: ST["since"]=None
def route(s):
    game(); i=ST["i"]
    if i>=len(STOPS) or ST["over"]: return []
    x=STOPS[i]; P=[(S.x,S.y)]
    leg=lambda x0,y0,x1,y1: [(x0+(x1-x0)*k/n,y0+(y1-y0)*k/n) for n in [max(1,int(math.dist((x0,y0),(x1,y1))/5))] for k in range(n)]
    corner=[(x+50,0),(x+50,-40),(x-50,-40),(x-50,0),(x,0)]        # past it: round the block
    if abs(S.y)<8 and S.x<x+3 and math.cos(S.yaw)>0: at=[(S.x+4,0),(x,0)] if S.x+4<x else [(x,0)]
    elif abs(S.y)<8 and S.x>=x-30 and S.x<x+46: at=[(S.x+4,0)]+corner
    elif S.x>=x+42: at=[(x+50,S.y-4)]+corner[1:] if S.y>-34 else [(S.x-4,-40)]+corner[2:]
    elif S.y<-34 and S.x>x-44: at=[(S.x-4,-40)]+corner[2:]
    else: at=[(x-50,min(0,S.y+4))]+corner[3:]
    for p,q in zip(at,at[1:]): P+=leg(*p,*q)
    return P+[at[-1]]
G.route=route
class W:
    running=True; last=b"x"
    def read(s): return S.ang,0.,0.
    def force(s,p): S.ang+= -p*0.06
    def wake(s): pass
    def close(s): pass
    renew=wake
class Nothing:
    def __init__(s,*k): pass
    def step(s,*k): pass
    def look(s,*k): return False
    off=close=quiet=hand_over=step
class Sc(Nothing):
    # a wall along the first and the last place, none beside the second
    ready=True; walls=[(float(q),4.6,.3) for q in range(-60,460) if not 100<q<300]; legs=None; bumps=[]; police=[]
    def escape(s,x,y,yaw,base,near,things,spec,sq=False):
        import maneuver; s.legs=maneuver.escape(x,y,yaw,base[:120],near,[w for w in s.walls if abs(w[0]-x)<60],things,spec)
a.Game=G; a.Wheel=W; a.Blinkers=a.BlackBox=a.GameFeel=Nothing; a.Scout=Sc; a.find_pid=lambda: 1; a.ENGAGED="engaged_test.flag"
a.describe=lambda g: dict(name="test car",wheelbase=2.94,rear=1.39,tyre=38.0,half=2.42,width=1.04)
class F1(FM.Fares):
    def __init__(s,g): s.look=False; s.low=""; s.stop=False; s.patience=90
    active=property(lambda s: ST["i"]<len(STOPS) or ST["over"]); free=property(lambda s: ST["free"])
    aboard=property(lambda s: s.active and (ST["leg"] or "xx")[1]!="to_pickup")
    leg=property(lambda s: ST["leg"]); over=property(lambda s: ST["over"])
    ours=property(lambda s: [dict(cx=STOPS[min(ST["i"],len(STOPS)-1)],cy=KERB,yaw=-math.pi/2,id=0)] if s.look else [])
a.Fares=F1
def upd(w,now,x,y,reach=90):
    w.limits=[1]; w.signals=[]; w.stamp=now; w.things=[]
    if ST["taken"]:
        w.things=[Thing("car",STOPS[0],KERB,0,0,0,2.2,.95)]
        c,s=math.cos(S.yaw),math.sin(S.yaw); dx,dy=STOPS[0]-S.x,KERB-S.y
        if abs(dx*c+dy*s)<4.6 and abs(-dx*s+dy*c)<1.9: ST["contacts"].append((round(S.x,1),round(S.y,1)))
    return w.things
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
class FR:
    found=None
    def __init__(s,g): pass
    def screen(s): return ("summary",dict(next_task=True,accept_action="NavCancel",accepting_allowed=True,back_enabled=True)) if ST["over"] else ("road",{})
KEYS=[]
def key(scan,up):
    KEYS.append((hex(scan),"up" if up else "down",round(time.perf_counter()-ST["at"],1) if ST["over"] or up else "NOT ON SUMMARY"))
    if up: ST["over"]=False
rides.Rides=FR; real=rides.NextRide; a.NextRide=lambda: real(make=G,key=key)
p=a.Autopilot(); p.mode=modes.MODES[int(sys.argv[3])]; p.want=True
threading.Timer(85,lambda:setattr(p,"want",False)).start()
def done():
    while (ST["i"]<len(STOPS) or ST["over"]) and p.want: time.sleep(.2)
    time.sleep(1); p.want=False
threading.Thread(target=done,daemon=True).start()
r=p.session(); p.on=False; t0=p.log[0][0]
print(p.mode.name,CASE,"stops",len(ST["log"]),"of",len(STOPS),"(along, across, seconds from 20 m before it)",ST["log"],"| keys",KEYS,"| contacts",ST["contacts"][:3],"| ended:",r,"| drive_now.csv",os.path.exists("drive_now.csv"))
last=None
for q in p.log:
    k=str(q[12]).split(",")[0][:44]
    if k!=last: print("  %.1f s x%.1f y%.1f yaw%.0f v%.1f %s"%(q[0]-t0,q[1],q[2],math.degrees(q[3]),q[4],k)); last=k
if len(sys.argv)>5:
    a.HERE=os.getcwd(); p.save_log()
sys.stdout.flush(); os._exit(0)
