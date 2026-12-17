"""Runs without the hardware: python3 -m unittest discover -s tests"""
import os,sys,tempfile,unittest
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","host")); sys.dont_write_bytecode=True
import gmconfig as G, scenarios as Z
G.DIR=tempfile.mkdtemp(); G.PATH=G.DIR+"/config.json"; Z.PATH=G.DIR+"/scenarios.json"
import agent as A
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
    def test_address_behind_a_boundary_clock(self):
        def msg(cid,typ,hops): m=bytearray(60); m[0]=typ; m[20:28]=bytes.fromhex(cid); m[44]=hops; return bytes(m)
        sw="02:00:00:00:00:24"
        self.assertEqual(A.where(msg("020000fffe0000aa",0xd,1),sw,None),{"addr":"02:00:00:00:00:aa","mac":"02:00:00:00:00:aa","via":sw})
        self.assertEqual(A.where(msg("0200001234567890",0xd,1),sw,"192.0.2.1"),{"addr":None,"mac":None,"via":sw})
        self.assertEqual(A.where(msg("020000ffff000020",0xd,0),sw,None),{"addr":sw,"mac":sw,"via":None})
        self.assertEqual(A.where(msg("020000fffe0000aa",1,9),sw,"192.0.2.1"),{"addr":"192.0.2.1","mac":sw,"via":None})
if __name__=="__main__": unittest.main()
