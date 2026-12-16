#!/usr/bin/env python3
"""Bound the system clock's UTC error with independent NTP servers.
For each reply the true offset must lie within offset +/- rtt/2 (+ server root distance)."""
import socket,struct,time,sys
S=["time.nist.gov","time-a-g.nist.gov","time-a-b.nist.gov","time.cloudflare.com","time.google.com","time.apple.com","time.facebook.com","ntp1.usno.navy.mil","ptbtime1.ptb.de"]
N=int(sys.argv[1]) if len(sys.argv)>1 else 20
E=2208988800
addr={};res={}
for s in S:
    try: addr[s]=socket.getaddrinfo(s,123,socket.AF_INET,socket.SOCK_DGRAM)[0][4]; res[s]=[]
    except OSError as e: print(s,"lookup failed",e)
for n in range(N):
    for s,a in addr.items():
        k=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); k.settimeout(1)
        try:
            k.connect(a); t1=time.time_ns(); sec,ns=divmod(t1,10**9)
            tx=struct.pack("!II",(sec+E)&0xffffffff,(ns<<32)//10**9)
            k.send(b"\x23"+b"\0"*39+tx); d=k.recv(512); t4=time.time_ns()
            if len(d)<48 or d[24:32]!=tx or d[1]==0 or d[1]>15 or d[0]>>6==3: continue
            f=lambda o:(lambda a,b:(a-E)*10**9+(b*10**9>>32))(*struct.unpack("!II",d[o:o+8]))
            t2,t3=f(32),f(40); rd,rp=struct.unpack("!II",d[4:12])
            res[s].append(((t4-t1)-(t3-t2),((t2-t1)+(t3-t4))/2,d[1],(rd/2+rp)/65536*1e3))
        except OSError: pass
        finally: k.close()
    time.sleep(4.5)
print("%-22s %3s %3s %8s %10s %10s   allowed range of server minus local"%("server","st","n","rtt ms","offset ms","rootdist"))
lo,hi=-1e18,1e18
for s,r in res.items():
    if not r: print("%-22s no reply"%s); continue
    b=min(r); l=b[1]-b[0]/2-b[3]*1e6; h=b[1]+b[0]/2+b[3]*1e6
    lo=max(lo,l);hi=min(hi,h)
    print("%-22s %3d %3d %8.3f %+10.3f %10.3f   %+.3f .. %+.3f ms"%(s,b[2],len(r),b[0]/1e6,b[1]/1e6,b[3],l/1e6,h/1e6))
print("intersection: %+.3f .. %+.3f ms%s"%(lo/1e6,hi/1e6,"" if lo<=hi else "  (EMPTY: a server or the local clock is wrong)"))
