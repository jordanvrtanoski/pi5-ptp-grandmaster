#!/usr/bin/env python3
"""NEO-7M timing helper, talking to the receiver through gpsd.
Applies stationary mode, UTC-aligned pulse and TIM-TP output (volatile settings, re-applied
whenever TIM-TP stops or the settings are lost), and passes qErr to pps_rp1_poll."""
import os,sys; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import socket,struct,time,os,json
import gmconfig as G
D="/dev/ttyAMA0"; Q="/sys/module/pps_rp1_poll/parameters/qerr"
def fr(c,i,p=b""):
    b=bytes([c,i])+struct.pack("<H",len(p))+p; a=d=0
    for x in b: a=(a+x)&255; d=(d+a)&255
    return b"\xb5\x62"+b+bytes([a,d])
RX="/run/ptp-gm/receiver.json"
def mtime():
    try: return os.stat(G.PATH).st_mtime_ns
    except OSError: return 0
def log(*a): print(*a,flush=True)
def run():
    s=socket.create_connection(("127.0.0.1",2947),5); s.settimeout(1)
    s.sendall(b'?WATCH={"enable":true,"raw":2};\n')
    send=lambda f:s.sendall(('?DEVICE={"path":"%s","hexdata":"%s"}\n'%(D,f.hex())).encode())
    buf=b""; last=0.0; tried=0.0; check=time.monotonic()+5; rx=time.monotonic(); bad=0
    cfg=G.load(); seen=mtime(); st={}; hw=0.0
    while True:
        now=time.monotonic()
        if now-last>5 and now-tried>10:
            tried=now; send(fr(6,1,bytes([0x0d,1,1])))          # TIM-TP once per second
        if mtime()!=seen: seen=mtime(); cfg=G.load(); check=now
        if now>=hw: hw=now+10; send(fr(0x0a,9)); send(fr(1,0x22))   # antenna status, time accuracy
        if now>=check:
            check=now+60; send(fr(6,0x31,b"\0")); send(fr(6,0x24))  # read settings back
        try: d=s.recv(65536)
        except socket.timeout:
            if now-rx>30: raise OSError("no data from gpsd")
            continue
        if not d: raise OSError("gpsd closed the connection")
        rx=now; buf+=d
        while True:
            i=buf.find(b"\xb5\x62")
            if i<0: buf=buf[-1:]; break
            if len(buf)<i+6: buf=buf[i:]; break
            n=struct.unpack("<H",buf[i+4:i+6])[0]
            if n>1024: buf=buf[i+2:]; continue
            if len(buf)<i+8+n: buf=buf[i:]; break
            f=buf[i:i+8+n]; c,m,p=f[2],f[3],f[6:6+n]
            if fr(c,m,p)!=f: buf=buf[i+2:]; continue
            buf=buf[i+8+n:]
            if (c,m)==(0x0d,1) and n==16:
                last=now
                tow,_,q,w,fl,_=struct.unpack("<IIiHBB",p)
                sec=w*604800+tow//1000+315964800-(0 if fl&1 else 18)
                lead=sec-time.time()
                if 0.02<lead<1.2 and abs(q)<50000:
                    bad=0
                    try: open(Q,"w").write("%d %d"%(sec,q))
                    except OSError as e: log("module:",e)
                else:
                    bad+=1
                    if bad in (1,60): log("qErr unusable: lead %.3f s flags %d qErr %d"%(lead,fl,q))
            elif (c,m)==(6,0x31) and n==32 and p[0]==0:
                a=cfg["antenna"]; fl=struct.unpack("<I",p[28:32])[0]; cab,_,_,_,_,_,cal=struct.unpack("<hhIIIIi",p[4:28])
                wf=(fl&~0x80)|(0 if a["utc_align"] else 0x80); wc=G.ant_delay_ns(cfg); wu=a["calib_ns"]
                st.update(cable_ns=cab,calib_ns=cal,utc_aligned=not fl&0x80)
                if (fl,cab,cal)!=(wf,wc,wu):
                    log("pulse settings: cable %d ns, calibration %d ns, UTC aligned %s"%(wc,wu,a["utc_align"]))
                    send(fr(6,0x31,p[:4]+struct.pack("<h",wc)+p[6:24]+struct.pack("<iI",wu,wf))); check=now+3
            elif (c,m)==(6,0x24) and n==36:
                a=cfg["antenna"]; w=(2 if a["stationary"] else 0,a["min_elev"]); h=(p[2],struct.unpack("b",p[12:13])[0])
                st.update(stationary=p[2]==2,min_elev=h[1])
                if h!=w:
                    log("navigation settings (model, min elevation): %s -> %s"%(h,w))
                    send(fr(6,0x24,struct.pack("<HB",3,w[0])+bytes(9)+struct.pack("b",w[1])+bytes(23))); check=now+3
            elif (c,m)==(0x0a,9) and n>=22:
                st.update(noise=struct.unpack("<H",p[16:18])[0],agc=struct.unpack("<H",p[18:20])[0],ant_status=p[20],ant_power=p[21])
            elif (c,m)==(1,0x22) and n==20:
                st["tacc_ns"]=struct.unpack("<I",p[12:16])[0]
                st["t"]=time.time()
                try: G.write(RX,json.dumps(st))
                except OSError as e: log("status file:",e)
if __name__=="__main__":
    while True:
        try: run()
        except OSError as e: log("reconnecting:",e); time.sleep(3)
