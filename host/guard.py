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
def main():
    good=0; once=False; sent=None; pid0=None; ntp=False; tn=0; mt=None; cfg=G.load(); state=None; retry=0; sim0=0; quiet=0
    while True:
        t=time.monotonic()
        try:
            m=os.stat(G.PATH).st_mtime_ns
            if m!=mt: mt=m; cfg=G.load()
        except OSError: pass
        age=rd("pulse_age_s",-1); raw=rd("phc_off_ns",10**9); sim=rd("sim_offset_ns",0); off=abs(raw); hold=cfg["clock"]["hold_max_s"]
        try: st=open(P+"steer_phc").read().strip()=="Y"
        except OSError: st=False
        if sim!=sim0: sim0=sim; quiet=t+3
        # a simulated offset counts as a real error for what is announced, but not as a steering fault
        ok=st and 0<=age<=3 and off<1000; servo=st and 0<=age<=3 and (abs(raw-sim)<1000 or t<quiet)
        good=good+1 if servo else 0
        if t>=tn: tn=t+(10 if ntp else 2); ntp="Normal" in run(["chronyc","-n","tracking"])   # seconds numbered by GPS/NTP
        if good>=10 and ntp: want="locked" if ok else "lost"; once=True
        elif once and st and 0<=age<=hold and (off<1000 or age>3): want="locked" if state=="locked" and ok else "holdover"
        else: want="lost"; once=False
        state=want; p=cfg["ptp"]
        a=dict(cls=p["class_"+want],acc=p["accuracy"] if want=="locked" else "0x25" if want=="holdover" else "0xfe",var="0x4e5d",utc=37,l61=0,l59=0,tr=int(want!="lost"),src="0x20" if want!="lost" else "0xa0")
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
                print("announcing clockClass %d%s (%s, pulse age %d s, offset %d ns)"%(a["cls"]," by scenario" if ov else "",want,age,off),flush=True); sent=tup
            else: retry=t+2
        try: G.write(ST,json.dumps({"state":want,"announced":a,"override":bool(ov),"t":time.time()}))
        except OSError: pass
        time.sleep(max(.1,1-(time.monotonic()-t)))
if __name__=="__main__": main()
