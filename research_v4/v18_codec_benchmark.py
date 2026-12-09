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
    for level in (3, 9):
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
    with tempfile.TemporaryDirectory(prefix="v18-codec-benchmark-") as scratch:
        for index in indices:
            row = candidates[index]
            target = Path(scratch) / row["name"]
            store.download(row, target)
            with target.open("rb") as stream:
                raw = stream.read(MAX_SAMPLE_BYTES + 1)
            print("V18_CODEC_BENCHMARK", json.dumps(benchmark(raw, row), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
