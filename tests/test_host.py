"""Runs without the hardware: python3 -m unittest discover -s tests"""
import json,os,sys,tempfile,unittest
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","host")); sys.dont_write_bytecode=True
import gmconfig as G, scenarios as Z
G.DIR=tempfile.mkdtemp(); G.PATH=G.DIR+"/config.json"; Z.PATH=G.DIR+"/scenarios.json"
import agent as A
import holdover as H, random
class Settings(unittest.TestCase):
    def test_limits(self):
        for sec,v in (("clock",{"gain_permille":50}),("clock",{"gain_permille":True}),("clock",{"nope":1}),("antenna",{"cable_len_m":float("nan")}),("ptp",{"domain":1.5}),("ptp",{"transport":"x"}),("interfaces",{"ptp":["eth0;reboot"]}),("interfaces",{"ntp":["a","a"]}),("other",{})):
            with self.subTest(v=v),self.assertRaises(ValueError): G.check(sec,v)
    def test_save_and_load(self):
        c=G.defaults(); c["antenna"]["cable_len_m"]=20.0; c["antenna"]["extra_ns"]=7.0; G.save(c)
        self.assertEqual(G.load(),c); self.assertEqual(G.ant_delay_ns(c),107)
    def test_damaged_file_gives_defaults(self):
        G.write(G.PATH,"{broken"); self.assertEqual(G.load(),G.defaults())
    def test_extra_options(self):
        self.assertEqual(G.extra("# note\nmaxStepsRemoved 100\n"),[("maxStepsRemoved","100")])
        for t in ("uds_address x","maxStepsRemoved","maxStepsRemoved 1\nmaxStepsRemoved 2","sa_file /etc/passwd"):
            with self.subTest(t=t),self.assertRaises(ValueError): G.extra(t)
class Profiles(unittest.TestCase):
    def conf(self,name):
        c=G.defaults(); c["ptp"].update(G.PROFILES[name]["values"],profile=name); c["ptp"].update(G.check("ptp",c["ptp"])); G.check_ptp(c["ptp"]); return dict(l.split(None,1) for l in A.ptp_conf(c).splitlines() if l and l[0] not in "#[")
    def test_all_are_valid(self):
        for n in G.PROFILES:
            with self.subTest(n=n): self.conf(n)
    def test_telecom(self):
        c=self.conf("g8275.1"); self.assertEqual((c["network_transport"],c["domainNumber"],c["logSyncInterval"],c["dataset_comparison"],c["ptp_dst_mac"]),("L2","24","-4","G.8275.x","01:80:C2:00:00:0E"))
        c=self.conf("g8275.2"); self.assertEqual((c["unicast_listen"],c["inhibit_multicast_service"],c["domainNumber"]),("1","1","44"))
    def test_profile_rules(self):
        p=dict(G.defaults()["ptp"],profile="g8275.1")
        with self.assertRaises(ValueError): G.check_ptp(p)
class Scenarios(unittest.TestCase):
    def test_ready_made(self):
        for s in Z.BUILTIN:
            with self.subTest(s=s["name"]): Z.clean(s)
    def test_refused(self):
        for st in ({"dur":0},{"dur":100000},{"freq_ppb":100000,"dur":2000},{"gps_loss":True,"freq_ppb":5},{"wander_ns":100000,"wander_s":5},{"state":"custom"},{"surprise":1}):
            with self.subTest(st=st),self.assertRaises(ValueError): Z.clean({"name":"x","steps":[st]})
class Reports(unittest.TestCase):
    TEXT="""sending: GET PORT_DATA_SET
\taabbcc.fffe.ddeeff-1 seq 0 RESPONSE MANAGEMENT PORT_DATA_SET 
\t\tportIdentity            aabbcc.fffe.ddeeff-1
\t\tportState               SLAVE
\taabbcc.fffe.ddeeff-1 seq 1 RESPONSE MANAGEMENT CURRENT_DATA_SET 
\t\tstepsRemoved     1
\t\toffsetFromMaster -27.0
\t2ccf67.fffe.000001-1 seq 1 RESPONSE MANAGEMENT CURRENT_DATA_SET 
\t\toffsetFromMaster 5.0
"""
    def test_parse(self):
        r=A.parse_reports(self.TEXT,"2ccf67fffe000001"); self.assertEqual(list(r),["aabbccfffeddeeff"])
        r=r["aabbccfffeddeeff"]; self.assertEqual((r["ports"],r["offsetFromMaster"]),({"1":"SLAVE"},"-27.0"))
    def test_state(self):
        e={"last":100,"rep":{"t":100,"port":"SLAVE","gm":"me"}}
        self.assertEqual([A.client_state(e,n,"me") for n in (105,133,701)],["following","silent","offline"])
        self.assertEqual(A.client_state(e,105,"another"),"other")
        self.assertEqual(A.client_state({"last":100},105,"me"),"requesting")
    def test_state_from_the_parent_when_the_port_state_is_missing(self):
        e=lambda **k: {"last":100,"rep":dict(t=100,port=None,**k)}
        self.assertEqual(A.client_state(e(parent="me",offset=6.0),105,"me"),"following")
        self.assertEqual(A.client_state(e(parent="me",offset=25000.0),105,"me"),"acquiring")
        self.assertEqual(A.client_state(e(parent="me",offset=None),105,"me"),"acquiring")
        self.assertEqual(A.client_state(e(parent="other",offset=6.0),105,"me"),"other")
        self.assertEqual(A.client_state(e(parent=None,offset=6.0),105,"me"),"requesting")
    def test_address_behind_a_boundary_clock(self):
        def msg(cid,typ,hops): m=bytearray(60); m[0]=typ; m[20:28]=bytes.fromhex(cid); m[44]=hops; return bytes(m)
        sw="02:00:00:00:00:24"
        self.assertEqual(A.where(msg("020000fffe0000aa",0xd,1),sw,None),{"addr":"02:00:00:00:00:aa","mac":"02:00:00:00:00:aa","via":sw})
        self.assertEqual(A.where(msg("0200001234567890",0xd,1),sw,"192.0.2.1"),{"addr":None,"mac":None,"via":sw})
        self.assertEqual(A.where(msg("020000ffff000020",0xd,0),sw,None),{"addr":sw,"mac":sw,"via":None})
        self.assertEqual(A.where(msg("020000fffe0000aa",1,9),sw,"192.0.2.1"),{"addr":"192.0.2.1","mac":sw,"via":None})
class Holdover(unittest.TestCase):
    def series(self,w,n=900,noise=0.5,guard=()):
        r=random.Random(1); x=[0.0]*8; out=[]
        for i in range(n):
            x=[v+r.gauss(0,1) for v in x]; out.append((i*10.0,sum(a*b for a,b in zip(w,x))+r.gauss(0,noise),x,i not in guard))
        return out
    def test_solve(self):
        x=H.solve([[4.0,1.0],[1.0,3.0]],[1.0,2.0]); self.assertAlmostEqual(x[0],1/11); self.assertAlmostEqual(x[1],7/11)
        self.assertIsNone(H.solve([[1.0,1.0],[1.0,1.0]],[1.0,2.0]))
    def test_learns_the_weights(self):
        w=[-0.5,10,60,0.02,0.1,-6,-20,-0.03]; r=H.learn(self.series(w))
        for a,b in zip(r[0],w): self.assertAlmostEqual(a,b,delta=0.2+abs(b)*0.03)
        self.assertLess(r[2],2.0)
    def test_needs_enough_unbroken_data(self):
        s=self.series([1]*8,n=300); self.assertIsNone(H.learn(s))
        s=self.series([1]*8); s=[(t*7,y,x,ok) for t,y,x,ok in s]; self.assertIsNone(H.learn(s))      # gaps everywhere
        self.assertIsNone(H.learn(self.series([1]*8,guard=set(range(900)))))
    def test_crystal_rate_without_the_steering(self):
        c=H.Crystal(); raw=phc=10**12; f=0
        for k in range(40):
            f=50 if k%2 else -30                                   # the module changes its correction every second
            c.add(raw+500_000_000,phc+500_000_000+round((120+f)*0.5),f)   # crystal is 120 ppb fast
            phc+=10**9+120+f; raw+=10**9
        self.assertAlmostEqual(c.rate(),120,delta=1.5)
    def test_needed_correction(self):
        n=H.Need()
        for k in range(11): n.add(100+k,5*k,58000,True)             # 5 ns per second left over
        self.assertAlmostEqual(n.take(),58000-5)
        n.add(111,50,58000,True); n.add(113,50,58000,True); self.assertIsNone(n.take())   # a pulse was missed
        for k in range(11): n.add(200+k,0,58000,k!=5)
        self.assertIsNone(n.take())
    def test_prediction_is_steady_when_weights_change_and_follows_the_fixed_model_in_a_load_peak(self):
        m=H.Model(); t=0
        def run(sec,cpu,need=58000.0):
            nonlocal t; o=None
            for _ in range(sec):
                t+=1; m.second(t,cpu,50.0,3000.0)
                if t%10==0: o=m.sample(t,-52000.0,need)
            return o
        a=run(600,60.0); m.w=[1.0]*8; b=run(10,60.0); self.assertAlmostEqual(a,b)          # new weights alone move nothing
        c=run(120,70.0); self.assertGreater(m.guard_until,t); self.assertGreater(c-b,50)   # +10 C: about 5*10 + part of 21*10 ppb
        self.assertFalse(m.samples[-1][3])
    def test_tries_again_soon_while_data_is_short(self):
        m=H.Model(); t=0
        for k in range(1,200):
            t=k*10
            for q in range(10): m.second(t-9+q,60.0,50.0,3000.0)
            m.sample(t,-52000.0+k,58000.0+k)
        self.assertIsNone(m.w); self.assertLessEqual(t-m.learned_at,H.RELEARN); self.assertGreaterEqual(t+60-m.learned_at,H.RELEARN)
    def test_state_survives_a_restart(self):
        m=H.Model(); m.samples.extend(self.series([1]*8,n=50)); m.w=[1.0]*8; d=json.loads(json.dumps(m.dump()))
        n=H.Model(); n.load(d,now=600.0); self.assertEqual(len(n.samples),50); self.assertEqual(n.w,[1.0]*8)
        n=H.Model(); n.load(d,now=600.0+5*3600); self.assertEqual(len(n.samples),0); self.assertIsNone(n.w)
class MapTiles(unittest.TestCase):
    def setUp(self):
        import importlib.util
        sp=importlib.util.spec_from_file_location("webserver",os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","web","server.py")); self.W=importlib.util.module_from_spec(sp); sp.loader.exec_module(self.W)
    def test_only_real_tiles_are_asked_for(self):
        W=self.W; self.assertTrue(W.tile_ok(16,0,65535)); self.assertFalse(W.tile_ok(16,65536,0)); self.assertFalse(W.tile_ok(2,0,0)); self.assertFalse(W.tile_ok(20,0,0))
    def test_kept_after_the_first_fetch_and_bad_answers_refused(self):
        W=self.W; png=b"\x89PNG\r\n\x1a\n"+b"x"*50; calls=[]
        def get(u): calls.append(u); return png
        self.assertEqual(W.tile(5,1,2,get),png); self.assertEqual(W.tile(5,1,2,get),png); self.assertEqual(calls,["https://tile.openstreetmap.org/5/1/2.png"])
        self.assertIsNone(W.tile(5,1,3,lambda u:b"<html>blocked"))
        def down(u): raise OSError("no network")
        self.assertIsNone(W.tile(5,1,4,down))
    def test_fetch_rate_is_limited(self):
        W=self.W; png=b"\x89PNG\r\n\x1a\n"; n=sum(W.tile(10,i,0,lambda u:png) is not None for i in range(120)); self.assertEqual(n,90)
if __name__=="__main__": unittest.main()
