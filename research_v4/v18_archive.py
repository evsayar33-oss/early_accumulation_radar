"""Lossless cold storage for V18's physical hash-chain shards.

Release assets use content-addressed names. The manifest is committed with the
active ledger, only after every uploaded file is downloaded and byte-verified.
No archive is ever overwritten or deleted. Missing/corrupt archives fail closed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

TAG = "v18-evidence-archive-v1"
MANIFEST = "archive_manifest.json"
ROTATE_AT = 40 * 1024 * 1024
MAX_SHARD = 8 * 1024 * 1024
MAX_REPLAY = 1024 * 1024 * 1024
SHARDS_PER_RELEASE = 900
GIB = 1024 ** 3


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tag_for(row):
    index=int(row['name'].removeprefix('ledger-').removesuffix('.jsonl'))
    part=index//SHARDS_PER_RELEASE
    return TAG if not part else f'{TAG}-{part:06d}'


def gzip_file(path, target):
    with path.open('rb') as src, target.open('wb') as raw:
        with gzip.GzipFile(filename='',mode='wb',fileobj=raw,mtime=0,compresslevel=5) as out:
            shutil.copyfileobj(src,out)


def receipt(path, i):
    h=sha(path); size=path.stat().st_size
    base=f'v18-shard-{i:06d}-{h}'
    row=dict(name=path.name,sha256=h,bytes=size,asset=base+'.jsonl')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        packed=Path(tmp)/'transport.gz';gzip_file(path,packed)
        if packed.stat().st_size<size:
            transport=sha(packed)
            row.update(encoding='gzip',transport_bytes=packed.stat().st_size,
                       transport_sha256=transport,asset=base+'-'+transport+'.jsonl.gz')
    return row


def manifest(root):
    path = root / MANIFEST
    if not path.exists():
        return []
    obj = json.loads(path.read_text())
    if obj.get("schema") != "EAR.v18.archive.v1" or not isinstance(obj.get("shards"), list):
        raise ValueError("V18_ARCHIVE_MANIFEST_SCHEMA")
    rows = obj["shards"]
    if not rows:
        raise ValueError("V18_EMPTY_ARCHIVE_MANIFEST")
    for i, row in enumerate(rows):
        if (row.get("name") != f"ledger-{i:06d}.jsonl"
                or not re.fullmatch(r"[a-f0-9]{64}", row.get("sha256", ""))
                or type(row.get("bytes")) is not int or not 0 < row["bytes"] <= MAX_SHARD):
            raise ValueError("V18_ARCHIVE_MANIFEST_INVALID")
        base=f"v18-shard-{i:06d}-{row['sha256']}"
        if row.get('encoding')=='gzip':
            if (not re.fullmatch(r'[a-f0-9]{64}',row.get('transport_sha256',''))
                or type(row.get('transport_bytes')) is not int
                or not 0<row['transport_bytes']<row['bytes']
                or row.get('asset')!=base+'-'+row['transport_sha256']+'.jsonl.gz'):
                raise ValueError('V18_ARCHIVE_MANIFEST_INVALID')
        elif ('encoding' in row or 'transport_bytes' in row or 'transport_sha256' in row
              or row.get('asset')!=base+'.jsonl'):
            raise ValueError('V18_ARCHIVE_MANIFEST_INVALID')
    return rows


def verify(path, row):
    if not path.is_file() or path.stat().st_size != row["bytes"] or sha(path) != row["sha256"]:
        raise ValueError("V18_ARCHIVE_SHARD_INTEGRITY:" + row["name"])


def combined_files(root, *, streaming=False):
    rows = manifest(root)
    archived = []
    if rows:
        cache = os.getenv("V18_ARCHIVE_CACHE")
        if not cache:
            raise ValueError("V18_ARCHIVE_CACHE_REQUIRED")
        for r in rows:
            path = Path(cache) / r["name"]
            verify(path, r)
            archived.append(path)
    active = sorted(root.glob("ledger-*.jsonl"))
    files = archived + active
    if not streaming and sum(f.stat().st_size for f in files) > MAX_REPLAY:
        raise ValueError("V18_REPLAY_CAPACITY_REVIEW_REQUIRED")
    for i, path in enumerate(files):
        if path.name != f"ledger-{i:06d}.jsonl":
            raise ValueError("V18_MISSING_OR_DUPLICATE_SHARD")
    return files


class ReleaseStore:
    def __init__(self, repo):
        self.repo = repo

    def gh(self, *args, check=True):
        return subprocess.run(["gh", "release", *args, "--repo", self.repo],
                              check=check, capture_output=True, text=True)

    def exists(self, tag=TAG):
        return self.gh("view", tag, check=False).returncode == 0

    def ensure(self, tag=TAG):
        if not self.exists(tag):
            self.gh("create", tag, "--target", os.environ["GITHUB_SHA"], "--latest=false",
                    "--title", "V18 immutable evidence archive",
                    "--notes", "Content-addressed physical ledger shards. Do not delete or overwrite.")

    def download(self, row, destination):
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            self.gh("download", tag_for(row), "--pattern", row["asset"], "--dir", tmp)
            found = Path(tmp) / row["asset"]
            hydrated=Path(tmp)/'decoded.jsonl'
            if row.get('encoding')=='gzip':
                if found.stat().st_size!=row['transport_bytes'] or sha(found)!=row['transport_sha256']:
                    raise ValueError('V18_ARCHIVE_TRANSPORT_INTEGRITY')
                n=0
                with gzip.open(found,'rb') as src,hydrated.open('wb') as out:
                    while block:=src.read(1024*1024):
                        n+=len(block)
                        if n>row['bytes']:raise ValueError('V18_ARCHIVE_EXPANSION_LIMIT')
                        out.write(block)
            else:
                hydrated=found
            verify(hydrated,row)
            hydrated.replace(destination)
        verify(destination, row)

    def save(self, path, row, destination):
        # If a previous run uploaded successfully but failed before Git push,
        # verify and reuse that exact asset; never clobber any release asset.
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            candidate = Path(tmp) / row["asset"]
            if row.get('encoding')=='gzip':
                gzip_file(path,candidate)
                if candidate.stat().st_size!=row['transport_bytes'] or sha(candidate)!=row['transport_sha256']:
                    raise ValueError('V18_ARCHIVE_TRANSPORT_INTEGRITY')
            else:
                shutil.copyfile(path,candidate)
            result = self.gh("upload", tag_for(row), str(candidate), check=False)
            try:
                self.download(row, destination)
            except Exception:
                if result.returncode:
                    raise RuntimeError("V18_ARCHIVE_UPLOAD_OR_REUSE_FAILED") from None
                raise


def prepare(root, cache, store, *, threshold=ROTATE_AT, seal_all=False):
    """Hydrate and verify the chain; seal all active shards before publishing."""
    from research_v4.v18_adaptive import iter_state
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["V18_ARCHIVE_CACHE"] = str(cache.resolve())
    rows = manifest(root)
    # Do not download data that cannot fit the currently measured runner.
    active_bytes=sum(p.stat().st_size for p in root.glob('ledger-*.jsonl'))
    missing=sum(r['bytes'] for r in rows if not (cache/r['name']).exists())
    disk=shutil.disk_usage(cache)
    if missing+active_bytes+2*MAX_SHARD>max(0,disk.free-max(GIB,disk.total//10)):
        raise ValueError('V18_ARCHIVE_MEASURED_DISK_CAPACITY')
    for tag in sorted({tag_for(r) for r in rows}):
        if not store.exists(tag):raise ValueError('V18_ARCHIVE_RELEASE_MISSING')
    for row in rows:
        target = cache / row["name"]
        if not target.exists():
            store.download(row, target)
        verify(target, row)
    if not root.exists():
        return 0
    def chain_receipt():
        h=hashlib.sha256();n=0
        for x in iter_state(root):
            h.update(f"{x['scan_utc_ms']}:{x['sha256']}\n".encode());n+=1
        return n,h.hexdigest()
    before = chain_receipt()
    active = sorted(root.glob("ledger-*.jsonl"))
    if not active or (not seal_all and (
        sum(f.stat().st_size for f in active) <= threshold or len(active) < 2
    )):
        return 0
    moved = active if seal_all else active[:-1]
    new = list(rows)
    ensured=set()
    for path in moved:
        row=receipt(path,len(new))
        tag=tag_for(row)
        if tag not in ensured:store.ensure(tag);ensured.add(tag)
        store.save(path, row, cache / path.name)
        verify(cache / path.name, row)
        new.append(row)
    # SHA chain is checked again after rotation, across shard/fragment boundaries.
    tmp = root / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps({"schema":"EAR.v18.archive.v1","shards":new},sort_keys=True)+"\n")
    tmp.replace(root / MANIFEST)
    for path in moved:
        path.unlink()
    after = chain_receipt()
    if before != after:
        raise ValueError("V18_ARCHIVE_REPLAY_MISMATCH")
    return len(moved)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--seal-all", action="store_true",
                        help="Verify and archive every active shard before Git publication")
    args = parser.parse_args()
    moved = prepare(args.ledger, args.cache, ReleaseStore(args.repo), seal_all=args.seal_all)
    print("V18_ARCHIVE_VERIFIED", moved, "new sealed shards")


if __name__ == "__main__":
    main()
