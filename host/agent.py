#!/usr/bin/env python3
"""Host side of the grandmaster web page. Listens on a Unix socket, reports status and
applies only the settings listed in gmconfig.SCHEMA."""
import os,sys; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import json,os,socket,socketserver,subprocess,threading,time,re,statistics as st
from http.server import BaseHTTPRequestHandler
from collections import deque
import gmconfig as G, scenarios as Z
import math
P="/sys/module/pps_rp1_poll/parameters/"; SOCK="/run/ptp-gm-web/agent.sock"; GID=10001
OV="/run/ptp-gm/override.json"; GS="/run/ptp-gm/guard.json"
KNOWN="/etc/ptp-gm/clients.json"; RX="/run/ptp-gm/receiver.json"; PTPCONF="/etc/linuxptp/ptp4l-gm.conf"
lock=threading.Lock(); cfg=G.load()
sec_hist=deque(maxlen=3700); min_hist=deque(maxlen=1500); minute=[]
state={"gps":{},"ptp":{},"ntp":{},"services":{},"clients":{},"masters":{}}
events=deque(maxlen=500); evn=0
def event(kind,text):
    global evn
    evn+=1; events.append({"n":evn,"t":time.time(),"kind":kind,"text":text}); print(kind+":",text,flush=True)
def jr(p):
    try: return json.load(open(p))
    except (OSError,ValueError): return None
def rd(n):
    try: return open(P+n).read().strip()
    except OSError: return None
def num(n):
    v=rd(n)
    try: return int(v)
    except (TypeError,ValueError): return None
def run(*a,t=8):
    try: return subprocess.run(a,capture_output=True,text=True,timeout=t)
    except (OSError,subprocess.TimeoutExpired): return subprocess.CompletedProcess(a,1,"","")
def temp():
    try: return int(open("/sys/class/thermal/thermal_zone0/temp").read())/1000
    except OSError: return None

def agg(m):
    o=[x[1] for x in m if x[1] is not None]; f=[x[2] for x in m if x[2] is not None]; c=[x[3] for x in m if x[3] is not None]
    r=lambda v,k:round(st.mean(v),k) if v else None
    # time, mean, freq, temp, min, max, sum of squares / n, n
    return [m[0][0]//60*60,r(o,1),r(f,0),r(c,1),min(o) if o else None,max(o) if o else None,
            round(sum(x*x for x in o)/len(o),1) if o else None,len(o)]
def add(x):
    sec_hist.append(x)
    if minute and minute[0][0]//60!=x[0]//60: min_hist.append(agg(minute)); minute.clear()
    minute.append(x)
def seed():
    """Fill the charts from the module's own log after a restart of this agent."""
    try: rows=[l.split() for l in open("/sys/kernel/debug/pps_rp1_poll/log") if l[0]!="#"]
    except OSError: return
    now=time.time()
    for r in rows:
        t=round(int(r[0])/1e9); q=int(r[9]) if len(r)>9 else 0
        if now-4200<t<=now and abs(int(r[7]))<10**6: add([t,int(r[7])+(round(q/1000) if abs(q)<10**6 else 0),int(r[8]),None])
def sampler():
    lastp=None
    while True:
        # shortly after the pulse has been handled
        time.sleep(1.15-time.time()%1 if time.time()%1>.1 else .15-time.time()%1)
        p=num("pulses"); ok=p is not None and p!=lastp; lastp=p; t=temp()
        with lock: add([int(time.time()),num("phc_off_ns") if ok else None,num("phc_freq_ppb"),round(t,1) if t else None])

def gps():
    while True:
        try:
            s=socket.create_connection(("127.0.0.1",2947),5); s.settimeout(15); s.sendall(b'?WATCH={"enable":true,"json":true};\n')
            for l in s.makefile("r",errors="replace"):
                try: d=json.loads(l)
                except ValueError: continue
                g=state["gps"]
                if d.get("class")=="TPV":
                    g.update(mode=d.get("mode",0),lat=d.get("lat"),lon=d.get("lon"),alt=d.get("altMSL"),t=time.time())
                elif d.get("class")=="SKY" and "satellites" in d:
                    g["sats"]=[{"id":x.get("PRN"),"sys":{0:"GPS",1:"SBAS",6:"GLONASS",5:"QZSS"}.get(x.get("gnssid"),"GNSS"),"az":x.get("az"),"el":x.get("el"),"ss":x.get("ss",0),"used":bool(x.get("used"))} for x in d["satellites"]]
                    g["sky_t"]=time.time()
        except OSError: pass
        time.sleep(3)

def slow():
    n=0
    while True:
        for u in ("chrony","gpsd","ptp4l-gm","ptp-gm-guard","ubx-timing"): state["services"][u]=run("systemctl","is-active",u).stdout.strip() or "unknown"
        # -d: the management client must use the server's domain
        o=run(*G.pmc_args(cfg),"GET GRANDMASTER_SETTINGS_NP","GET PORT_DATA_SET","GET PORT_STATS_NP","GET PRIORITY1","GET PRIORITY2","GET DOMAIN").stdout
        k=dict(re.findall(r"^\s+(\w+)\s+(\S+)\s*$",o,re.M)); i=lambda x:int(k[x]) if re.fullmatch(r"-?\d+",k.get(x,"")) else None
        new={"class":i("clockClass"),"accuracy":k.get("clockAccuracy"),"port":k.get("portState"),"utc_offset":i("currentUtcOffset"),
             "identity":k.get("portIdentity"),"sync_tx":i("tx_Sync"),"announce_tx":i("tx_Announce"),"priority1":i("priority1"),"priority2":i("priority2"),"delay_req":i("rx_Delay_Req"),"pdelay_req":i("rx_Pdelay_Req"),"t":time.time(),"ports":dict(zip(ptp_ifaces(),re.findall(r"portState\s+(\S+)",o)))}
        req=(new["delay_req"] or 0)+(new["pdelay_req"] or 0); old=state["ptp"]
        new["client_t"]=time.time() if old.get("req") is not None and req>old["req"] else old.get("client_t"); new["req"]=req
        state["ptp"]=new
        c=run("chronyc","-c","tracking").stdout.strip().split(",")
        if len(c)>=14: state["ntp"]={"source":c[1],"stratum":int(c[2]),"offset_ns":round(float(c[4])*1e9),"leap":c[13]}
        try: r=json.load(open(RX))
        except (OSError,ValueError): r=None
        state["receiver"]=r
        gu=jr(GS) or {}; now=(gu.get("state"),(gu.get("announced") or {}).get("cls"),bool(gu.get("tolerated"))); old=state.get("gkey")
        if gu and now!=old:
            if old: event("clock","%s, announcing class %s%s"%("GPS pulse missing, tolerated: running on the drift model" if now[2] else {"locked":"Locked to GPS","holdover":"Holdover","lost":"Not locked"}.get(now[0],now[0]),now[1]," (by scenario)" if gu.get("override") else ""))
            state["gkey"]=now
        sv=dict(state["services"]); osv=state.get("svkey",{})
        for u in sv:
            if u in osv and osv[u]!=sv[u]: event("service","%s is now %s"%(u,sv[u]))
        state["svkey"]=sv; state["guard"]=gu
        hp=jr("/run/ptp-gm/holdover.json") or {}
        state["holdover"]={"state":hp.get("state"),"bound_ns":hp.get("bound_ns") or {},"learned":hp.get("learned"),"src":num("coast_src"),"weights":hp.get("weights"),"residual_ppb":hp.get("residual_ppb"),"rows":hp.get("rows"),"samples":hp.get("samples"),"memory_min":hp.get("memory_min"),"writing":hp.get("writing")} if time.time()-hp.get("t",0)<120 else None
        time.sleep(2)

def apply_clock(c):
    v=c["clock"]; bad=[]
    for k,n in (("gain_permille",)*2,("qerr_comp",)*2,("temp_comp",)*2,("learn_comp","ext_comp")):
        if n=="ext_comp" and not os.path.exists(P+n): continue      # module from before the learned model
        try: open(P+n,"w").write(str(int(v[k])))
        except OSError as e: bad.append("%s: %s"%(k,e.strerror))
    G.write("/etc/modprobe.d/pps-rp1-poll.conf","# written by ptp-gm-agent\noptions pps_rp1_poll mode=2 steer_phc=1 gain_permille=%d qerr_comp=%d temp_comp=%d ext_comp=%d\n"%(v["gain_permille"],v["qerr_comp"],v["temp_comp"],v["learn_comp"]))
    if bad: raise RuntimeError("the clock module did not accept "+"; ".join(bad))

def ptp_ifaces(c=None):
    """Selected PTP interfaces that exist right now."""
    return [i for i in (c or cfg)["interfaces"]["ptp"] if os.path.exists("/sys/class/net/"+i)]
def carrier(i):
    try: return open("/sys/class/net/%s/operstate"%i).read().strip()=="up"
    except OSError: return False
def iface_list():
    """Wired, wireless and VLAN interfaces with what they can do. Docker and other virtual ones are left out."""
    try: ad={x["ifname"]:[a["local"] for a in x["addr_info"] if a.get("scope")=="global"] for x in json.loads(run("ip","-j","addr").stdout)}
    except (ValueError,KeyError): ad={}
    want=re.sub(r"\D","",rd("phc_dev") or "ptp0"); out=[]
    try: names=sorted(os.listdir("/sys/class/net"))
    except OSError: names=[]
    for n in names:
        p="/sys/class/net/"+n; vlan=os.path.exists("/proc/net/vlan/"+n)
        if not vlan and not os.path.exists(p+"/device"): continue
        t=run("ethtool","-T",n).stdout; m=re.search(r"(?:Hardware timestamp provider index|PTP Hardware Clock): (\d+)",t)
        if not m: why="It cannot timestamp packets in hardware."
        elif m[1]!=want: why="It has its own clock, which is not steered by GPS."
        elif "hardware-transmit" not in t: why="It cannot timestamp sent packets in hardware."
        else: why=None
        try: mac=open(p+"/address").read().strip()
        except OSError: mac=None
        out.append({"name":n,"kind":"VLAN" if vlan else "Wi-Fi" if os.path.exists(p+"/wireless") or os.path.exists(p+"/phy80211") else "Wired","up":carrier(n),"addrs":ad.get(n,[]),"mac":mac,"ptp_ok":why is None,"why":why})
    for n in sorted(set(cfg["interfaces"]["ptp"]+cfg["interfaces"]["ntp"])-{x["name"] for x in out}):
        out.append({"name":n,"kind":"Missing","up":False,"addrs":[],"mac":None,"ptp_ok":n in cfg["interfaces"]["ptp"],"why":None if n in cfg["interfaces"]["ptp"] else "Not connected."})
    return out
def ntp_apply(c):
    """chrony filters by client address, so the interface choice is enforced by a small firewall table of our own.
    chrony itself starts closed and is only opened once that table is in place."""
    ifs=c["interfaces"]["ntp"]
    t="table inet ptp_gm\ndelete table inet ptp_gm\ntable inet ptp_gm {\n chain input {\n  type filter hook input priority -10; policy accept;\n  udp dport 123 iifname != { %s } drop\n }\n}\n"%", ".join('"%s"'%i for i in ["lo"]+ifs)
    try: r=subprocess.run(["nft","-f","-"],input=t,capture_output=True,text=True,timeout=10); ok=r.returncode==0
    except (OSError,subprocess.TimeoutExpired): ok=False
    o=run("chronyc","allow" if ok and ifs else "deny","all").stdout
    if not ok: raise RuntimeError("the firewall rule for NTP could not be set, so NTP service was switched off")
    if "200 OK" not in o: raise RuntimeError("chrony did not accept the NTP change")
def keeper():
    """Put things back after a chrony restart, a flushed firewall or an adapter that comes and goes."""
    while True:
        time.sleep(15)
        try:
            with apply_lock:
                want=bool(cfg["interfaces"]["ntp"]); is_=run("chronyc","accheck","192.0.2.1").stdout; tab=run("nft","list","table","inet","ptp_gm").stdout
                if "208" in is_ or "209" in is_:
                    if ("208" in is_)!=want or not all('"%s"'%i in tab for i in cfg["interfaces"]["ntp"]) or "dport 123" not in tab: ntp_apply(cfg); print("NTP service rule restored",flush=True)
                if not runner.active and cfg["ptp"]["enabled"] and ptp_ifaces() and open(PTPCONF).read()!=ptp_conf(cfg): print("PTP interfaces changed",flush=True); apply_ptp(cfg)
        except (OSError,RuntimeError) as e: print("keeper:",e,flush=True)

def ptp_conf(c):
    v=c["ptp"]
    o=[("time_stamping","onestep" if v["one_step"] else "hardware"),("serverOnly",1),("priority1",v["priority1"]),("priority2",v["priority2"]),("domainNumber",v["domain"]),
       ("clockClass",248),("clockAccuracy","0xFE"),("offsetScaledLogVariance","0x4E5D"),("timeSource","0xA0"),("utc_offset",37),("leapfile","/usr/share/zoneinfo/leap-seconds.list"),
       ("network_transport",v["transport"]),("delay_mechanism",v["delay"]),("logSyncInterval",v["log_sync"]),("logAnnounceInterval",v["log_announce"]),
       ("logMinDelayReqInterval",v["log_delay_req"]),("logMinPdelayReqInterval",v["log_delay_req"]),("announceReceiptTimeout",v["announce_timeout"]),
       ("path_trace_enabled",int(v["path_trace"])),("tx_timestamp_timeout",100),("logging_level",6),("summary_interval",4),("egressLatency",v["egress_ns"]),("ingressLatency",v["ingress_ns"])]
    if v["transport"]=="L2": o+=[("ptp_dst_mac",v["l2_mac"])]
    else: o+=[("udp_ttl",v["ttl"]),("dscp_event",v["dscp_event"]),("dscp_general",v["dscp_general"])]
    if v["unicast"]: o+=[("unicast_listen",1)]
    if not v["multicast"]: o+=[("inhibit_multicast_service",1)]
    if v["profile"] in ("g8275.1","g8275.2"): o+=[("dataset_comparison","G.8275.x"),("G.8275.defaultDS.localPriority",v["local_priority"])]
    if v["profile"]=="8021as": o+=[("gmCapable",1),("transportSpecific","0x1"),("follow_up_info",1),("assume_two_step",1),("neighborPropDelayThresh",800),("min_neighbor_prop_delay",-20000000),("syncReceiptTimeout",3)]
    ex=G.extra(v["extra"]); names={k for k,_ in ex}
    o=[x for x in o if x[0] not in names]+ex
    return "# PTP grandmaster, written by ptp-gm-agent: change it on the web page.\n# profile: %s\n[global]\n%s\n%s"%(G.PROFILES[v["profile"]]["name"],"".join("%-32s%s\n"%x for x in o),"".join("[%s]\n"%i for i in ptp_ifaces(c)))
def ptp_up():
    for _ in range(12):
        time.sleep(1)
        a=run("systemctl","show","-p","ActiveState,NRestarts,ExecMainStartTimestampMonotonic","ptp4l-gm").stdout
        o=run(*G.pmc_args(cfg),"GET PORT_DATA_SET").stdout
        sts=re.findall(r"portState\s+(\S+)",o); ifs=ptp_ifaces()
        # a port without a cable reports a fault: that is not a reason to reject the settings
        if "ActiveState=active" in a and len(sts)==len(ifs) and all(x in ("MASTER","GRAND_MASTER","PASSIVE") or not carrier(i) for x,i in zip(sts,ifs)): return True
    return False
def apply_ptp(c):
    global cfg
    v=c["ptp"]
    if not v["enabled"] or not ptp_ifaces(c):
        G.write(PTPCONF,ptp_conf(c)); run("systemctl","disable","--now","ptp4l-gm",t=20)
        if run("systemctl","is-active","ptp4l-gm").stdout.strip()=="active": raise RuntimeError("the PTP server did not stop")
        return
    old=open(PTPCONF).read(); new=ptp_conf(c)
    active=run("systemctl","is-active","ptp4l-gm").stdout.strip()=="active"
    if old==new and active: return
    prev=cfg; G.write(PTPCONF,new); cfg=c
    run("systemctl","enable","ptp4l-gm",t=20); run("systemctl","restart","ptp4l-gm",t=20)
    if not ptp_up():
        l=[x for x in run("journalctl","-u","ptp4l-gm","-n","30","-o","cat","--no-pager").stdout.splitlines() if re.search("fail|error|invalid|not support|unsupport|unknown|FAULT",x,re.I) and "systemd" not in x and "Failed with result" not in x]
        why=re.sub(r"^ptp4l\[[\d.]+\]:\s*(\[[^]]*\])?\s*","",l[-1])[:200] if l else ""
        cfg=prev; G.write(PTPCONF,old); run("systemctl","restart" if active else "stop","ptp4l-gm",t=20)
        if not active: run("systemctl","disable","ptp4l-gm",t=20)
        raise RuntimeError("LinuxPTP did not start with these settings, so the previous ones were restored."+(" It said: "+why if why else ""))

apply_lock=threading.Lock()
def settings(sec,vals):
    global cfg
    with apply_lock:
        vals=G.check(sec,vals); c=json.loads(json.dumps(cfg)); c[sec].update(vals); old=cfg
        if sec=="antenna":
            c["antenna"]["confirmed"]=True
        if sec=="clock":
            try: apply_clock(c)
            except RuntimeError: 
                try: apply_clock(old)
                except RuntimeError: pass
                raise
        elif sec=="ptp":
            if runner.active: raise ValueError("stop the running scenario before changing PTP settings")
            G.check_ptp(c["ptp"])
            apply_ptp(c)
        elif sec=="interfaces":
            have={x["name"]:x for x in iface_list()}
            for i in c["interfaces"]["ptp"]:
                if i not in old["interfaces"]["ptp"] and not have.get(i,{}).get("ptp_ok"): raise ValueError("%s cannot serve PTP. %s"%(i,have[i]["why"] if i in have else "There is no such interface."))
            for i in c["interfaces"]["ntp"]:
                if i not in have: raise ValueError("there is no interface "+i)
            if c["interfaces"]["ptp"]!=old["interfaces"]["ptp"]:
                if runner.active: raise ValueError("stop the running scenario before changing the PTP interfaces")
                apply_ptp(c)
            ntp_apply(c)
        G.save(c); cfg=c      # ubx-timing picks the antenna settings up from the file
        ch=["%s = %s"%(k,v) for k,v in vals.items() if old[sec][k]!=v and k!="extra"]+(["extra options"] if sec=="ptp" and old[sec]["extra"]!=c[sec]["extra"] else [])
        event("settings",sec+": "+(", ".join(ch) or "applied without changes"))

def wr(n,v):
    try: open(P+n,"w").write(str(v)); return True
    except OSError: return False
class Runner:
    """Plays one scenario at a time and always returns the clock to normal."""
    def __init__(self): self.active=None; self.stop_ev=threading.Event(); self.marks=deque(maxlen=200); self.lock=threading.Lock()
    def start(self,sc):
        sc=Z.clean(sc)
        with apply_lock, self.lock:
            if self.active: raise ValueError("a scenario is already running")
            gu=jr(GS) or {}
            if gu.get("state")!="locked" or time.time()-gu.get("t",0)>10: raise ValueError("the clock must be locked to GPS before a scenario starts")
            if not cfg["ptp"]["enabled"] or not ptp_ifaces(): raise ValueError("no interface serves PTP")
            if rd("sim_offset_ns") is None: raise ValueError("the loaded clock module has no simulation support")
            self.stop_ev=threading.Event()
            self.active={"name":sc["name"],"steps":sc["steps"],"repeat":sc["repeat"],"round":1,"step":0,"start":time.time(),"total":sum(x["dur"] for x in sc["steps"])*sc["repeat"]}
        threading.Thread(target=self.play,args=(sc,),daemon=True).start()
    def stop(self):
        self.stop_ev.set()
    def prio(self,s):
        p=cfg["ptp"]
        for n in ("priority1","priority2"):
            v=s[n] if s and s[n] is not None else p[n]
            if self.pr.get(n,p[n])!=v:
                if "RESPONSE" in run(*G.pmc_args(cfg),"SET %s %d"%(n.upper(),v)).stdout: self.pr[n]=v
    def ptp(self,up):
        if up!=self.up: run("systemctl","start" if up else "stop","ptp4l-gm",t=20); self.up=up; self.pr={}
    def play(self,sc):
        self.pr={}; self.up=True; err=None
        event("scenario","started: "+sc["name"])
        try:
            for rnd in range(1,sc["repeat"]+1):
                for n,s in enumerate(sc["steps"]):
                    if self.stop_ev.is_set(): return
                    t0=time.time(); self.active.update(round=rnd,step=n,step_start=t0,step_end=t0+s["dur"])
                    self.marks.append({"a":t0,"b":t0+s["dur"],"label":s["label"] or "step %d"%(n+1)})
                    event("scenario","step %d: %s"%(n+1,s["label"] or "no name"))
                    self.one(s,t0)
                    self.marks[-1]["b"]=min(time.time(),t0+s["dur"])
        except Exception as e: err=e
        finally:
            self.restore(); why="stopped" if self.stop_ev.is_set() else "finished"
            event("scenario","%s: %s"%("failed (%s)"%err if err else why,sc["name"])); self.active=None
    def one(self,s,t0):
        o=Z.override(s); end=t0+s["dur"]
        if o: G.write(OV,json.dumps({"until":end+3,"set":o}))
        else:
            try: os.unlink(OV)
            except FileNotFoundError: pass
        wr("coast_test",int(s["gps_loss"])); self.ptp(not s["outage"])
        base=num("sim_offset_ns") or 0
        wr("sim_rate_ppb",s["freq_ppb"])   # before the jump, so that an old ramp adds nothing after it
        if s["phase_ns"] is not None: wr("sim_goto_ns",s["phase_ns"]); base=s["phase_ns"]
        while True:
            if not s["outage"]: self.prio(s)
            left=end-time.time()
            if left<=0 or self.stop_ev.wait(min(left,1.0)): break
            if s["wander_ns"]:
                # aim for the sine one pulse ahead; the rate set now acts from the next pulse on
                f=lambda t:s["wander_ns"]*math.sin(2*math.pi*t/s["wander_s"])
                now=time.time()-t0; cur=(num("sim_offset_ns") or 0)-base; r0=num("sim_rate_ppb") or 0
                wr("sim_rate_ppb",round(max(-1e5,min(1e5,f(now+2)-cur-r0))) if now+2<s["dur"] else 0)
    def restore(self):
        wr("sim_rate_ppb",0); wr("coast_test",0); wr("sim_reset",1)
        try: os.unlink(OV)
        except FileNotFoundError: pass
        if not self.up: self.ptp(True)
        else: self.prio(None)
runner=Runner()
def scenario_list(): return [dict(x,builtin=True) for x in Z.BUILTIN]+[dict(x,builtin=False) for x in Z.load()]
def scenario_save(sc):
    sc=Z.clean(sc); l=Z.load()
    if sc["name"] in [b["name"] for b in Z.BUILTIN]: raise ValueError("this name belongs to a built-in scenario, choose another")
    l=[x for x in l if x["name"]!=sc["name"]]+[sc]
    if len(l)>100: raise ValueError("no more than 100 saved scenarios")
    G.write(Z.PATH,json.dumps(l,indent=1)); event("scenario","saved: "+sc["name"])
def scenario_delete(name):
    l=Z.load(); n=[x for x in l if x["name"]!=name]
    if len(l)==len(n): raise ValueError("no saved scenario with this name")
    G.write(Z.PATH,json.dumps(n,indent=1)); event("scenario","deleted: "+str(name))

def fresh_entry(key,now): return {"id":key,"first":now,"last":now,"n":0,"rate":0,"win":[now,0],"hist":deque(maxlen=360)}
def known_load():
    d=jr(KNOWN)
    for k,v in (d.items() if isinstance(d,dict) else []):
        if re.fullmatch(r"[0-9a-f]{16}-\d+",k) and isinstance(v,dict):
            e=fresh_entry(k,0); e.update({a:v[a] for a in ("name","addr","mac","via","domain","first","last") if a in v}); state["clients"][k]=e
def known_save():
    with lock: d={k:{a:e[a] for a in ("name","addr","mac","via","domain","first","last") if a in e} for k,e in state["clients"].items()}
    G.write(KNOWN,json.dumps(d,indent=1))
MODES={"SLAVE":"following","UNCALIBRATED":"acquiring","LISTENING":"listening","FAULTY":"faulty","DISABLED":"faulty","PASSIVE":"passive","INITIALIZING":"acquiring","PRE_MASTER":"master","MASTER":"master","GRAND_MASTER":"master"}
def client_state(e,now,own):
    """One word for the page. Only a report from the device itself can say that it is locked."""
    if now-e["last"]>600: return "offline"
    if now-e["last"]>30: return "silent"
    r=e.get("rep")
    if not r or now-r["t"]>35: return "requesting"
    if not r.get("port") and r.get("parent"):
        # No port state, but it names its parent (some boundary clocks answer the port question wrongly).
        if r["parent"]!=own: return "other"
        return "following" if r.get("offset") is not None and abs(r["offset"])<1000 else "acquiring"
    s=MODES.get(r.get("port"),"requesting")
    if s=="following" and r.get("gm") and r["gm"]!=own: return "other"
    return s
def own_id(): return (state["ptp"].get("identity") or "").split("-")[0].replace(".","")
def client_list():
    now=time.time(); own=own_id()
    with lock: return [dict({a:b for a,b in e.items() if a not in ("win","hist")},state=client_state(e,now,own)) for e in state["clients"].values()]
def parse_reports(text,own):
    """pmc output -> {clock identity: {field: value, ports: {port number: state}}}"""
    out={}; cur=None
    for l in text.splitlines():
        m=re.match(r"\s*([0-9a-f]{6}\.[0-9a-f]{4}\.[0-9a-f]{6})-(\d+) seq \d+ RESPONSE MANAGEMENT (\w+)",l)
        if m:
            c=m[1].replace(".",""); cur=None if c==own else out.setdefault(c,{"ports":{}}); continue
        if re.match(r"\s*(sending:|[0-9a-f]{6}\.[0-9a-f]{4}\.[0-9a-f]{6}-\d+ seq)",l): cur=None; continue
        f=l.split(None,1)
        if cur is None or len(f)<2: continue
        k,v=f[0],f[1].strip()
        if k=="portIdentity": cur["_p"]=v.rsplit("-",1)[-1]
        elif k=="portState": cur["ports"][cur.get("_p","1")]=v
        else: cur[k]=v
    return out
def asker():
    """Ask every PTP device on the wired network for its state, with read-only management messages."""
    last_save=0
    while True:
        time.sleep(10)
        try:
            c=cfg; own=own_id()
            if c["clients"]["query"] and c["ptp"]["enabled"] and own:
                rep={}
                for i in ptp_ifaces():
                    a=G.pmc_args(c); a[1:4]=[{"UDPv4":"-4","UDPv6":"-6","L2":"-2"}[c["ptp"]["transport"]],"-i",i,"-f",PTPCONF,"-b","2","-z"]      # -z: GET without a body, as the standard says; a strict boundary clock refuses the other form
                    for x,r in parse_reports(run(*a,"GET PORT_DATA_SET","GET CURRENT_DATA_SET","GET PARENT_DATA_SET").stdout,own).items(): r["_i"]=i; rep.setdefault(x,r)
                now=time.time()
                fl=lambda x:float(x) if x and re.fullmatch(r"-?[\d.]+(e[+-]?\d+)?",x) else None
                with lock:
                    for cid,r in rep.items():
                        ids=[k for k in state["clients"] if k.startswith(cid+"-")]
                        if not ids:
                            if any(k.startswith(cid+"-") for k in state["masters"]) or len(state["clients"])>=200: continue
                            ids=[cid+"-1"]; state["clients"][ids[0]]=fresh_entry(ids[0],now)
                        for k in ids:
                            e=state["clients"][k]; st_=r["ports"].get(k.split("-")[1]) or next(iter(r["ports"].values()),None)
                            if "SLAVE" in r["ports"].values() and st_ in ("MASTER","GRAND_MASTER","PASSIVE"): st_="SLAVE"   # boundary clock: show the side that follows
                            e["last"]=now; e.setdefault("iface",r["_i"]); e["rep"]={"t":now,"port":st_,"ports":r["ports"],"offset":fl(r.get("offsetFromMaster")),"delay":fl(r.get("meanPathDelay")),
                              "steps":int(r["stepsRemoved"]) if r.get("stepsRemoved","").isdigit() else None,"gm":(r.get("grandmasterIdentity") or "").replace(".","") or None,"gm_class":r.get("gm.ClockClass"),"parent":(r.get("parentPortIdentity") or "").split("-")[0].replace(".","") or None}
                            if (st_=="SLAVE" or (not st_ and e["rep"]["parent"]==own)) and e["rep"]["offset"] is not None: e["hist"].append([round(now),round(e["rep"]["offset"],1)])
            now=time.time(); ch=[]
            with lock:
                for e in state["clients"].values():
                    s=client_state(e,now,own)
                    if e.get("shown") is not None and s!=e["shown"]: ch.append((e.get("name") or e.get("addr") or e["id"],s))
                    e["shown"]=s
            for n,s in ch: event("client","%s: %s"%(n,{"following":"following this grandmaster","other":"following another grandmaster","acquiring":"acquiring","listening":"listening, no grandmaster selected","faulty":"port fault","passive":"passive","master":"acting as master itself","requesting":"active, does not report its state","silent":"went silent","offline":"offline"}[s]))
            if ch or (state["clients"] and now-last_save>300): last_save=now; known_save()
        except Exception as e: print("client query:",e,flush=True)
def ntp_clients():
    out=[]
    for l in run("chronyc","-n","-c","clients").stdout.splitlines():
        f=l.split(",")
        if len(f)>=6 and f[1].isdigit() and int(f[1]) and f[0] not in ("127.0.0.1","::1") and f[5].isdigit() and int(f[5])<86400: out.append({"addr":f[0],"n":int(f[1]),"drop":int(f[2]) if f[2].isdigit() else 0,"ago":int(f[5])})
    return sorted(out,key=lambda x:x["ago"])[:200]
def client_name(k,name):
    if not isinstance(name,str) or len(name.strip())>40 or not name.isprintable(): raise ValueError("a name can have up to 40 characters")
    with lock:
        if k not in state["clients"]: raise ValueError("this client is no longer listed")
        state["clients"][k]["name"]=name.strip()
    known_save()
def client_forget(k):
    with lock: e=state["clients"].pop(k,None)
    if e is None: raise ValueError("this client is no longer listed")
    known_save()

def id_mac(cid):
    """The MAC a clock identity was made from, or None if it was not made from one."""
    return ":".join(re.findall("..",cid[:6]+cid[10:])) if cid[6:10] in ("fffe","ffff") else None
def where(m,src,ip):
    """Address fields for the sender of a PTP message.

    A boundary clock passes management replies on with its own address and counts them (startingBoundaryHops).
    The sender address of such a reply belongs to that clock, not to the device that answered."""
    if m[0]&15==0xd and len(m)>46 and m[44]:
        mac=id_mac(m[20:28].hex()); return {"addr":mac,"mac":mac,"via":src}
    return {"addr":ip or src,"mac":src,"via":None}
def sniff(iface):
    """Who talks PTP on one interface: clients by their requests, other masters by their Announce messages."""
    import ctypes,struct
    while iface in ptp_ifaces():
        k=None
        try:
            code=subprocess.run(["tcpdump","-ddd","-i",iface,"ether proto 0x88f7 or udp dst port 319 or udp dst port 320"],capture_output=True,text=True,timeout=10).stdout.split("\n")
            ins=[tuple(map(int,l.split())) for l in code[1:] if l.strip()]
            if not ins: raise OSError("no packet filter")
            b=ctypes.create_string_buffer(b"".join(struct.pack("HBBI",*x) for x in ins))
            k=socket.socket(socket.AF_PACKET,socket.SOCK_RAW,socket.htons(3)); k.setsockopt(socket.SOL_SOCKET,26,struct.pack("HL",len(ins),ctypes.addressof(b))); k.setsockopt(263,8,1); k.bind((iface,0)); k.settimeout(5)
            while iface in ptp_ifaces():
                try: d,anc,_,a=k.recvmsg(2048,128)
                except TimeoutError: continue
                if a[2]==4: continue                      # our own packets
                # frames of a VLAN also show up on its parent interface: count them on the VLAN only
                if any(l==263 and t==8 and struct.unpack("I",x[:4])[0]&0x10 and struct.unpack("H",x[16:18])[0]&0xfff for l,t,x in anc): continue
                et=d[12:14]; src=":".join("%02x"%x for x in d[6:12])
                if et==b"\x88\xf7": m=d[14:]; ip=None
                elif et==b"\x08\x00": h=(d[14]&15)*4; m=d[14+h+8:]; ip=socket.inet_ntoa(d[26:30])
                elif et==b"\x86\xdd": m=d[62:]; ip=socket.inet_ntop(socket.AF_INET6,d[22:38])
                else: continue
                if len(m)<34 or m[1]&15!=2: continue
                typ=m[0]&15; cid=m[20:28].hex(); dom=m[4]; key=cid+"-%d"%struct.unpack(">H",m[28:30])[0]; now=time.time()
                kind="masters" if typ==0xb else "clients" if typ in (1,2,0xc) or (typ==0xd and len(m)>46 and m[46]&15==2 and key not in state["masters"]) else None
                if not kind or cid==own_id(): continue
                with lock:
                    t=state[kind]
                    if key not in t and len(t)>=200: continue
                    new=key not in t or (kind=="clients" and now-t[key]["last"]>600); e=t.setdefault(key,fresh_entry(key,now))
                    e.update(domain=dom,iface=iface,last=now); w=where(m,src,ip)
                    # a device that also sends us requests is a direct neighbour, keep the address seen there
                    if not w["via"] or now-e.get("req_t",0)>600: e.update(w)
                    if typ!=0xd: e["n"]+=1; e["win"][1]+=1; e["req_t"]=now
                    if now-e["win"][0]>=5: e["rate"]=round(e["win"][1]/(now-e["win"][0]),1); e["win"]=[now,0]
                    if kind=="masters" and len(m)>=64: e.update(p1=m[47],cls=m[48],acc="0x%02x"%m[49],p2=m[52],steps=struct.unpack(">H",m[61:63])[0])
                if new: event("network",("other grandmaster seen: " if kind=="masters" else "PTP client seen: ")+(e.get("name") or e.get("addr") or cid))
        except (OSError,subprocess.SubprocessError,struct.error) as e: print("sniffer %s:"%iface,e,flush=True); time.sleep(10)
        finally:
            if k: k.close()
def sniffer():
    th={}
    while True:
        for i in ptp_ifaces():
            if i not in th or not th[i].is_alive(): th[i]=threading.Thread(target=sniff,args=(i,),daemon=True); th[i].start()
        time.sleep(5)

def people(k):
    with lock: return [{a:b for a,b in e.items() if a not in ('win','hist')} for e in state[k].values() if time.time()-e['last']<600]
def status():
    with lock: last=sec_hist[-1] if sec_hist else None
    g=dict(state["gps"]); fresh=time.time()-g.pop("t",0)<10
    if not fresh: g["mode"]=0
    if time.time()-g.pop("sky_t",0)>30: g["sats"]=[]
    return {"now":time.time(),"sample":last,"uptime":float(open("/proc/uptime").read().split()[0]),
      "module":{"loaded":rd("mode") is not None,"pulse_age":num("pulse_age_s"),"offset":num("phc_off_ns"),"pulses":num("pulses"),"misses":num("misses"),"skipped":num("skipped"),
        "steps":num("phc_steps"),"qerr_used":num("qerr_used"),"qerr_missing":num("qerr_missing"),"qerr_comp":rd("qerr_comp")=="Y","temp_comp":rd("temp_comp")=="Y","gain":num("gain_permille")},
      "gps":g,"ptp":state["ptp"],"ntp":state["ntp"],"services":state["services"],"receiver":state.get("receiver"),"guard":state.get("guard"),"holdover":state.get("holdover"),"sim":{"offset":num("sim_offset_ns"),"rate":num("sim_rate_ppb"),"gps_loss":rd("coast_test")=="Y"},
      "run":runner.active,"marks":list(runner.marks),"event_n":evn,"clients":people("clients"),"masters":people("masters"),
      "settings":cfg,"ant_delay_ns":G.ant_delay_ns(cfg)}
def history(rng):
    with lock:
        if rng=="24h": return {"kind":"minute","rows":list(min_hist)+([agg(minute)] if minute else [])}
        n={"10m":600,"1h":3600}.get(rng,600); c=time.time()-n; return {"kind":"second","rows":[x for x in sec_hist if x[0]>=c]}

class H(BaseHTTPRequestHandler):
    timeout=30
    def log_message(self,*a): pass
    def address_string(self): return "web"
    def out(self,code,o):
        b=json.dumps(o,separators=(",",":")).encode(); self.send_response(code); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path=="/status": self.out(200,status())
        elif self.path.startswith("/history/"): self.out(200,history(self.path[9:]))
        elif self.path=="/clients": self.out(200,{"clients":client_list(),"ntp":ntp_clients(),"own":own_id(),"query":cfg["clients"]["query"]})
        elif self.path.startswith("/client/"):
            with lock: e=state["clients"].get(self.path[8:]); r=list(e["hist"]) if e else []
            self.out(200,{"rows":r})
        elif self.path=="/events": self.out(200,{"events":list(events)})
        elif self.path=="/interfaces": self.out(200,{"interfaces":iface_list()})
        elif self.path=="/scenarios": self.out(200,{"scenarios":scenario_list()})
        elif self.path=="/schema": self.out(200,{"profiles":G.PROFILES,"limits":{g:{k:[v[2],v[3]] if v[0] in (int,float) else list(v[2]) if v[0] is str and v[2] else None for k,v in f.items()} for g,f in G.SCHEMA.items()},"extra":sorted(G.EXTRA_OK)})
        elif self.path=="/ptp":
            o=run(*G.pmc_args(cfg),"GET DEFAULT_DATA_SET","GET CURRENT_DATA_SET","GET TIME_PROPERTIES_DATA_SET","GET GRANDMASTER_SETTINGS_NP","GET PORT_DATA_SET","GET PORT_STATS_NP").stdout
            try: conf=open(PTPCONF).read()
            except OSError: conf=""
            self.out(200,{"conf":conf,"live":o,"log":run("journalctl","-u","ptp4l-gm","-u","ptp-gm-guard","-n","100","-o","short","--no-pager","--no-hostname").stdout})
        else: self.out(404,{"error":"not found"})
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length") or 0)
            if not 0<n<=65536: raise ValueError("bad request size")
            d=json.loads(self.rfile.read(n))
            if not isinstance(d,dict): raise ValueError("bad request")
            if self.path=="/settings": settings(d.get("group"),d.get("values"))
            elif self.path=="/preview":
                c=json.loads(json.dumps(cfg)); c["ptp"].update(G.check("ptp",d.get("values"))); G.check_ptp(c["ptp"]); return self.out(200,{"conf":ptp_conf(c)})
            elif self.path=="/restart-ptp":
                if runner.active: raise ValueError("stop the running scenario first")
                with apply_lock:
                    if not cfg["ptp"]["enabled"]: raise ValueError("the PTP server is switched off")
                    run("systemctl","restart","ptp4l-gm",t=20); event("service","LinuxPTP restarted from the web page")
                    if not ptp_up(): raise RuntimeError("LinuxPTP did not come back, see its log")
            elif self.path=="/client/name": client_name(d.get("id"),d.get("name"))
            elif self.path=="/client/forget": client_forget(d.get("id"))
            elif self.path=="/scenario/run": runner.start(d.get("scenario"))
            elif self.path=="/scenario/stop": runner.stop()
            elif self.path=="/scenario/save": scenario_save(d.get("scenario"))
            elif self.path=="/scenario/delete": scenario_delete(d.get("name"))
            else: return self.out(404,{"error":"not found"})
            self.out(200,{"ok":True,"settings":cfg})
        except ValueError as e: self.out(400,{"error":str(e)})
        except (RuntimeError,OSError) as e: self.out(500,{"error":str(e)})
class S(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    daemon_threads=True
    def get_request(self): r,_=super().get_request(); return r,("web",0)
def init():
    """First installation: write the configuration files that do not exist yet."""
    if not os.path.exists(G.PATH): G.save(cfg)
    if not os.path.exists(PTPCONF): os.makedirs(os.path.dirname(PTPCONF),exist_ok=True); G.write(PTPCONF,ptp_conf(cfg))
def main():
    init()
    if rd("coast_test")=="Y" or num("sim_offset_ns") or num("sim_rate_ppb"): runner.up=True; runner.pr={}; runner.restore()
    try: os.unlink(OV)
    except FileNotFoundError: pass
    if cfg["ptp"]["enabled"] and ptp_ifaces() and run("systemctl","is-active","ptp4l-gm").stdout.strip()!="active": run("systemctl","start","ptp4l-gm",t=20)
    try: apply_clock(cfg)
    except RuntimeError as e: print(e,flush=True)
    try: ntp_apply(cfg)
    except RuntimeError as e: print(e,flush=True)
    seed(); known_load()
    for f in (sampler,gps,slow,sniffer,asker,keeper): threading.Thread(target=f,daemon=True).start()
    try: os.unlink(SOCK)
    except FileNotFoundError: pass
    s=S(SOCK,H); os.chown(SOCK,0,GID); os.chmod(SOCK,0o660); print("ready",flush=True); s.serve_forever()
if __name__=="__main__": init() if "--init" in sys.argv else main()
