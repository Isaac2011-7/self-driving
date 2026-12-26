import sys,time; sys.path.insert(0,sys.argv[1])
import rides
from rides import NextRide
OK=dict(next_task=True,accept_action="NavCancel",accepting_allowed=True,back_enabled=True)
def run(frames,active=False,speed=0.,low=""):
    """frames: [(seconds, screen, seen)]; returns presses, last text"""
    log=[]; n=NextRide(make=lambda:1/0,key=lambda s,u:log.append((s,u))); n.quit=True
    now=100.; text=""
    for secs,scr,seen in frames:
        for _ in range(int(secs*10)):
            now+=.1; n.seen=(now,scr,seen) if scr else None
            text=n.step(now,active,speed,low)
    n.close(); return log,text
D,U=(0x2F,False),(0x2F,True)
bad=0
def ck(name,got,want):
    global bad; ok=got==want; bad+=not ok; print("PASS" if ok else "FAIL",name,"" if ok else (got,want))
ck("one press on a summary",run([(10,"summary",OK)])[0],[D,U])
ck("not before it has settled",run([(1.2,"summary",OK)])[0],[])
ck("nothing on the road",run([(5,"road",{})])[0],[])
ck("nothing on map, dialogue, menu, pause",run([(5,k,OK) for k in("map","dialogue","radial menu","paused","unknown")])[0],[])
ck("two drop-offs, two presses",run([(5,"summary",OK),(3,"road",{}),(5,"summary",OK)])[0],[D,U,D,U])
ck("screen unreadable",run([(5,None,{})])[0],[])
ck("a ride under way, and the pause menu over an old summary",run([(5,"summary",OK)],active=True)[0],[])
ck("nobody pressed too early",run([(2.3,"summary",OK)])[0],[])
ck("fare running",run([(5,"summary",OK)],active=True)[0],[])
ck("rolling",run([(5,"summary",OK)],speed=1.)[0],[])
ck("garage first",run([(5,"summary",OK)],low="fuel")[0],[])
ck("no next ride: no Escape either",run([(5,"summary",dict(OK,next_task=False))]),([],"no next ride offered: close the summary"))
ck("another key bound",run([(5,"summary",dict(OK,accept_action="X"))])[0],[])
ck("did not work: says so, no second press",run([(12,"summary",OK)]),([D,U],"V did not work: close the summary yourself"))
log=[]; n=NextRide(make=lambda:1/0,key=lambda s,u:log.append((s,u))); n.quit=True
for i in range(27): n.seen=(1+i/10,"summary",OK); n.step(1+i/10,False,0.,"")
n.close(); ck("switched off with the key down: let go",log,[D,U])
print("all passed" if not bad else "%d FAILED"%bad)
