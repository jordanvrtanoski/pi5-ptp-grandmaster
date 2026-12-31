#!/usr/bin/env python3
"""Announce the real state of the GPS-steered PHC in PTP. A lab scenario may replace what is
announced, only through /run/ptp-gm/override.json and only until its expiry time."""
import os,sys; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import json,os,re,subprocess,time
import gmconfig as G
P="/sys/module/pps_rp1_poll/parameters/"; OV="/run/ptp-gm/override.json"; ST="/run/ptp-gm/guard.json"
def rd(n,d):
    try: return int(open(P+n).read())
    except (OSError,ValueError): return d
def run(a):
    try: return subprocess.run(a,capture_output=True,text=True,timeout=5).stdout
    except (OSError,subprocess.TimeoutExpired): return ""
ACC=((25,"0x20"),(100,"0x21"),(250,"0x22"),(1000,"0x23"),(2500,"0x24"),(10000,"0x25"),(25000,"0x26"),(100000,"0x27"),(250000,"0x28"),(10**6,"0x29"),(2500000,"0x2a"),(10**7,"0x2b"))
HS="/run/ptp-gm/holdover.json"
def hold_estimate(tab,age):
    """Largest time error to expect `age` seconds after the last pulse, in ns.
    tab: {seconds: ns} from the drift helper, measured on the last hours. Without it: a cautious fixed line."""
    pts=sorted((int(k),float(v)) for k,v in (tab or {}).items())
    if len(pts)<2: return 200+150*max(age,0)
    pts=[(0,100.0)]+pts
    for (a,x),(b,y) in zip(pts,pts[1:]):
        if age<=b: return max(100.0,x+(y-x)*(age-a)/(b-a))
    (a,x),(b,y)=pts[-2:]; return y+max(0.0,(y-x)/(b-a))*(age-b)
def accuracy(ns,floor):
    """Smallest PTP accuracy code that covers ns, never better than the code used while locked."""
    c=next((c for lim,c in ACC if ns<=lim),"0x2b"); return c if int(c,16)>int(floor,16) else floor
def helper_table(src,now):
    try: d=json.load(open(HS))
    except (OSError,ValueError): return None
    if now-d.get("t",0)>120: return None
    return (d.get("bound_ns") or {}).get("learned" if src==2 else "fixed")
def main():
    est=0.0; boot=None; good=0; once=False; sent=None; pid0=None; ntp=False; tn=0; mt=None; cfg=G.load(); state=None; retry=0; sim0=0; quiet=0
    while True:
        t=time.monotonic()
        try:
            m=os.stat(G.PATH).st_mtime_ns
            if m!=mt: mt=m; cfg=G.load()
        except OSError: pass
        age=rd("pulse_age_s",-1); raw=rd("phc_off_ns",10**9); sim=rd("sim_offset_ns",0); off=abs(raw)
        tol=max(3,cfg["clock"].get("hold_quiet_s",3)); hold=max(cfg["clock"]["hold_max_s"],tol)   # tol: a loss this short is not announced
        try: st=open(P+"steer_phc").read().strip()=="Y"
        except OSError: st=False
        if sim!=sim0: sim0=sim; quiet=t+3
        # a simulated offset counts as a real error for what is announced, but not as a steering fault
        ok=st and 0<=age<=tol and off<1000; servo=st and 0<=age<=3 and (abs(raw-sim)<1000 or t<quiet)
        good=good+1 if servo else 0
        if t>=tn: tn=t+(10 if ntp else 2); ntp="Normal" in run(["chronyc","-n","tracking"])   # seconds numbered by GPS/NTP
        if boot is None: boot=t+15
        if not once and good and t<boot:
            # just started while the clock follows GPS: say nothing until that is confirmed, so a restart of this guard is not announced as a loss
            time.sleep(max(.1,1-(time.monotonic()-t))); continue
        if good>=10 and ntp: want="locked" if ok else "lost"; once=True
        elif once and st and 0<=age<=hold and (off<1000 or age>3): want="locked" if state=="locked" and ok else "holdover"
        else: want="lost"; once=False
        p=cfg["ptp"]; coast=want=="holdover" or (want=="locked" and age>3)     # running on the model, announced or tolerated
        if coast:
            # what the clock may have drifted by now; it never shrinks while the pulses are away
            est=max(est,hold_estimate(helper_table(rd("coast_src",1),time.time()),age)); lim=cfg["clock"].get("hold_max_ns",0)
            if lim and est>lim: want="lost"; once=False; coast=False
        else: est=0.0
        state=want
        a=dict(cls=p["class_"+want],acc=accuracy(est,p["accuracy"]) if coast else p["accuracy"] if want=="locked" else "0xfe",var="0x4e5d",utc=37,l61=0,l59=0,tr=int(want!="lost"),src="0x20" if want!="lost" else "0xa0")
        ov=None
        try:
            ov=json.load(open(OV))
            if ov.get("until",0)<time.time(): ov=None
        except (OSError,ValueError): pass
        if ov: a.update({k:v for k,v in ov["set"].items() if k in a})
        pid=run(["pidof","ptp4l"]).strip(); tup=(tuple(a.values()),p["domain"],p["profile"],pid)
        if pid and tup!=sent and t>=retry:
            o=run(G.pmc_args(cfg)+["SET GRANDMASTER_SETTINGS_NP clockClass %(cls)d clockAccuracy %(acc)s offsetScaledLogVariance %(var)s currentUtcOffset %(utc)d leap61 %(l61)d leap59 %(l59)d currentUtcOffsetValid 1 ptpTimescale 1 timeTraceable %(tr)d frequencyTraceable %(tr)d timeSource %(src)s"%a])
            if "RESPONSE" in o:
                print("announcing clockClass %d%s (%s, pulse age %d s, offset %d ns%s)"%(a["cls"]," by scenario" if ov else "",want,age,off,", accuracy %s for an expected error up to %d ns"%(a["acc"],est) if coast else ""),flush=True); sent=tup
            else: retry=t+2
        try: G.write(ST,json.dumps({"state":want,"announced":a,"override":bool(ov),"hold_est_ns":round(est) if coast else None,"tolerated":coast and want=="locked","t":time.time()}))
        except OSError: pass
        time.sleep(max(.1,1-(time.monotonic()-t)))
if __name__=="__main__": main()
