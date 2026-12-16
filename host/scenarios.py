"""Lab scenarios. A scenario is a list of steps; each step describes the whole fault state while it lasts."""
import json,math
PATH="/etc/ptp-gm/scenarios.json"
STATES={"auto":None,
 "locked":dict(cls=6,tr=1,src="0x20"),
 "holdover_in":dict(cls=7,acc="0x23",tr=1,src="0xa0"),
 "holdover_out1":dict(cls=140,acc="0x25",tr=0,src="0xa0"),"holdover_out2":dict(cls=150,acc="0x27",tr=0,src="0xa0"),"holdover_out3":dict(cls=160,acc="0x29",tr=0,src="0xa0"),
 "freerun":dict(cls=248,acc="0xfe",tr=0,src="0xa0")}
N=lambda a,b,d,null=False:(a,b,d,null)
NUM={"dur":N(1,86400,60),"class":N(0,255,None,True),"phase_ns":N(-100_000_000,100_000_000,None,True),"freq_ppb":N(-100000,100000,0),
     "wander_ns":N(0,100000,0),"wander_s":N(10,10000,100),"utc_offset":N(0,255,None,True),"priority1":N(0,255,None,True),"priority2":N(0,255,None,True)}
def step(**k):
    s={n:v[2] for n,v in NUM.items()}; s.update(label="",state="auto",accuracy=None,gps_loss=False,outage=False,leap="none"); s.update(k); return s
BUILTIN=[
 {"name":"GNSS outage and recovery","note":"The GPS pulse is ignored, so the clock really drifts. The announced class follows the true state.","repeat":1,
  "steps":[step(label="Locked",dur=20),step(label="GPS lost",dur=90,gps_loss=True),step(label="GPS back",dur=40)]},
 {"name":"Telecom holdover ladder","note":"Class 6, 7, 140, 150, 160, 248 and back, while the clock itself stays accurate. Tests how clients react to announced quality.","repeat":1,
  "steps":[step(label="Locked",dur=20,state="locked"),step(label="Holdover in spec",dur=60,state="holdover_in"),step(label="Holdover out of spec 1",dur=60,state="holdover_out1"),step(label="Holdover out of spec 2",dur=60,state="holdover_out2"),step(label="Holdover out of spec 3",dur=60,state="holdover_out3"),step(label="Free run",dur=60,state="freerun"),step(label="Locked again",dur=30,state="locked")]},
 {"name":"Hidden phase step of 1 µs","note":"The clock jumps by 1 µs but still claims to be locked.","repeat":1,
  "steps":[step(label="Reference",dur=30,state="locked",phase_ns=0),step(label="+1 µs",dur=120,state="locked",phase_ns=1000),step(label="Back to zero",dur=30,state="locked",phase_ns=0)]},
 {"name":"Frequency offset 50 ppb","note":"The clock runs 50 ppb fast, the limit for a 5G wide-area base station, so it gains 50 ns every second.","repeat":1,
  "steps":[step(label="Reference",dur=20,state="locked",phase_ns=0),step(label="+50 ppb",dur=60,state="locked",freq_ppb=50),step(label="Back to zero",dur=30,state="locked",phase_ns=0)]},
 {"name":"Slow wander ±200 ns","note":"Sine-shaped phase wander with a 100 s period. Tests client and boundary clock filtering.","repeat":1,
  "steps":[step(label="Wander",dur=300,state="locked",wander_ns=200,wander_s=100)]},
 {"name":"Grandmaster outage","note":"PTP messages stop completely for a minute, then return.","repeat":1,
  "steps":[step(label="Normal",dur=15),step(label="No PTP",dur=60,outage=True),step(label="Back",dur=30)]},
 {"name":"Lose the master election","note":"Priority 1 and 2 drop to 255, so any other grandmaster should win, then the old values return.","repeat":1,
  "steps":[step(label="Normal",dur=15),step(label="Low priority",dur=90,priority1=255,priority2=255),step(label="Normal again",dur=30)]},
 {"name":"Leap second announcement","note":"Announces that a second will be inserted, without one actually happening.","repeat":1,
  "steps":[step(label="Leap announced",dur=120,leap="61"),step(label="Flag removed",dur=20)]},
 {"name":"Wrong UTC offset","note":"Announces 36 s instead of 37 s between TAI and UTC. Clients that convert to UTC end up one second off.","repeat":1,
  "steps":[step(label="Offset 36 s",dur=60,utc_offset=36),step(label="Correct",dur=20)]},
]
def clean(sc):
    if not isinstance(sc,dict): raise ValueError("bad scenario")
    name=sc.get("name"); note=sc.get("note") or ""; rep=sc.get("repeat",1); steps=sc.get("steps")
    if not isinstance(name,str) or not 1<=len(name.strip())<=60: raise ValueError("give the scenario a name of up to 60 characters")
    if not isinstance(note,str) or len(note)>300: raise ValueError("the description is too long")
    if isinstance(rep,bool) or not isinstance(rep,int) or not 1<=rep<=1000: raise ValueError("repeat must be 1 to 1000")
    if not isinstance(steps,list) or not 1<=len(steps)<=50: raise ValueError("a scenario needs 1 to 50 steps")
    out=[]
    for n,s in enumerate(steps,1):
        e=lambda m:ValueError("step %d: %s"%(n,m)); o=step()
        if not isinstance(s,dict): raise e("bad step")
        for k,v in s.items():
            if k in NUM:
                a,b,d,null=NUM[k]
                if v is None and null: pass
                elif isinstance(v,bool) or not isinstance(v,(int,float)) or v!=int(v) or not a<=v<=b: raise e("%s must be a whole number from %d to %d"%(k,a,b))
                else: v=int(v)
            elif k in ("gps_loss","outage"):
                if not isinstance(v,bool): raise e(k+" must be on or off")
            elif k=="state":
                if v not in STATES and v!="custom": raise e("unknown announced state")
            elif k=="leap":
                if v not in ("none","61","59"): raise e("leap must be none, 61 or 59")
            elif k=="accuracy":
                if v is not None and v not in ["0x%02x"%x for x in range(0x17,0x32)]+["0xfe"]: raise e("unknown accuracy")
            elif k=="label":
                if not isinstance(v,str) or len(v)>40: raise e("label is too long")
            else: raise e("unknown field "+str(k)[:30])
            o[k]=v
        if o["state"]=="custom" and o["class"] is None: raise e("a custom state needs a clock class")
        if o["wander_ns"] and o["freq_ppb"]: raise e("use either wander or a frequency offset")
        if o["wander_ns"]*2*math.pi/o["wander_s"]>100000: raise e("this wander is too fast")
        if abs(o["freq_ppb"])*o["dur"]>100_000_000: raise e("the offset would pass the 100 ms limit")
        if o["gps_loss"] and (o["freq_ppb"] or o["wander_ns"]): raise e("GPS loss cannot be combined with a frequency offset or wander")
        out.append(o)
    return {"name":name.strip(),"note":note,"repeat":rep,"steps":out}
def load():
    try: d=json.load(open(PATH))
    except (OSError,ValueError): return []
    r=[]
    for s in d if isinstance(d,list) else []:
        try: r.append(clean(s))
        except ValueError: pass
    return r
def override(s):
    o=dict(STATES.get(s["state"]) or {})
    if s["state"]=="custom": o=dict(cls=s["class"],tr=int(s["class"] in (6,7)))
    if s["accuracy"]: o["acc"]=s["accuracy"]
    if s["utc_offset"] is not None: o["utc"]=s["utc_offset"]
    if s["leap"]!="none": o["l"+s["leap"]]=1
    return o
