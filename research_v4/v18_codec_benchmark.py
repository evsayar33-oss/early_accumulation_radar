"""Read-only bounded comparison of existing V18 shard transport codecs."""
from __future__ import annotations

import argparse
import gzip
import io
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

MAX_SAMPLE_BYTES = 8 * 1024 * 1024
MAX_SAMPLES = 3


def benchmark(raw, row):
    if not 0 < len(raw) <= MAX_SAMPLE_BYTES:
        raise ValueError("sample size outside benchmark bound")
    if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("sample does not match immutable receipt")
    original = row.get("transport_bytes", len(raw))
    result = {"name": row["name"], "sha256": row["sha256"],
              "raw_bytes": len(raw), "existing_transport_bytes": original, "codecs": []}
    for level in (7, 9):
        start = time.monotonic()
        buffer = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0,
                           compresslevel=level) as stream:
            stream.write(raw)
        encoded = buffer.getvalue()
        encode_seconds = time.monotonic() - start
        start = time.monotonic()
        decoded = gzip.decompress(encoded)
        decode_seconds = time.monotonic() - start
        if decoded != raw:
            raise ValueError("codec roundtrip mismatch")
        result["codecs"].append({"codec": f"gzip-{level}", "bytes": len(encoded),
                                 "encode_seconds": round(encode_seconds, 4),
                                 "decode_seconds": round(decode_seconds, 4), "exact": True})
    for level in (3, 9, 15):
        start = time.monotonic()
        encoded = subprocess.run(["zstd", "-q", "-T1", f"-{level}", "-c"],
                                 input=raw, capture_output=True, check=True, timeout=20).stdout
        encode_seconds = time.monotonic() - start
        start = time.monotonic()
        decoded = subprocess.run(["zstd", "-q", "-d", "-c"], input=encoded,
                                 capture_output=True, check=True, timeout=20).stdout
        decode_seconds = time.monotonic() - start
        if decoded != raw:
            raise ValueError("codec roundtrip mismatch")
        result["codecs"].append({"codec": f"zstd-{level}", "bytes": len(encoded),
                                 "encode_seconds": round(encode_seconds, 4),
                                 "decode_seconds": round(decode_seconds, 4), "exact": True})
    return result


# Deterministic gear-hash content-defined boundaries. This is a bounded
# pilot, not a new archive format or a claim that already compressed data
# will deduplicate. Never upload a second copy of the authoritative evidence.
GEAR=tuple(int.from_bytes(hashlib.sha256(bytes([i])).digest()[:8],"big") for i in range(256))
MIN_CHUNK=64*1024
AVG_CHUNK=256*1024
MAX_CHUNK=1024*1024


def chunks(raw):
    start=0
    rolling=0
    for i,byte in enumerate(raw,1):
        rolling=((rolling<<1)+GEAR[byte])&((1<<64)-1)
        n=i-start
        if n>=MIN_CHUNK and (n>=MAX_CHUNK or rolling&(AVG_CHUNK-1)==0):
            yield raw[start:i]
            start=i;rolling=0
    if start<len(raw):yield raw[start:]


def cdc_benchmark(samples):
    if not 0<len(samples)<=MAX_SAMPLES:raise ValueError("CDC sample count")
    start=time.monotonic()
    store={};manifests=[];existing=raw_total=references=0
    for raw,row in samples:
        if not 0<len(raw)<=MAX_SAMPLE_BYTES or len(raw)!=row["bytes"] or hashlib.sha256(raw).hexdigest()!=row["sha256"]:
            raise ValueError("CDC immutable sample identity")
        raw_total+=len(raw);existing+=row.get("transport_bytes",len(raw))
        refs=[]
        for part in chunks(raw):
            digest=hashlib.sha256(part).hexdigest()
            if digest not in store:
                encoded=subprocess.run(["zstd","-q","-T1","-3","-c"],input=part,capture_output=True,check=True,timeout=20).stdout
                # A noncompressible chunk must not inflate the physical store.
                store[digest]=(len(part),encoded if len(encoded)<len(part) else part,len(encoded)<len(part))
            n,encoded,compressed=store[digest]
            refs.append([digest,n]);references+=1
        manifests.append({"name":row["name"],"bytes":len(raw),"sha256":row["sha256"],"chunks":refs})
    index={d:{"raw_bytes":n,"stored_bytes":len(p),"encoding":"zstd" if c else "raw"} for d,(n,p,c) in store.items()}
    manifest_bytes=len(json.dumps({"schema":"EAR.V18.CDC.PILOT.1","files":manifests,"chunks":index},sort_keys=True,separators=(",",":")).encode())
    physical=sum(len(x[1]) for x in store.values())+manifest_bytes
    encode_seconds=time.monotonic()-start
    start=time.monotonic()
    # Independent byte reconstruction from only the candidate index and
    # compressed chunks, never from input bytes as the restoration source.
    for raw,file in zip((x[0] for x in samples),manifests):
        digest=hashlib.sha256();length=0
        for key,n in file["chunks"]:
            size,encoded,compressed=store[key]
            part=(subprocess.run(["zstd","-q","-d","-c"],input=encoded,capture_output=True,check=True,timeout=20).stdout if compressed else encoded)
            if len(part)!=size or size!=n or hashlib.sha256(part).hexdigest()!=key:raise ValueError("CDC chunk readback")
            digest.update(part);length+=len(part)
        if length!=file["bytes"] or digest.hexdigest()!=file["sha256"]:raise ValueError("CDC full file readback")
    return {"sample_count":len(samples),"raw_bytes":raw_total,"existing_transport_bytes":existing,
            "unique_chunks":len(store),"chunk_references":references,"manifest_bytes":manifest_bytes,
            "candidate_physical_bytes":physical,"net_saved_bytes":existing-physical,
            "net_saving_pct":round(100*(existing-physical)/existing,3),"encode_seconds":round(encode_seconds,3),
            "decode_seconds":round(time.monotonic()-start,3),"exact":True,
            "candidate_only":True,"production_format_changed":False}


def main():
    from research_v4.v18_archive import manifest, ReleaseStore
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()
    rows = manifest(args.ledger)
    # Use old, middle and latest full-sized gzip shards; no cherry-picking by result.
    candidates = [row for row in rows if row.get("encoding") == "gzip"
                  and MAX_SAMPLE_BYTES // 2 <= row["bytes"] <= MAX_SAMPLE_BYTES]
    if not candidates:
        raise ValueError("no eligible real archive samples")
    indices = sorted({0, len(candidates) // 2, len(candidates) - 1})[:MAX_SAMPLES]
    store = ReleaseStore(args.repo)
    samples=[]
    with tempfile.TemporaryDirectory(prefix="v18-codec-benchmark-") as scratch:
        for index in indices:
            row = candidates[index]
            target = Path(scratch) / row["name"]
            store.download(row, target)
            with target.open("rb") as stream:
                raw = stream.read(MAX_SAMPLE_BYTES + 1)
            print("V18_CODEC_BENCHMARK", json.dumps(benchmark(raw, row), sort_keys=True), flush=True)
            samples.append((raw,row))
        print("V18_CDC_BENCHMARK",json.dumps(cdc_benchmark(samples),sort_keys=True),flush=True)


if __name__ == "__main__":
    main()
