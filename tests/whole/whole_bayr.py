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
        s.yaw+=s.v/2.94*math.tan(math.radians(s.ang/450*38))*dt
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
    def force(s,p): S.ang+= -p*0.071     # crude motor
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
    def escape(s,x,y,yaw,base,near,things,spec,sq=False):
        import maneuver; s.legs=maneuver.escape(x,y,yaw,base[:120],near,[(a_,b_,max(.05,c_-.18) if sq else c_) for a_,b_,c_ in s.walls if abs(a_-x)<60],things,spec)
a.Blinkers=NoBlink; a.BlackBox=NoBox; a.Scout=Sc
class Feel:
    def __init__(s,g): pass
    def quiet(s): pass
    def hand_over(s): pass
a.GameFeel=Feel; a.ENGAGED='engaged_test.flag'; a.describe=lambda g: dict(name='test car',wheelbase=2.94,rear=1.39,tyre=38.0,half=2.42,width=1.04)
class F0:
    active=False; free=True; look=False; low=""; stop=False; patience=80; ours=[]
    def __init__(s,g): pass
a.Fares=F0
import fares as FM
BEG=time.perf_counter(); STOPS=[(60,2.7),(150,2.9),(210,1.5)]; ST=dict(i=0,since=None,log=[])
class F1(FM.Fares):
    def __init__(s,g): s.active=True; s.free=True; s.look=False; s.low=""; s.stop=False; s.patience=80
    @property
    def aboard(s): return ST['i']==1
    @property
    def ours(s): x,y=STOPS[min(ST['i'],2)]; return [dict(cx=x,cy=y,yaw=-math.pi/2,id=0)] if s.look else []
a.Fares=F1
def route(s):
    if ST['i']>=3: return []
    x,y=STOPS[ST['i']]
    if abs(S.v)<.04 and abs(S.x-x)<1.5 and abs(S.y-y)<.8:
        ST['since']=ST['since'] or time.perf_counter()
        if time.perf_counter()-ST['since']>2: ST['log'].append((round(S.x-x,2),round(S.y-y,2),round(math.degrees(S.yaw),1),round(time.perf_counter()-BEG))); ST['i']+=1; ST['since']=None; return route(s)
    return [(S.x,S.y)]+[(float(q),0.) for q in range(int(S.x)+5,x,5)]+[(float(x),0.)]
G.route=route
def pc(cx,cy): return [(cx+d,cy+e,.55) for d in (-1.9,-.95,0.,.95,1.9) for e in (-.45,.45)]
Sc.walls=pc(60-8.2,2.8)+pc(60+8.2,2.8)+pc(150+8.0,2.9)+[(150-6.5,2.6,.15)]+[(float(q),4.6,.3) for q in range(0,300)]
touch=[9.]; hit=[]
def near():
    c,s=math.cos(S.yaw),math.sin(S.yaw)
    for x,y,r in Sc.walls:
        dx,dy=x-S.x,y-S.y
        if abs(dx)<6 and abs(dy)<6:
            al,sd=dx*c+dy*s,-dx*s+dy*c; g=math.hypot(max(0,abs(al)-2.42),max(0,abs(sd)-1.04))-r; touch[0]=min(touch[0],g)
            if g<0: hit.append((round(S.x,1),round(S.y,1),round(g,2)))
def upd(w,now,x,y,reach=90): near(); w.limits=[1]; w.things=[]; w.stamp=now; return []
world.World.update=upd; world.World.refresh=lambda w,n: setattr(w,"stamp",n); live.speed_limit=lambda g,q:50
p=a.Autopilot(); p.mode=modes.MODES[int(sys.argv[3])]; p.want=True
threading.Timer(80,lambda:setattr(p,"want",False)).start()
def done():
    while ST['i']<3 and p.want: time.sleep(.2)
    time.sleep(2); p.want=False
threading.Thread(target=done,daemon=True).start()
r=p.session(); print("top km/h: to pick-up %.0f, with passenger %.0f |"%tuple(max(q[4]*3.6 for q in p.log if a_<=q[1]<b_) for a_,b_ in ((0,60),(62,150))),p.mode.name,"stops made",ST['log'],"| ended:",r,"| top %.1f over %d"%(S.top,p.over),sorted({q[12] for q in p.log}))
print('detail'); t1=0; t0=p.log[0][0]
for q in p.log:
    if 'parking' in str(q[12]) and q[0]-t1>1.6: t1=q[0]; print('   %.1f x%.1f y%.2f yaw%.0f v%.1f want%.0f wheel%.0f gas%.2f brk%.2f'%(q[0]-t0,q[1],q[2],math.degrees(q[3]),q[4]*3.6,q[7],q[8],q[10],q[11]))
last=None
for q in p.log:
    k=str(q[12]).split(',')[0][:44]
    if k!=last: print('  %.1f s x%.1f y%.1f yaw%.0f v%.0f %s'%(q[0]-t0,q[1],q[2],math.degrees(q[3]),q[4]*3.6,k)); last=k
print('contacts',hit[:4],'closest %.2f'%touch[0])