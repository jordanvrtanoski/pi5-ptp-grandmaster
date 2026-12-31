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
    def feed(self,L,rows): [L.add(r) for r in rows]; return L
    def test_learns_the_weights(self):
        w=[-0.5,10,60,0.02,0.1,-6,-20,-0.03]; r=self.feed(H.Learner(3600),self.series(w)).weights()
        for a,b in zip(r,w): self.assertAlmostEqual(a,b,delta=0.3+abs(b)*0.05)
    def test_needs_enough_unbroken_data(self):
        self.assertIsNone(self.feed(H.Learner(2700),self.series([1]*8,n=60)).weights())
        s=[(t*7,y,x,ok) for t,y,x,ok in self.series([1]*8)]; self.assertIsNone(self.feed(H.Learner(2700),s).weights())      # gaps everywhere
        self.assertIsNone(self.feed(H.Learner(2700),self.series([1]*8,guard=set(range(900)))).weights())
    def test_follows_a_change_faster_with_a_short_memory(self):
        a=self.series([1.0]*8,n=600); b=self.series([3.0]*8,n=120); b=[(t+6000,y,x,ok) for t,y,x,ok in b]     # the crystal changes its behaviour for the last 20 minutes
        short=self.feed(H.Learner(900),a+b).weights(); long=self.feed(H.Learner(4*3600),a+b).weights()
        self.assertGreater(sum(short)/8,2.0); self.assertLess(sum(long)/8,2.0)
    def test_model_uses_the_learner_and_relearns_when_the_memory_changes(self):
        m=H.Model(); s=[x+(0.0,0.0) for x in self.series([2.0]*8,n=700)]; m.samples.extend(s); d=json.loads(json.dumps(m.dump()))
        n=H.Model(); n.load(d,now=s[-1][0]+30); self.assertIsNotNone(n.w); self.assertAlmostEqual(n.w[0],2.0,delta=0.2); r=n.rows
        self.assertFalse(n.set_memory(45)); self.assertTrue(n.set_memory(10)); self.assertLess(n.rows,r); self.assertEqual(n.learner.memory,600); self.assertAlmostEqual(n.w[0],2.0,delta=0.3)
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
        for k in range(1,60):
            t=k*10
            for q in range(10): m.second(t-9+q,60.0,50.0,3000.0)
            m.sample(t,-52000.0+k,58000.0+k)
        self.assertIsNone(m.w); self.assertLessEqual(t-m.learned_at,H.RELEARN); self.assertGreaterEqual(t+60-m.learned_at,H.RELEARN)
    def test_state_survives_a_restart(self):
        m=H.Model(); m.samples.extend(self.series([1]*8,n=50)); m.w=[1.0]*8; d=json.loads(json.dumps(m.dump()))
        n=H.Model(); n.load(d,now=600.0); self.assertEqual(len(n.samples),50); self.assertEqual(n.w,[1.0]*8)
        n=H.Model(); n.load(d,now=600.0+5*3600); self.assertEqual(len(n.samples),0); self.assertIsNone(n.w)
class HoldoverEstimate(unittest.TestCase):
    def samples(self,n=400,drift=0.0,miss=0.0,gap=None):
        # need rises by `drift` ppb per sample; the prediction in column 4 misses `miss` ppb of each step, column 5 predicts nothing
        return [((i*10.0+(1000 if gap and i>=gap else 0)),58000+drift*i,[0.0]*8,True,(drift-miss)*i,0.0) for i in range(n)]
    def test_perfect_prediction_has_no_error_and_no_model_has_the_ramp(self):
        s=self.samples(n=600,drift=1.0); b=H.bounds(s,4); f=H.bounds(s,5)
        self.assertEqual(set(b),set(H.BOUND_S)); self.assertTrue(all(v==0 for v in b.values()))
        # frozen at the mean of the last minute (3.5 samples back), need rising 1 ppb per 10 s: after h samples the sum of (k+3.5) for k<h, times 10 s
        for sec in H.BOUND_S: h=sec//10; self.assertEqual(f[sec],round(10*(h*(h-1)/2+3.5*h)))
    def test_partial_miss_scales(self):
        s=self.samples(drift=1.0,miss=0.25); self.assertAlmostEqual(H.bounds(s,4)[600]/H.bounds(s,5)[600],0.25,places=3)
    def test_gaps_and_old_entries_are_left_out(self):
        self.assertEqual(H.bounds(self.samples(n=80),4),{})                                  # too few start points
        s=self.samples(drift=1.0,gap=200); self.assertEqual(H.bounds(s,5)[10],round(10*3.5))    # the 1000 s hole adds nothing
        old=[x[:4] for x in self.samples(drift=1.0)]; self.assertEqual(H.bounds(old,4),{})
    def test_model_reports_bounds_and_keeps_its_output_across_a_restart(self):
        m=H.Model(); m.samples.extend(self.samples(drift=1.0,miss=0.5)); m.out=12.5; m.rebound()
        self.assertEqual(m.bound["learned"][600],round(H.SAFETY*H.bounds(list(m.samples),4)[600])); self.assertGreater(m.bound["fixed"][600],m.bound["learned"][600])
        d=json.loads(json.dumps(m.dump())); n=H.Model(); n.load(d,now=m.samples[-1][0]+30); self.assertEqual(n.out,12.5); self.assertEqual(n.bound,m.bound)
        n=H.Model(); n.load(d,now=m.samples[-1][0]+900); self.assertEqual(n.out,0.0)
    def test_guard_estimate_and_accuracy_code(self):
        import guard as Gd
        tab={"10":150,"30":300,"60":500,"120":900,"300":2000,"600":6000}
        self.assertEqual(Gd.hold_estimate(tab,0),100); self.assertEqual(Gd.hold_estimate(tab,5),125); self.assertEqual(Gd.hold_estimate(tab,60),500)
        self.assertAlmostEqual(Gd.hold_estimate(tab,210),1450); self.assertAlmostEqual(Gd.hold_estimate(tab,900),6000+300*4000/300)
        self.assertEqual(Gd.hold_estimate(None,30),200+150*30); self.assertEqual(Gd.hold_estimate({"10":5},30),4700)
        self.assertEqual(Gd.accuracy(500,"0x23"),"0x23"); self.assertEqual(Gd.accuracy(80,"0x21"),"0x21"); self.assertEqual(Gd.accuracy(1001,"0x23"),"0x24")
        self.assertEqual(Gd.accuracy(4700,"0x23"),"0x25"); self.assertEqual(Gd.accuracy(5e8,"0x23"),"0x2b")
class GuardRun(unittest.TestCase):
    """The guard's loop against a scripted clock: (seconds, pulse age) per step."""
    def play(self,ages,table=None,lim=0,src=2,quiet=3,hmax=300):
        import guard as Gd
        d=tempfile.mkdtemp(); keep=(Gd.P,Gd.ST,Gd.OV,Gd.HS,Gd.run,Gd.time,Gd.G.load); sets=[]; now=[1000.0]; step=[0]
        def put():
            for k,v in (("pulse_age_s",ages[step[0]]),("phc_off_ns",12),("sim_offset_ns",0),("coast_src",src if ages[step[0]]>1 else 0),("steer_phc","Y")): open(d+"/"+k,"w").write(str(v))
            if table is not None: json.dump({"t":now[0],"bound_ns":{"learned":table,"fixed":{k:v*3 for k,v in table.items()}}},open(d+"/h.json","w"))
        class T:
            monotonic=staticmethod(lambda: now[0]); time=staticmethod(lambda: now[0])
            @staticmethod
            def sleep(x):
                now[0]+=1; step[0]+=1
                if step[0]>=len(ages): raise StopIteration
                put()
        def run(a):
            if a[0]=="chronyc": return "Leap status     : Normal"
            if a[0]=="pidof": return "77"
            c=a[-1]; sets.append((step[0],int(c.split("clockClass ")[1].split()[0]),c.split("clockAccuracy ")[1].split()[0])); return "RESPONSE"
        cfg=G.defaults(); cfg["clock"]["hold_max_s"]=hmax; cfg["clock"]["hold_quiet_s"]=quiet; cfg["clock"]["hold_max_ns"]=lim
        Gd.P=d+"/"; Gd.ST=d+"/guard.json"; Gd.OV=d+"/none.json"; Gd.HS=d+"/h.json"; Gd.run=run; Gd.time=T; Gd.G.load=lambda: cfg; put()
        try: Gd.main()
        except StopIteration: pass
        finally: Gd.P,Gd.ST,Gd.OV,Gd.HS,Gd.run,Gd.time,Gd.G.load=keep
        return sets,json.load(open(d+"/guard.json"))
    TAB={"10":150,"30":300,"60":900,"120":1500,"300":4000,"600":9000}
    def test_a_restart_while_locked_is_not_announced_as_a_loss(self):
        sets,_=self.play([0]*30,self.TAB); self.assertEqual([c for _,c,_ in sets],[6]); self.assertGreaterEqual(sets[0][0],9)
    def test_started_without_pulses_says_lost_at_once(self):
        sets,_=self.play([50]*5,self.TAB); self.assertEqual(sets[0][:2],(0,248))
    def test_accuracy_follows_the_estimate_and_returns_after_the_loss(self):
        sets,g=self.play([0]*20+list(range(1,200))+[0]*30,self.TAB)
        self.assertEqual([(c,a) for _,c,a in sets],[(6,"0x23"),(7,"0x23"),(7,"0x24"),(7,"0x25"),(6,"0x23")])
        t={a:s-20 for s,c,a in sets if c==7}; self.assertTrue(68<=t["0x24"]<=73); self.assertTrue(190<=t["0x25"]<=195)      # the table passes 1 us at 70 s and 2.5 us at 192 s
        self.assertEqual(g["state"],"locked"); self.assertIsNone(g["hold_est_ns"])
    def test_without_the_helper_the_cautious_line_is_used(self):
        sets,_=self.play([0]*20+list(range(1,40)),None); self.assertEqual([(c,a) for _,c,a in sets][:3],[(6,"0x23"),(7,"0x23"),(7,"0x24")])   # 200 + 150 ns/s: 1 us after 6 s
    def test_fixed_model_uses_its_own_larger_figures(self):
        sets,_=self.play([0]*20+list(range(1,40)),self.TAB,src=1); self.assertIn((7,"0x24"),[(c,a) for _,c,a in sets])      # 900 ns at 30 s, 2700 ns at 60 s
    def test_a_tolerated_loss_stays_locked_with_an_honest_accuracy(self):
        sets,g=self.play([0]*20+list(range(1,100))+[0]*30,self.TAB,quiet=120)
        self.assertEqual([(c,a) for _,c,a in sets],[(6,"0x23"),(6,"0x24"),(6,"0x23")])        # never left class 6; accuracy widened after 70 s and came back
        self.assertFalse(g["tolerated"]); self.assertIsNone(g["hold_est_ns"])
    def test_after_the_tolerated_time_holdover_then_lost(self):
        sets,g=self.play([0]*20+list(range(1,260)),self.TAB,quiet=120,hmax=200)
        self.assertEqual([c for _,c,_ in sets],[6,6,7,7,248]); t={c:s-20 for s,c,_ in sets}; self.assertTrue(120<=t[7]<=193 and 200<=t[248]<=203)
        first7=min(s-20 for s,c,_ in sets if c==7); self.assertTrue(120<=first7<=122)
    def test_tolerance_longer_than_the_limit_still_ends(self):
        sets,_=self.play([0]*20+list(range(1,200)),self.TAB,quiet=120,hmax=30); self.assertEqual([c for _,c,_ in sets][-1],248); self.assertNotIn(7,[c for _,c,_ in sets][:2])
    def test_error_limit_also_ends_a_tolerated_loss(self):
        sets,_=self.play([0]*20+list(range(1,120)),self.TAB,lim=1000,quiet=300); self.assertEqual([c for _,c,_ in sets],[6,248])
    def test_error_limit_ends_holdover(self):
        sets,_=self.play([0]*20+list(range(1,120)),self.TAB,lim=1000); self.assertEqual([c for _,c,_ in sets],[6,7,248]); self.assertTrue(60<sets[2][0]-20<=70)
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
