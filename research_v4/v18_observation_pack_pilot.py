"""Read-only pilot for lossless shared ternary feature encoding."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import zlib

SCHEMA="EAR.observation-pack.v1"
MAX_RAW=64*1024*1024
MAX_SAMPLES=3

def canonical(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()

def encode(batch):
    rows=batch["observations"]
    keys=sorted({key for row in rows for key,value in row["features"].items() if type(value) is bool})
    ranks={k:i for i,k in enumerate(keys)}
    n=(len(keys)+7)//8
    packed=[]
    for row in rows:
        mask=bytearray(n);truth=bytearray(n);extra={}
        for k,v in row["features"].items():
            if type(v) is not bool:
                extra[k]=v
                continue
            i=ranks[k];mask[i//8]|=1<<(i%8)
            if v:truth[i//8]|=1<<(i%8)
        packed.append([{k:v for k,v in row.items() if k!="features"},
                       base64.b64encode(mask).decode(),base64.b64encode(truth).decode(),extra])
    return {"schema":SCHEMA,"keys":keys,"batch":{k:v for k,v in batch.items() if k!="observations"},"rows":packed}

def decode(payload):
    if payload["schema"]!=SCHEMA:raise ValueError("invalid pack schema")
    keys=payload["keys"];n=(len(keys)+7)//8
    if keys!=sorted(set(keys)):raise ValueError("invalid feature dictionary")
    if "observations" in payload["batch"]:raise ValueError("duplicate observation field")
    rows=[]
    for row,p,t,extra in payload["rows"]:
        mask=base64.b64decode(p,validate=True);truth=base64.b64decode(t,validate=True)
        if len(mask)!=n or len(truth)!=n or any(v&~m for m,v in zip(mask,truth)):
            raise ValueError("invalid feature bitmask")
        if n and len(keys)%8 and mask[-1]>> (len(keys)%8):
            raise ValueError("invalid unused bits")
        features=dict(extra)
        for i,k in enumerate(keys):
            if mask[i//8]&(1<<(i%8)):
                if k in features:raise ValueError("duplicate feature")
                features[k]=bool(truth[i//8]&(1<<(i%8)))
        if "features" in row:raise ValueError("duplicate features field")
        rows.append({**row,"features":features})
    return {**payload["batch"],"observations":rows}

def benchmark(batch):
    raw=canonical(batch);packed=canonical(encode(batch))
    if canonical(decode(json.loads(packed)))!=raw:raise ValueError("logical roundtrip mismatch")
    old=zlib.compress(raw,9);new=zlib.compress(packed,9)
    return {"original_bytes":len(raw),"packed_bytes":len(packed),"original_zlib_bytes":len(old),
            "packed_zlib_bytes":len(new),"observations":len(batch["observations"]),
            "sha256":hashlib.sha256(raw).hexdigest(),"exact":True,
            "savings_fraction":1-len(new)/len(old)}

def bounded_decompress(encoded):
    d=zlib.decompressobj()
    raw=d.decompress(base64.b64decode(encoded,validate=True),MAX_RAW+1)
    if len(raw)>MAX_RAW or not d.eof or d.unconsumed_tail or d.unused_data:
        raise ValueError("sample exceeds bounded complete decode")
    return raw

def main():
    from research_v4.v18_archive import manifest,ReleaseStore
    parser=argparse.ArgumentParser()
    parser.add_argument("--ledger",type=Path,required=True)
    parser.add_argument("--repo",required=True)
    args=parser.parse_args()
    shards=manifest(args.ledger)
    if not shards:raise ValueError("no immutable samples")
    # Sample three fixed eras. Complete logical batches may span multiple
    # physical shards; never treat an incomplete fragment as evidence.
    width=6
    starts=sorted({0,max(0,len(shards)//2-width//2),max(0,len(shards)-width)})[:MAX_SAMPLES]
    store=ReleaseStore(args.repo)
    results=[]
    with tempfile.TemporaryDirectory(prefix="ear-pack-pilot-") as tmp:
        for i in starts:
            parts=[];part_id=None;part_total=0;receipts=[];found=False;size=0
            for receipt in shards[i:i+width]:
                path=Path(tmp)/receipt["name"]
                store.download(receipt,path)
                with path.open() as stream:
                    for line in stream:
                        record=json.loads(line);fragment=record.get("fragment")
                        if fragment is None:
                            parts=[];part_id=None;receipts=[];size=0
                            encoded=record["compressed"];sources=[receipt["sha256"]]
                        else:
                            if fragment["index"]==0:
                                parts=[];part_id=fragment["id"];part_total=fragment["total"];receipts=[];size=0
                            if part_id!=fragment["id"] or len(parts)!=fragment["index"] or part_total!=fragment["total"]:
                                parts=[];part_id=None;receipts=[];size=0
                                continue
                            size+=len(record["compressed"])
                            if size>32*1024*1024:
                                parts=[];part_id=None;receipts=[];size=0
                                continue
                            parts.append(record["compressed"])
                            if receipt["sha256"] not in receipts:receipts.append(receipt["sha256"])
                            if len(parts)<part_total:continue
                            from radar.ledger import digest
                            encoded="".join(parts)
                            if digest(encoded)!=part_id:raise ValueError("fragment hash mismatch")
                            sources=receipts[:]
                            parts=[];part_id=None;receipts=[];size=0
                        try:
                            batch=json.loads(bounded_decompress(encoded))
                        except ValueError as exc:
                            if str(exc)!="sample exceeds bounded complete decode":raise
                            print("V18_OBSERVATION_PACK_SAMPLE_BOUND",receipt["name"],flush=True)
                            continue
                        if not batch.get("observations"):continue
                        report=benchmark(batch)
                        report.update(shard=receipt["name"],original_shard_sha256=sources,era_start=i)
                        print("V18_OBSERVATION_PACK_PILOT",json.dumps(report,sort_keys=True),flush=True)
                        results.append(report);found=True;break
                path.unlink()
                if found:break
    if not results:raise ValueError("no complete sample with observations")
    old=sum(r["original_zlib_bytes"] for r in results);new=sum(r["packed_zlib_bytes"] for r in results)
    print("V18_OBSERVATION_PACK_TOTAL",json.dumps({"sample_count":len(results),"original_zlib_bytes":old,
        "packed_zlib_bytes":new,"savings_fraction":1-new/old,"exact":True,"production_enabled":False}),flush=True)

if __name__=="__main__":main()
