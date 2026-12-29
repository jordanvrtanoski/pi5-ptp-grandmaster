"""Web front of the PTP grandmaster. Serves the page, handles login, forwards to the host agent."""
import re,base64,hashlib,hmac,http.client,json,os,secrets,socket,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie,CookieError
SOCK="/run/agent/agent.sock"; ROOT="/app/static"; PW="/config/web-password"
FILES={"/":("index.html","text/html; charset=utf-8"),"/app.js":("app.js","text/javascript; charset=utf-8"),"/charts.js":("charts.js","text/javascript; charset=utf-8"),"/style.css":("style.css","text/css; charset=utf-8")}
GETS={"/api/status":"/status","/api/events":"/events","/api/scenarios":"/scenarios","/api/schema":"/schema","/api/ptp":"/ptp","/api/clients":"/clients","/api/interfaces":"/interfaces","/api/history/10m":"/history/10m","/api/history/1h":"/history/1h","/api/history/24h":"/history/24h"}
POSTS={"/api/"+x:"/"+x for x in ("settings","preview","restart-ptp","scenario/run","scenario/stop","scenario/save","scenario/delete","client/name","client/forget")}
sessions={}; fails=[]; lock=threading.Lock(); LIFE=12*3600
class Agent(http.client.HTTPConnection):
    def connect(self): self.sock=socket.socket(socket.AF_UNIX); self.sock.settimeout(60); self.sock.connect(SOCK)
def agent(method,path,body=None):
    c=Agent("agent")
    try: c.request(method,path,body); r=c.getresponse(); return r.status,r.read()
    except (OSError,http.client.HTTPException): return 502,b'{"error":"The clock agent on the Pi is not answering. Check: systemctl status ptp-gm-agent"}'
    finally: c.close()
def good(pw):
    try: salt,h=open(PW).read().strip().split("$")
    except (OSError,ValueError): return False
    return hmac.compare_digest(hashlib.scrypt(pw.encode(),salt=base64.b64decode(salt),n=2**14,r=8,p=1),base64.b64decode(h))
def pwstamp():
    try: return os.stat(PW).st_mtime_ns
    except OSError: return 0
# Map images for the antenna page. This server fetches them, so the browser needs no access to the map service.
TILES={}; tfetch=[]; TILE_AGE=7*86400; TILE_MAX=400; TILE_UA="ptp-gm-web/1.0 (GPS grandmaster status page; caches tiles)"
def tile_ok(z,x,y): return 3<=z<=19 and 0<=x<2**z and 0<=y<2**z
def tile(z,x,y,get=None):
    """PNG bytes, or None when the map service cannot be reached or too many were asked for."""
    now=time.time(); k=(z,x,y)
    with lock:
        e=TILES.get(k)
        if e and now-e[0]<TILE_AGE: return e[1]
        tfetch[:]=[t for t in tfetch if now-t<60]
        if len(tfetch)>=90: return None
        tfetch.append(now)
    try: b=(get or tile_get)("https://tile.openstreetmap.org/%d/%d/%d.png"%k)
    except (OSError,ValueError): return None
    if not b or len(b)>200000 or b[:8]!=b"\x89PNG\r\n\x1a\n": return None
    with lock:
        if len(TILES)>=TILE_MAX:
            for o in sorted(TILES,key=lambda q:TILES[q][0])[:TILE_MAX//4]: del TILES[o]
        TILES[k]=(now,b)
    return b
def tile_get(url):
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":TILE_UA}),timeout=10) as r: return r.read(200001)
class H(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"; server_version="ptp-gm"; sys_version=""; timeout=30
    def log_message(self,*a): pass
    def out(self,code,b,ct="application/json",extra=()):
        self.send_response(code)
        for k,v in (("Content-Type",ct),("Content-Length",str(len(b))),("Cache-Control","no-store"),("X-Content-Type-Options","nosniff"),("Referrer-Policy","no-referrer"),("X-Frame-Options","DENY"),
            ("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data: 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),*extra): self.send_header(k,v)
        self.end_headers(); self.wfile.write(b)
    def js(self,code,o,extra=()): self.out(code,json.dumps(o).encode(),extra=extra)
    def sid(self):
        try: c=SimpleCookie(self.headers.get("Cookie","")); s=c["gm"].value if "gm" in c else None
        except CookieError: return None
        with lock:
            e=sessions.get(s)
            if e and e[0]>time.time() and e[1]==pwstamp(): return s
            sessions.pop(s,None)
    def do_GET(self):
        p=self.path.split("?")[0]
        if p in FILES:
            with open(ROOT+"/"+FILES[p][0],"rb") as f: return self.out(200,f.read(),FILES[p][1])
        if p=="/api/status":
            s,b=agent("GET","/status")
            if s!=200: return self.out(s,b)
            d=json.loads(b); d["auth"]=bool(self.sid())
            if not d["auth"]:
                for k in ("lat","lon","alt"): d["gps"].pop(k,None)     # the position is only for signed-in users
            return self.js(200,d)
        if p in GETS: return self.out(*agent("GET",GETS[p]))
        m=re.fullmatch(r"/api/tile/(\d{1,2})/(\d{1,7})/(\d{1,7})\.png",p)
        if m:
            z,x,y=map(int,m.groups())
            if not self.sid(): return self.js(401,{"error":"Sign in first"})       # the position is only for signed-in users
            b=tile(z,x,y) if tile_ok(z,x,y) else None
            return self.out(200,b,"image/png") if b else self.js(404,{"error":"No map image"})
        if re.fullmatch(r"/api/client/[0-9a-f]{16}-\d{1,5}",p): return self.out(*agent("GET",p[4:]))
        self.js(404,{"error":"Not found"})
    def do_POST(self):
        try: n=int(self.headers.get("Content-Length",""))
        except ValueError: n=-1
        if not 0<=n<=65536: self.close_connection=True; return self.js(413,{"error":"Request too large"})
        body=self.rfile.read(n); o=self.headers.get("Origin")
        # only this page itself may send changes
        if self.headers.get("Content-Type","").split(";")[0]!="application/json" or (o and o.split("://",1)[-1]!=self.headers.get("Host")): return self.js(403,{"error":"Request refused"})
        p=self.path
        if p=="/api/login":
            now=time.time()
            with lock:
                fails[:]=[t for t in fails if now-t<60]
                if len(fails)>=5: return self.js(429,{"error":"Too many wrong passwords. Wait a minute and try again."})
                fails.append(now)       # counted first, taken back on success
            try: pw=json.loads(body)["password"]; ok=isinstance(pw,str) and len(pw)<=200 and good(pw)
            except (ValueError,KeyError,TypeError): ok=False
            if not ok: return self.js(403,{"error":"Wrong password"})
            s=secrets.token_urlsafe(32)
            with lock:
                if now in fails: fails.remove(now)
                for k in [k for k,e in sessions.items() if e[0]<now]: del sessions[k]
                sessions[s]=(now+LIFE,pwstamp())
            return self.js(200,{"ok":True},[("Set-Cookie","gm=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d"%(s,LIFE))])
        s=self.sid()
        if not s: return self.js(401,{"error":"Sign in first"})
        if p=="/api/logout":
            with lock: sessions.pop(s,None)
            return self.js(200,{"ok":True},[("Set-Cookie","gm=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")])
        if p in POSTS: return self.out(*agent("POST",POSTS[p],body or b"{}"))
        self.js(404,{"error":"Not found"})
if __name__=="__main__":
    s=ThreadingHTTPServer(("0.0.0.0",8080),H); s.daemon_threads=True; s.serve_forever()
