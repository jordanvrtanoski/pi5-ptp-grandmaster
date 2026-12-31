"""Settings of the grandmaster: the only things the web page may change, with limits."""
import json,os,re,tempfile
DIR="/etc/ptp-gm"; PATH=DIR+"/config.json"
B=lambda d:(bool,d,None,None)
I=lambda d,a,b:(int,d,a,b)
F=lambda d,a,b:(float,d,a,b)
C=lambda d,*o:(str,d,o,None)
SCHEMA={
 "clock":{"gain_permille":I(600,100,900),"qerr_comp":B(True),"temp_comp":B(True),"learn_comp":B(True),"learn_memory_min":I(45,10,720),"hold_quiet_s":I(3,3,3600),"hold_max_s":I(30,5,3600),"hold_max_ns":I(0,0,1000000)},
 "antenna":{"cable_len_m":F(10.0,0,200),"cable_ns_per_m":F(5.0,3.3,7.0),"extra_ns":F(0.0,0,1000),
            "calib_ns":I(0,-100000,100000),"min_elev":I(5,0,40),"stationary":B(True),"utc_align":B(True),"confirmed":B(False)},
 "clients":{"query":B(True)},
 "interfaces":{"ptp":(list,["eth0"],None,16),"ntp":(list,["eth0"],None,16)},
 "ptp":{"enabled":B(True),"profile":C("default","default","g8275.1","g8275.2","g8265.1","8021as","custom"),
        "domain":I(0,0,255),"priority1":I(10,0,255),"priority2":I(10,0,255),"local_priority":I(128,1,255),
        "log_sync":I(0,-7,4),"log_announce":I(1,-4,4),"log_delay_req":I(0,-7,5),"announce_timeout":I(3,2,255),
        "transport":C("UDPv4","UDPv4","UDPv6","L2"),"delay":C("E2E","E2E","P2P"),"l2_mac":C("01:1B:19:00:00:00","01:1B:19:00:00:00","01:80:C2:00:00:0E"),
        "unicast":B(False),"multicast":B(True),"one_step":B(False),"path_trace":B(False),
        "ttl":I(1,1,255),"dscp_event":I(0,0,63),"dscp_general":I(0,0,63),"egress_ns":I(0,-100000,100000),"ingress_ns":I(0,-100000,100000),
        "class_locked":I(6,0,255),"class_holdover":I(7,0,255),"class_lost":I(248,0,255),"accuracy":C("0x23",*["0x%02x"%x for x in range(0x20,0x32)],"0xfe"),
        "extra":(str,"",None,2000)},
}
# Starting values of each profile. Fields in LOCK are fixed by the profile's standard.
PROFILES={
 "default":{"name":"IEEE 1588 default","note":"General purpose. Multicast over UDP, works with most clients.",
   "values":dict(domain=0,priority1=10,priority2=10,log_sync=0,log_announce=1,log_delay_req=0,announce_timeout=3,transport="UDPv4",delay="E2E",unicast=False,multicast=True,path_trace=False,class_locked=6,class_holdover=7,class_lost=248),"lock":{}},
 "g8275.1":{"name":"ITU-T G.8275.1","note":"Telecom phase/time with full timing support from the network (5G fronthaul and backhaul).",
   "values":dict(domain=24,priority1=128,priority2=128,local_priority=128,log_sync=-4,log_announce=-3,log_delay_req=-4,announce_timeout=3,transport="L2",delay="E2E",l2_mac="01:80:C2:00:00:0E",unicast=False,multicast=True,path_trace=False,class_locked=6,class_holdover=7,class_lost=248),
   "lock":{"transport":["L2"],"delay":["E2E"],"domain":[24,43],"priority1":[128,128],"unicast":[False]}},
 "g8275.2":{"name":"ITU-T G.8275.2","note":"Telecom phase/time with partial timing support. Clients request unicast service over IP.",
   "values":dict(domain=44,priority1=128,priority2=128,local_priority=128,log_sync=-4,log_announce=0,log_delay_req=-4,announce_timeout=3,transport="UDPv4",delay="E2E",unicast=True,multicast=False,ttl=64,path_trace=False,class_locked=6,class_holdover=7,class_lost=248),
   "lock":{"transport":["UDPv4","UDPv6"],"delay":["E2E"],"domain":[44,63],"priority1":[128,128],"unicast":[True]}},
 "g8265.1":{"name":"ITU-T G.8265.1","note":"Telecom frequency only. Clients request unicast service over IP. Clock class carries the SSM quality level (84 = PRC).",
   "values":dict(domain=4,priority1=128,priority2=128,log_sync=-4,log_announce=1,log_delay_req=-4,announce_timeout=3,transport="UDPv4",delay="E2E",unicast=True,multicast=False,ttl=64,path_trace=False,class_locked=84,class_holdover=90,class_lost=110),
   "lock":{"transport":["UDPv4","UDPv6"],"delay":["E2E"],"domain":[4,23],"unicast":[True]}},
 "8021as":{"name":"IEEE 802.1AS (gPTP)","note":"Time-sensitive networking. Every hop must support it. Peer delay over Ethernet.",
   "values":dict(domain=0,priority1=246,priority2=248,log_sync=-3,log_announce=0,log_delay_req=0,announce_timeout=3,transport="L2",delay="P2P",l2_mac="01:80:C2:00:00:0E",unicast=False,multicast=True,path_trace=True,one_step=False,class_locked=6,class_holdover=7,class_lost=248),
   "lock":{"transport":["L2"],"delay":["P2P"],"l2_mac":["01:80:C2:00:00:0E"],"unicast":[False],"one_step":[False]}},
 "custom":{"name":"Custom","note":"No profile rules. Any combination LinuxPTP accepts.","values":{},"lock":{}},
}
# further LinuxPTP options that may be typed in by hand: numbers or plain words only, no file or socket paths
EXTRA_OK=set("""G.8275.portDS.localPriority G.8275.defaultDS.localPriority allowedLostResponses assume_two_step check_fup_sync clock_class_threshold clock_type
delayAsymmetry delay_filter delay_filter_length delay_response_timeout fault_reset_interval follow_up_info freq_est_interval gmCapable hwts_filter ignore_source_id
ignore_transport_specific inhibit_announce inhibit_delay_req interface_rate_tlv logging_level maxStepsRemoved min_neighbor_prop_delay msg_interval_request neighborPropDelayThresh
net_sync_monitor offsetScaledLogVariance operLogPdelayReqInterval operLogSyncInterval power_profile.2011.grandmasterTimeInaccuracy power_profile.2011.networkTimeInaccuracy
power_profile.2017.totalTimeInaccuracy power_profile.grandmasterID power_profile.version ptp_dst_ipv4 p2p_dst_ipv4 ptp_dst_ipv6 p2p_dst_ipv6 p2p_dst_mac ptp_minor_version
socket_priority summary_interval syncReceiptTimeout tc_spanning_tree transportSpecific tx_timestamp_timeout udp6_scope userDescription""".split())
def extra(text):
    out=[]
    for n,l in enumerate(text.splitlines(),1):
        l=l.strip()
        if not l or l[0]=="#": continue
        m=re.fullmatch(r"([A-Za-z0-9_.]+)\s+([A-Za-z0-9_.:+-]{1,60})",l)
        if not m: raise ValueError("extra options, line %d: write one option and one value"%n)
        if m[1] not in EXTRA_OK: raise ValueError("extra options, line %d: %s is set elsewhere on this page or not allowed"%(n,m[1]))
        if m[1] in [o[0] for o in out]: raise ValueError("extra options, line %d: %s is given twice"%(n,m[1]))
        out.append((m[1],m[2]))
    return out
def check_ptp(p):
    f=PROFILES[p["profile"]]
    for k,a in f["lock"].items():
        v=p[k]
        ok=a[0]<=v<=a[1] if len(a)==2 and isinstance(a[0],int) and not isinstance(a[0],bool) else v in a
        if not ok: raise ValueError("%s needs %s %s. Choose Custom to leave the profile rules."%(f["name"],k,"between %s and %s"%tuple(a) if len(a)==2 and isinstance(a[0],int) and a[0]!=a[1] else " or ".join(map(str,a))))
    if p["unicast"] and p["transport"]=="L2": raise ValueError("unicast service needs a UDP transport")
    if not p["unicast"] and not p["multicast"]: raise ValueError("turn on multicast or unicast service, otherwise no client gets time")
    if p["one_step"] and p["delay"]=="P2P": raise ValueError("one-step mode is only offered with E2E delay")
    extra(p["extra"])
def defaults(): return {s:{k:v[1] for k,v in f.items()} for s,f in SCHEMA.items()}
def check(sec,vals):
    """Return clean values or raise ValueError with a message for the user."""
    if sec not in SCHEMA or not isinstance(vals,dict): raise ValueError("unknown settings group")
    out={}
    for k,v in vals.items():
        if k not in SCHEMA[sec]: raise ValueError("unknown setting: %s"%str(k)[:40])
        t,_,a,b=SCHEMA[sec][k]
        if t is list:
            if not isinstance(v,list) or len(v)>b or len(set(map(str,v)))!=len(v) or not all(isinstance(x,str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}",x) for x in v): raise ValueError(k+" must be a list of interface names")
            v=sorted(v)
        elif t is bool:
            if not isinstance(v,bool): raise ValueError(k+" must be on or off")
        elif t is str:
            if a is None:
                if not isinstance(v,str) or len(v)>b: raise ValueError(k+" is too long")
            elif v not in a: raise ValueError(k+" must be one of "+", ".join(a))
        else:
            if isinstance(v,bool) or not isinstance(v,(int,float)) or v!=v: raise ValueError(k+" must be a number")
            if t is int and v!=int(v): raise ValueError(k+" must be a whole number")
            if not a<=v<=b: raise ValueError("%s must be between %g and %g"%(k,a,b))
            v=t(v)
        out[k]=v
    return out
def load():
    c=defaults()
    try:
        d=json.load(open(PATH))
        for s in c:
            for k,v in (d.get(s) or {}).items():
                try: c[s].update(check(s,{k:v}))
                except ValueError: pass
    except (OSError,ValueError,AttributeError): pass
    return c
def write(path,text,mode=0o644):
    fd,t=tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd,"w") as f: f.write(text); f.flush(); os.fsync(f.fileno())
    os.chmod(t,mode); os.replace(t,path)
def pmc_args(c):
    p=c["ptp"]; ts=dict(extra(p["extra"])).get("transportSpecific","1" if p["profile"]=="8021as" else "0")
    return ["pmc","-u","-b","0","-d",str(p["domain"]),"-t",ts.removeprefix("0x")]
def save(c): write(PATH,json.dumps(c,indent=1)+"\n")
def ant_delay_ns(c):
    a=c["antenna"]; return round(a["cable_len_m"]*a["cable_ns_per_m"]+a["extra_ns"])
