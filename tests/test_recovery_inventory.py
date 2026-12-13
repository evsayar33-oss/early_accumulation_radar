import base64,json,tempfile,unittest,zlib,shutil
from pathlib import Path
from radar.ledger import digest
from research_v4 import v18_archive as A,recovery_inventory as I

class Local:
    def __init__(self,src):self.src=src;self.downloads=[]
    def download(self,row,p):
        self.downloads.append(row["name"]);shutil.copyfile(self.src/row["name"],p)

class RecoveryInventory(unittest.TestCase):
    def test_resume_and_reject_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ledger=root/"ledger";ledger.mkdir();src=root/"src";src.mkdir();out=root/"out"
            rows=[];prev="GENESIS"
            for i in range(3):
                b={"observed_ms":i+1,"attempts":[{"rule_id":str(i),"stats":{"reason":"FAIL"}}]}
                r={"observed_ms":i+1,"scan_utc_ms":i+1,"prev_sha256":prev,
                   "compressed":base64.b64encode(zlib.compress(json.dumps(b).encode())).decode()}
                prev=digest(r);r["sha256"]=prev
                p=src/f"ledger-{i:06d}.jsonl";p.write_text(json.dumps(r)+"\n")
                rows.append(A.receipt(p,i))
            (ledger/A.MANIFEST).write_text(json.dumps({"schema":"EAR.v18.archive.v1","shards":rows}))
            store=Local(src)
            a=I.scan(ledger,out,store,"source",1);self.assertEqual(a["next_shard"],1)
            b=I.scan(ledger,out,store,"source",1);self.assertEqual(b["next_shard"],2)
            self.assertEqual(len(store.downloads),2);self.assertEqual(b["total_attempts"],2)
            before=(out/"progress.json").read_bytes()
            (src/"ledger-000002.jsonl").write_text("bad")
            with self.assertRaises(ValueError):I.scan(ledger,out,store,"source",1)
            self.assertEqual((out/"progress.json").read_bytes(),before)
