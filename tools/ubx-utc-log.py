#!/usr/bin/env python3
"""Poll NAV-TIMEUTC, NAV-TIMEGPS, TIM-TP once a second through gpsd (no receiver settings changed)."""
import socket,struct,time,sys,statistics as st,json
T=int(sys.argv[1]); D="/dev/ttyAMA0"
def fr(c,i,p=b""):
    b=bytes([c,i])+struct.pack("<H",len(p))+p; a=d=0
    for x in b: a=(a+x)&255; d=(d+a)&255
    return (b"\xb5\x62"+b+bytes([a,d]))
s=socket.create_connection(("127.0.0.1",2947)); s.settimeout(.2)
s.sendall(b'?WATCH={"enable":true,"raw":2};\n')
buf=b""; utc={};gps={};tp={};pos={};end=time.time()+T;nxt=0
while time.time()<end:
    if time.time()>=nxt:
        nxt=time.time()+1
        h=(fr(1,0x21)+fr(1,0x20)+fr(0x0d,1)).hex()
        s.sendall(('?DEVICE={"path":"%s","hexdata":"%s"}\n'%(D,h)).encode())
    try: buf+=s.recv(65536)
    except socket.timeout: continue
    while True:
        i=buf.find(b"\xb5\x62")
        if i<0: buf=buf[-1:]; break
        if len(buf)<i+8: buf=buf[i:]; break
        n=struct.unpack("<H",buf[i+4:i+6])[0]
        if n>1024: buf=buf[i+2:]; continue
        if len(buf)<i+8+n: buf=buf[i:]; break
        f=buf[i:i+8+n]; c,d,p=f[2],f[3],f[6:6+n]
        if fr(c,d,p)!=f: buf=buf[i+2:]; continue
        buf=buf[i+8+n:]
        if (c,d)==(1,0x21): t,a,ns=struct.unpack("<IIi",p[:12]); utc[t]=(ns,a,p[19])
        elif (c,d)==(1,0x20): t,fs,w,l,v,a=struct.unpack("<IihbBI",p[:16]); gps[t]=(fs,a,l,v)
        elif (c,d)==(0x0d,1): t,sub,q,w,fl,r=struct.unpack("<IIiHBB",p[:16]); tp[w*604800+t//1000+315964800-(0 if fl&1 else 18)]=(q,fl,sub)
        elif (c,d)==(1,6): pos[struct.unpack("<I",p[:4])[0]]=struct.unpack("<iii",p[12:24])
json.dump({"tp":tp,"utc":utc,"gps":gps},open("/var/lib/ptp-gm/results/ubx-utc.json","w"))
m=lambda n,v,k=1:print("%-34s n=%d mean %.2f stdev %.2f min %.1f max %.1f"%(n,len(v),st.mean(v)*k,st.pstdev(v)*k,min(v)*k,max(v)*k)) if v else print(n,"no data")
c=sorted(set(utc)&set(gps)); m("UTC minus GPS fraction (ns)",[utc[t][0]-gps[t][0] for t in c])
m("receiver tAcc (ns)",[utc[t][1] for t in utc]); print("UTC valid flags",{utc[t][2] for t in utc},"leap",{gps[t][2] for t in gps})
m("qErr (ns)",[v[0]/1000 for v in tp.values()]); print("TIM-TP flags",{v[1] for v in tp.values()},"sub",{v[2] for v in tp.values()})
if pos:
    for k,n in enumerate("XYZ"): m("position %s (cm)"%n,[p[k]-list(pos.values())[0][k] for p in pos.values()])
L={}
for l in open("/sys/kernel/debug/pps_rp1_poll/log"):
    if l[0]!="#": x=l.split(); L[round(int(x[0])/1e9)]=(int(x[6])/1000,int(x[7]))
for shift in (-1,0,1):
  for g in (0,1,-1):
    r=[]; o=[]
    for t in sorted(tp):
        k=[t+shift+j for j in (-1,0,1)]
        if all(a in L and a-shift in tp for a in k):
            v=[L[a][0]+g*tp[a-shift][0]/1000 for a in k]; r.append(v[0]-2*v[1]+v[2])
    if r: print("shift %+d qErr*%+d: pulse jitter %.2f ns (n=%d)"%(shift,g,st.pstdev(r)/6**.5,len(r)))
m("PHC minus pulse (ns)",[L[t][1] for t in tp if t in L])
