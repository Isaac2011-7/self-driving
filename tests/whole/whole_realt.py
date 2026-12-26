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
import maneuver, scenery, csv
from shortcut import drivable
from driver import resample
D,T_,GX,GY=sys.argv[4],float(sys.argv[5]),float(sys.argv[6]),float(sys.argv[7]); goal=(GX,GY); pm=int(sys.argv[3])
R=list(csv.DictReader(open(sys.argv[1]+'/drives/'+D))); r0=min(R,key=lambda q: abs(float(q['time'])-float(R[0]['time'])-T_))
os.chdir(sys.argv[1]); scenery.walls_near(0,0,5)
S.x,S.y,S.yaw=float(r0['x']),float(r0['y']),float(r0['yaw']); X0=(S.x,S.y)
RAW=resample(scenery.fastest(X0,goal,S.yaw),1.0,1e9); WAY=drivable(RAW); at=[0,0]
def rest(L,k):
    n=range(max(0,at[k]-5),min(len(L),at[k]+60)); at[k]=min(n,key=lambda i: math.dist(L[i],(S.x,S.y))); return L[at[k]:]
class Sc:
    ready=True; walls=scenery.walls_near(*X0,170); legs=None; bumps=[]; police=[]
    def look(s,*k):
        if math.dist(s.p,(S.x,S.y))>25: s.p=(S.x,S.y); s.walls=scenery.walls_near(S.x,S.y,170)
    p=X0
    def way(s,x,y,*k): return rest(WAY,0) if WAY else None
    def close(s): pass
    def escape(s,x,y,yaw,base,near,things,spec):
        s.legs=maneuver.escape(x,y,yaw,base[:120],near,[w for w in s.walls if abs(w[0]-x)<60 and abs(w[1]-y)<60],things,spec); LEG.append((round(time.time()-T0),[(d,round(t),round(l,1)) for d,t,l in s.legs]))
LEG=[]; a.Scout=Sc; hit=[]; low=[9.]; V=[]
def upd(w,now,x,y,reach=165):
    c,s_=math.cos(S.yaw),math.sin(S.yaw); V.append(S.v*3.6)
    for q in p.scout.walls if p.scout else []:
        dx,dy=q[0]-S.x,q[1]-S.y
        if abs(dx)<5 and abs(dy)<5:
            al,sd=dx*c+dy*s_,-dx*s_+dy*c; d=math.hypot(max(0,abs(al)-2.56),max(0,abs(sd)-1.11))-q[2]
            if d<low[0]: low[0]=d; low[1:]=[round(S.x,1),round(S.y,1),round(S.v*3.6)]
            if d<-.12: hit.append((round(S.x,1),round(S.y,1),round(S.v*3.6)))
    w.things=[]; w.limits=[1]; w.signals=[]; w.stamp=now; return []
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
G.route=lambda s: rest(RAW,1)[::4]+[goal]
p=a.Autopilot(); p.mode=modes.SHOWN[pm]; p.want=True; T0=time.time()
threading.Timer(50,lambda:setattr(p,"want",False)).start()
r=p.session(); n=len(p.log); gone=at[0] if pm==2 and WAY else at[1]
sw=0; st=0
for q in p.log:
    f=1 if q[10]>.3 else -1 if q[11]>.15 else 0
    if f and st and f!=st: sw+=1
    st=f or st
print(p.mode.name,D[-10:-4],T_,'| went %d m of %d in %.0f s, avg %.0f top %.0f km/h, brake/gas changes %d, escapes %s, bumps %s, closest %s'%(gone,len(WAY or RAW),p.log[-1][0]-p.log[0][0],sum(V)/len(V),S.top,sw,LEG[:6],hit[:3],low),{k:round(v/20,1) for k,v in __import__('collections').Counter(str(q[12]).split(',')[0] for q in p.log).most_common(8)})
A,B=float(sys.argv[8]),float(sys.argv[9])
for q in p.log[::6]:
    t=q[0]-p.log[0][0]
    if A<t<B: print('t%.1f x%.1f y%.1f yaw%.0f v%.1f tg%.1f want%.0f wheel%.0f g%.2f b%.2f %s'%(t,q[1],q[2],math.degrees(q[3])%360,q[4]*3.6,q[5]*3.6,q[7],q[8],q[10],q[11],q[12]))
q=p.log[-1]; L=WAY or RAW; i=min(range(len(L)),key=lambda i: math.dist(L[i],(q[1],q[2]))); c,s_=math.cos(q[3]),math.sin(q[3]); rel=lambda b:(round((b[0]-q[1])*c+(b[1]-q[2])*s_,1),round(-(b[0]-q[1])*s_+(b[1]-q[2])*c,1))
print('way ahead rel',[rel(L[min(len(L)-1,i+k)]) for k in (0,3,6,9,12,16,20,26)]); print('things',[(n,round(d,1)) for n,d in scenery.what_at(q[1],q[2],5)[:9]])
print('walls',sorted((round(math.hypot(*rel(w[:2])),1),rel(w[:2]),round(w[2],2)) for w in scenery.walls_near(q[1],q[2],9))[:10])