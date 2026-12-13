"""Incremental, read-only inventory of old V18 attempts.
Cold release shards are the authority. Never hydrate the entire archive or
change the native V18 state, decisions or frozen executor fingerprints.
"""
import argparse,gzip,hashlib,json,os,re,shutil,tempfile
from pathlib import Path
from radar.ledger import canonical,digest
from research_v4 import v18_archive as A,v18_replay as R,v18_history as H

SCHEMA="EAR.recovery.cold-inventory.v1"
MIB=1024**2
MAX_SEGMENT_RAW=64*MIB
MAX_SEGMENT_SHARDS=32

def line(x):return canonical(x).encode()+b"\n"

def read_receipt(path):
    if path.is_symlink() or path.stat().st_size>MAX_SEGMENT_RAW:
        raise ValueError("RECOVERY_SEGMENT_CAPACITY")
    if A.sha(path)!=path.name.removesuffix(".jsonl.gz").split("-")[-1]:
        raise ValueError("RECOVERY_SEGMENT_DIGEST")
    size=0;last=None;attempts=0
    with gzip.open(path,"rb") as f:
        while True:
            raw=f.readline(MAX_SEGMENT_RAW+1)
            if not raw:break
            size+=len(raw)
            if size>MAX_SEGMENT_RAW:raise ValueError("RECOVERY_SEGMENT_EXPANSION")
            if last is not None and last.get("kind")=="footer":raise ValueError("RECOVERY_SEGMENT_TRAILING")
            last=json.loads(raw)
            attempts+=int(last.get("kind")=="attempt")
    if not last or last.get("kind")!="footer" or last["attempts"]!=attempts:
        raise ValueError("RECOVERY_SEGMENT_INCOMPLETE")
    return last

def initial(root,rows):
    p=root/"progress.json"
    if not p.exists():return dict(schema=SCHEMA,next_shard=0,tail="GENESIS",clock=0,batches=0,attempts=0)
    s=json.loads(p.read_bytes())
    n=s["next_shard"]
    if s["schema"]!=SCHEMA or type(n) is not int or not 0<n<=len(rows) or s["prefix"]!=digest(rows[:n]):
        raise ValueError("RECOVERY_SOURCE_PREFIX_CHANGED")
    name=s["receipt"]
    if not re.fullmatch(r"segment-[0-9]{6}-[0-9]{6}-[a-f0-9]{64}\.jsonl\.gz",name):
        raise ValueError("RECOVERY_RECEIPT_NAME")
    footer=read_receipt(root/"receipts"/name)
    if footer["cursor"]!={k:s[k] for k in ("schema","next_shard","tail","clock","batches","attempts","prefix")}:
        raise ValueError("RECOVERY_CURSOR_MISMATCH")
    return s

def scan(ledger,root,store,source_commit,limit=8):
    ledger,root=Path(ledger),Path(root)
    rows=A.manifest(ledger)
    if not rows:raise ValueError("RECOVERY_SEALED_SOURCE_MISSING")
    if list(ledger.glob("ledger-*.jsonl")):raise ValueError("RECOVERY_UNSEALED_SOURCE")
    root.mkdir(parents=True,exist_ok=True)
    s=initial(root,rows);start=s["next_shard"]
    if start==len(rows):return {"status":"UP_TO_DATE","next_shard":start,"total_shards":len(rows)}
    if not 1<=limit<=MAX_SEGMENT_SHARDS:raise ValueError("RECOVERY_SHARD_LIMIT")
    disk=shutil.disk_usage(root)
    if disk.free-max(A.GIB,disk.total//10)<MAX_SEGMENT_RAW+4*A.MAX_SHARD:
        return {"status":"DEFERRED_STORAGE","next_shard":start,"total_shards":len(rows)}
    stats={"downloaded":0,"logical_bytes":0,"peak_raw_shard_bytes":0}
    next_index=start
    with tempfile.TemporaryDirectory(prefix="ear-cold-",dir=root) as tmp:
        tmp=Path(tmp);packed=tmp/"segment.gz"
        def files():
            nonlocal next_index
            for i in range(start,min(len(rows),start+MAX_SEGMENT_SHARDS)):
                row=rows[i];p=tmp/row["name"]
                store.download(row,p);A.verify(p,row)
                stats["downloaded"]+=1;stats["logical_bytes"]+=row["bytes"]
                stats["peak_raw_shard_bytes"]=max(stats["peak_raw_shard_bytes"],row["bytes"])
                last=None
                with p.open("rb") as f:
                    for raw in f:last=json.loads(raw)
                if last is None:raise ValueError("RECOVERY_EMPTY_SHARD")
                part=last.get("fragment")
                boundary=part is None or part["index"]+1==part["total"]
                next_index=i+1
                try:yield p
                finally:p.unlink(missing_ok=True)
                if next_index-start>=limit and boundary:return
            if next_index<len(rows) and not boundary:raise ValueError("RECOVERY_FRAGMENT_EXCEEDS_SEGMENT")
        total_raw=attempts=batches=0;tail=None
        with packed.open("wb") as raw,gzip.GzipFile(filename="",fileobj=raw,mode="wb",mtime=0,compresslevel=6) as out:
            def write(x):
                nonlocal total_raw
                payload=line(x);total_raw+=len(payload)
                if total_raw>MAX_SEGMENT_RAW:raise ValueError("RECOVERY_SEGMENT_CAPACITY")
                out.write(payload)
            write({"kind":"header","schema":SCHEMA,"start_shard":start,"source_commit":source_commit})
            for tail in R.iter_verified_files(files(),digest=digest,decode=H.decode,start=start,prev=s["tail"],last=s["clock"]):
                batches+=1
                for a in tail["attempts"]:
                    # Retain exact original attempt incl. rule, dataset, stats.
                    write({"kind":"attempt","batch_sha":tail["sha256"],"observed_ms":tail["observed_ms"],"attempt":a})
                    attempts+=1
            if tail is None:raise ValueError("RECOVERY_NO_VERIFIED_BATCH")
            cursor=dict(schema=SCHEMA,next_shard=next_index,tail=tail["sha256"],clock=tail["scan_utc_ms"],
                        batches=s["batches"]+batches,attempts=s["attempts"]+attempts,prefix=digest(rows[:next_index]))
            write({"kind":"footer","cursor":cursor,"attempts":attempts,"batches":batches})
        name=f"segment-{start:06d}-{next_index:06d}-{A.sha(packed)}.jsonl.gz"
        dest=root/"receipts"/name;dest.parent.mkdir(exist_ok=True)
        if dest.exists():
            if A.sha(dest)!=A.sha(packed):raise ValueError("RECOVERY_RECEIPT_COLLISION")
        else:os.link(packed,dest)
        if read_receipt(dest)["cursor"]!=cursor:raise ValueError("RECOVERY_READBACK")
        p=tmp/"progress.json";p.write_bytes(line({**cursor,"receipt":name}));os.replace(p,root/"progress.json")
    return {"status":"VERIFIED_INCREMENTAL_INVENTORY","next_shard":next_index,"total_shards":len(rows),
            "attempts":attempts,"batches":batches,"total_attempts":cursor["attempts"],
            "receipt_bytes":dest.stat().st_size,**stats,"research_only":True,"retested":False}

def main():
    p=argparse.ArgumentParser();p.add_argument("--ledger",type=Path,required=True);p.add_argument("--state",type=Path,required=True)
    p.add_argument("--source-commit",required=True);p.add_argument("--limit",type=int,default=8);a=p.parse_args()
    result=scan(a.ledger,a.state,A.ReleaseStore(os.environ["GITHUB_REPOSITORY"]),a.source_commit,a.limit)
    print("EAR_COLD_RECOVERY "+json.dumps(result,sort_keys=True),flush=True)
if __name__=="__main__":main()
