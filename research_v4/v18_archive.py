"""Lossless cold storage for V18's physical hash-chain shards.

Release assets use content-addressed names. The manifest is committed with the
active ledger, only after every uploaded file is downloaded and byte-verified.
No archive is ever overwritten or deleted. Missing/corrupt archives fail closed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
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
DOWNLOAD_WORKERS = 4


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


def zstd_file(path, target, level=9):
    if level not in (9,15):raise ValueError("V18_ZSTD_LEVEL")
    with target.open("wb") as out:
        subprocess.run(["zstd","-q","-T1",f"-{level}","-c",str(path)],stdout=out,check=True,timeout=20 if level==15 else 60)


def decode_transport(found, hydrated, row):
    encoding=row["encoding"]
    def copy_bounded(src):
        n=0
        with hydrated.open("wb") as out:
            while block:=src.read(1024*1024):
                n+=len(block)
                if n>row["bytes"]:
                    raise ValueError("V18_ARCHIVE_EXPANSION_LIMIT")
                out.write(block)
    if encoding=="gzip":
        with gzip.open(found,"rb") as src:
            copy_bounded(src)
    elif encoding=="zstd":
        with subprocess.Popen(["zstd","-q","-d","-c","--long=27",str(found)],stdout=subprocess.PIPE) as proc:
            try:
                copy_bounded(proc.stdout)
                if proc.wait(timeout=60)!=0:
                    raise ValueError("V18_ARCHIVE_ZSTD_DECODE_FAILED")
            finally:
                if proc.poll() is None:
                    proc.kill();proc.wait()
    else:
        raise ValueError("V18_ARCHIVE_UNKNOWN_ENCODING")


def receipt(path, i, *, prepared_transport=None, measurement=None):
    h=sha(path); size=path.stat().st_size
    base=f'v18-shard-{i:06d}-{h}'
    row=dict(name=path.name,sha256=h,bytes=size,asset=base+'.jsonl')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        packed=Path(prepared_transport) if prepared_transport is not None else Path(tmp)/'transport.gz'
        gzip_file(path,packed)
        legacy_bytes=min(size,packed.stat().st_size)
        encoding,suffix="gzip",".jsonl.gz"
        # Opt-in until the independent Superlab reader is verified on main.
        # Compare actual encoded sizes; never increase storage to change codec.
        if os.environ.get("V18_ZSTD_WRITE")=="1" and shutil.which("zstd"):
            alternative=Path(tmp)/"transport.zst"
            try:
                zstd_file(path,alternative)
                if 0<alternative.stat().st_size<packed.stat().st_size:
                    shutil.copyfile(alternative,packed)
                    encoding,suffix="zstd",".jsonl.zst"
            except (OSError,subprocess.SubprocessError):
                pass # immutable gzip fallback is still available
        former_selected_bytes=min(size,packed.stat().st_size)
        if os.environ.get("V18_ZSTD_DENSE_WRITE")=="1" and os.environ.get("V18_ZSTD_WRITE")=="1" and shutil.which("zstd"):
            dense=Path(tmp)/"transport-dense.zst"
            try:
                zstd_file(path,dense,15)
                if 0<dense.stat().st_size<min(size,packed.stat().st_size):
                    shutil.copyfile(dense,packed)
                    encoding,suffix="zstd",".jsonl.zst"
            except (OSError,subprocess.SubprocessError):
                pass
        if packed.stat().st_size<size:
            transport=sha(packed)
            row.update(encoding=encoding,transport_bytes=packed.stat().st_size,
                       transport_sha256=transport,asset=base+'-'+transport+suffix)
    if measurement is not None:
        selected=row.get("transport_bytes",size)
        if selected>legacy_bytes:raise ValueError("V18_STORAGE_REGRESSION")
        measurement.update(raw_bytes=size,legacy_bytes=legacy_bytes,selected_bytes=selected,
                           saved_bytes=legacy_bytes-selected,previous_codec_bytes=former_selected_bytes,
                           additional_saved_bytes=former_selected_bytes-selected,codec=row.get("encoding","raw"),
                           sha256=h)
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
        if row.get('encoding') in ('gzip','zstd'):
            suffix={'gzip':'.jsonl.gz','zstd':'.jsonl.zst'}[row['encoding']]
            if (not re.fullmatch(r'[a-f0-9]{64}',row.get('transport_sha256',''))
                or type(row.get('transport_bytes')) is not int
                or not 0<row['transport_bytes']<row['bytes']
                or row.get('asset')!=base+'-'+row['transport_sha256']+suffix):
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


def sparse_required(root, scratch):
    """Select bounded streaming before a cold restore can fill the runner disk.

    Reserve space for raw archive files, a worst-case separate cache copy,
    active evidence, simultaneous transports and the existing disk reserve.
    No archive content or research configuration is changed.
    """
    raw = sum(row["bytes"] for row in manifest(root))
    active = sum(path.stat().st_size for path in root.glob("ledger-*.jsonl"))
    disk = shutil.disk_usage(scratch)
    available = max(0, disk.free - max(GIB, disk.total // 10))
    return 2 * raw + active + 2 * DOWNLOAD_WORKERS * MAX_SHARD > available


def sparse_enabled():
    return os.getenv("V18_SPARSE_ARCHIVE")=="1"


def sparse_files(root, *, cache=None, store=None, start=0, stop=None, include_active=True):
    """Read immutable shards in order without hydrating the entire history.
    A cache miss uses one disposable shard; the original is always verified.
    """
    root=Path(root);rows=manifest(root)
    cache=Path(cache or os.environ["V18_ARCHIVE_CACHE"])
    cache.mkdir(parents=True,exist_ok=True)
    store=store or ReleaseStore(os.environ["GITHUB_REPOSITORY"])
    end=len(rows) if stop is None else stop
    if not 0<=start<=end<=len(rows):raise ValueError("V18_SPARSE_RANGE")
    for row in rows[start:end]:
        p=cache/row["name"]
        if p.exists() or p.is_symlink():
            if p.is_symlink():raise ValueError("V18_SPARSE_SYMLINK")
            verify(p,row)
            yield p
        else:
            disk=shutil.disk_usage(cache)
            if disk.free-max(GIB,disk.total//10)<3*MAX_SHARD:
                raise ValueError("V18_SPARSE_DISK_CAPACITY")
            with tempfile.TemporaryDirectory(prefix="v18-sparse-",dir=cache) as tmp:
                p=Path(tmp)/row["name"];store.download(row,p);verify(p,row)
                yield p
    if include_active and end==len(rows):
        for i,p in enumerate(sorted(root.glob("ledger-*.jsonl")),len(rows)):
            if p.name!=f"ledger-{i:06d}.jsonl" or p.is_symlink() or p.stat().st_size>MAX_SHARD:
                raise ValueError("V18_SPARSE_ACTIVE_IDENTITY")
            yield p


def sparse_tail(root,n,*,cache=None,store=None):
    if n<1:raise ValueError("V18_SPARSE_TAIL")
    iterator=sparse_files(root,cache=cache,store=store,start=n-1,stop=n,include_active=False)
    try:
        p=next(iterator);last=None
        with p.open(encoding="utf8") as src:
            for last in src:pass
        if last is None:raise ValueError("V18_SPARSE_EMPTY_TAIL")
        from radar.ledger import digest
        row=json.loads(last);h=row.pop("sha256")
        if digest(row)!=h:raise ValueError("V18_SPARSE_TAIL_HASH")
        return {"sha256":h,"scan_utc_ms":row["scan_utc_ms"],"observed_ms":row["observed_ms"]}
    finally:iterator.close()


def verify_sparse_prefix(root,rows,n,*,cache=None,store=None):
    """A trusted sealed receipt plus exact remote transport identities.
    If metadata is absent, re-read that raw shard; never substitute zero
    or trust a disposable cache without its raw receipt.
    """
    if manifest(Path(root))!=rows or not 0<n<=len(rows):raise ValueError("V18_SPARSE_PREFIX_CHANGED")
    store=store or ReleaseStore(os.environ["GITHUB_REPOSITORY"])
    from research_v4.v18_archive_cache import remote_receipts
    prefix=rows[:n]
    verified=remote_receipts([{"rows":prefix}],store.repo)
    misses=0
    for i,row in enumerate(prefix):
        if row["name"] in verified:continue
        # Missing or mismatched remote metadata requires a fresh remote
        # download, even if a disposable local cache has valid raw bytes.
        directory=Path(cache or os.environ["V18_ARCHIVE_CACHE"])
        directory.mkdir(parents=True,exist_ok=True)
        disk=shutil.disk_usage(directory)
        if disk.free-max(GIB,disk.total//10)<3*MAX_SHARD:
            raise ValueError("V18_SPARSE_DISK_CAPACITY")
        with tempfile.TemporaryDirectory(prefix="v18-prefix-",dir=directory) as tmp:
            p=Path(tmp)/row["name"];store.download(row,p);verify(p,row)
        misses+=1
    print("V18_SPARSE_PREFIX "+json.dumps({"shards":n,"remote_digest_verified":n-misses,
          "raw_verified_fallback":misses,"logical_bytes":sum(r["bytes"] for r in prefix)},sort_keys=True),flush=True)


def verified_suffix(root,rows,n,*,cache=None,store=None):
    verify_sparse_prefix(root,rows,n,cache=cache,store=store)
    return sparse_files(root,cache=cache,store=store,start=n)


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
            if row.get('encoding') in ('gzip','zstd'):
                if found.stat().st_size!=row['transport_bytes'] or sha(found)!=row['transport_sha256']:
                    raise ValueError('V18_ARCHIVE_TRANSPORT_INTEGRITY')
                decode_transport(found,hydrated,row)
            else:
                hydrated=found
            verify(hydrated,row)
            hydrated.replace(destination)
        verify(destination, row)

    def save(self, path, row, destination, *, prepared_transport=None):
        # If a previous run uploaded successfully but failed before Git push,
        # verify and reuse that exact asset; never clobber any release asset.
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            candidate = Path(tmp) / row["asset"]
            if row.get('encoding') in ('gzip','zstd'):
                # Reuse the exact scratch encoding already used to build the receipt.
                # Verify the copied transport before any upload; no trust in a local path alone.
                if prepared_transport is None:
                    (gzip_file if row['encoding']=='gzip' else zstd_file)(path,candidate)
                    if row["encoding"]=="zstd" and (candidate.stat().st_size!=row["transport_bytes"] or sha(candidate)!=row["transport_sha256"]):
                        zstd_file(path,candidate,15)
                else:
                    shutil.copyfile(prepared_transport,candidate)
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


def replay_for_archive(root, rows, *, reuse_verified=False, cache=None, store=None):
    """Optimization only for native archive maintenance, not research or audit."""
    from research_v4 import v18_history, v18_replay, v18_replay_receipt as rr
    from research_v4.v18_adaptive import digest, iter_state, MAX_COMPRESSED_STATE
    version=rr.digest([sha(Path(__file__).with_name(name)) for name in
        ('v18_archive.py','v18_replay.py','v18_history.py','v18_adaptive.py','v18_replay_receipt.py')])
    prior=None
    sparse=sparse_enabled()
    if reuse_verified and rows and sparse:
        prior=rr.load(root,rows,version,lambda n:sparse_tail(root,n,cache=cache,store=store))
        if prior is not None:
            files=verified_suffix(root,rows,prior["shards"],cache=cache,store=store)
    elif reuse_verified and rows:
        files=combined_files(root,streaming=True)
        if sum(f.stat().st_size for f in files[len(rows):])>MAX_COMPRESSED_STATE:
            raise ValueError('V18_STATE_CAPACITY_ARCHIVE_REQUIRED')
        def physical_tail(n):
            line=None
            with files[n-1].open(encoding='utf8') as stream:
                for line in stream:pass
            record=json.loads(line)
            h=record.pop('sha256')
            if digest(record)!=h:raise ValueError('V18_LEDGER_HASH_CHAIN_CORRUPT')
            return {'sha256':h,'scan_utc_ms':record['scan_utc_ms']}
        prior=rr.load(root,rows,version,physical_tail)
    count=0;tail=None
    if prior is not None:
        count=prior['batches'];tail={'sha256':prior['tail_sha256'],'scan_utc_ms':prior['tail_scan_ms']}
        n=prior['shards']
        active=list(root.glob("ledger-*.jsonl"))
        suffix=files if sparse else files[n:]
        if n<len(rows) or active:
            for tail in v18_replay.iter_verified_files(suffix,digest=digest,decode=v18_history.decode,
                         start=n,prev=tail['sha256'],last=tail['scan_utc_ms']):
                count+=1
    elif sparse:
        if rows or list(root.glob("ledger-*.jsonl")):
            for tail in v18_replay.iter_verified_files(sparse_files(root,cache=cache,store=store),
                            digest=digest,decode=v18_history.decode):count+=1
    else:
        for tail in iter_state(root):count+=1
    if reuse_verified:
        print('V18_PERSISTENT_REPLAY',json.dumps({'reused_batches':prior['batches'] if prior else 0,
            'decoded_batches':count-(prior['batches'] if prior else 0),'logical_batches':count},sort_keys=True),flush=True)
    return count,tail,version


def prepare(root, cache, store, *, threshold=ROTATE_AT, seal_all=False, reuse_verified=False):
    """Hydrate and verify the chain; seal all active shards before publishing."""
    from research_v4.v18_adaptive import iter_state
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["V18_ARCHIVE_CACHE"] = str(cache.resolve())
    rows = manifest(root)
    # Hydrate missing or damaged local scratch copies only. The immutable
    # remote asset remains the authority; a corrupt copy never becomes evidence.
    pending = []
    if not sparse_enabled():
        for row in rows:
            try:
                verify(cache / row["name"], row)
            except ValueError:
                pending.append(row)
    active_bytes=sum(p.stat().st_size for p in root.glob('ledger-*.jsonl'))
    workers=min(DOWNLOAD_WORKERS,max(1,len(pending)))
    missing=sum(r['bytes'] for r in pending)
    disk=shutil.disk_usage(cache)
    # Reserve simultaneous transport + decoded scratch files for every worker.
    if missing+active_bytes+2*workers*MAX_SHARD>max(0,disk.free-max(GIB,disk.total//10)):
        raise ValueError('V18_ARCHIVE_MEASURED_DISK_CAPACITY')
    for tag in sorted({tag_for(r) for r in rows}):
        if not store.exists(tag):raise ValueError('V18_ARCHIVE_RELEASE_MISSING')
    def hydrate(row):
        target=cache / row["name"]
        store.download(row,target)
        verify(target,row)
    if pending:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for _ in pool.map(hydrate,pending):
                pass
    print("V18_ARCHIVE_HYDRATION",json.dumps({
        "shards":len(rows),"downloaded_shards":len(pending),"reused_shards":None if sparse_enabled() else len(rows)-len(pending),
        "mode":"SPARSE_VERIFIED" if sparse_enabled() else "FULL_HYDRATION",
        "logical_bytes":sum(r["bytes"] for r in rows),
        "downloaded_transport_bytes":sum(r.get("transport_bytes",r["bytes"]) for r in pending),
        "workers":workers},sort_keys=True),flush=True)
    if not root.exists():
        return 0
    # Validate every logical batch and fragment once. Rotating files cannot
    # change that verified result if their ordered physical bytes are identical.
    from research_v4 import v18_replay_receipt as rr
    logical_batches,tail,version=replay_for_archive(root,rows,reuse_verified=reuse_verified,cache=cache,store=store)
    active = sorted(root.glob("ledger-*.jsonl"))
    if not active or (not seal_all and (
        sum(f.stat().st_size for f in active) <= threshold or len(active) < 2
    )):
        if reuse_verified and rows and not active:
            rr.write(root,rr.proof(rows,tail,logical_batches,version))
        return 0
    moved = active if seal_all else active[:-1]
    new = list(rows)
    ensured=set()
    reused_transports=0
    reused_zstd_transports=0
    reused_transport_bytes=0
    measurements=[]
    for path in moved:
        # One bounded scratch encoding per shard; the upload still verifies the
        # exact transport hash, downloads it and verifies the raw shard hash.
        with tempfile.TemporaryDirectory(prefix="v18-transport-",dir=cache) as scratch:
            packed=Path(scratch)/'transport.gz'
            measured={}
            row=receipt(path,len(new),prepared_transport=packed,measurement=measured)
            tag=tag_for(row)
            if tag not in ensured:store.ensure(tag);ensured.add(tag)
            if isinstance(store,ReleaseStore):
                store.save(path,row,cache/path.name,prepared_transport=packed)
                if row.get('encoding') in ('gzip','zstd'):
                    reused_transports+=int(row['encoding']=='gzip')
                    reused_zstd_transports+=int(row['encoding']=='zstd')
                    reused_transport_bytes+=row['transport_bytes']
            else:
                store.save(path,row,cache/path.name)
            verify(cache/path.name,row)
            measurements.append(measured)
            new.append(row)
    print("V18_ARCHIVE_TRANSPORT_REUSE",json.dumps({
        "sealed_shards":len(moved),"reused_gzip_encodings":reused_transports,
        "reused_zstd_encodings":reused_zstd_transports,
        "reused_transport_bytes":reused_transport_bytes},sort_keys=True),flush=True)
    # Compare the complete ordered file identity, not a partial/sample checksum.
    # All old archive bytes were verified, and every new archive was downloaded
    # and verified. Avoid a second expensive logical decompression of these
    # exact same immutable bytes. Keep original local files until this passes.
    before=[(r["name"],r["bytes"],r["sha256"]) for r in rows]
    before.extend((p.name,p.stat().st_size,sha(p)) for p in active)
    manifest_path=root/MANIFEST
    original=manifest_path.read_bytes() if manifest_path.exists() else None
    tmp=root/(MANIFEST+".tmp")
    with tempfile.TemporaryDirectory(prefix="v18-rotation-",dir=root.parent) as backup:
        backup=Path(backup)
        try:
            tmp.write_text(json.dumps({"schema":"EAR.v18.archive.v1","shards":new},sort_keys=True)+"\n")
            for path in moved:path.replace(backup/path.name)
            tmp.replace(manifest_path)
            after=[]
            if sparse_enabled():
                # Prior logical replay verified the old manifest. Every new
                # moved shard was independently downloaded and checked above.
                if manifest(root)!=new:raise ValueError("V18_SPARSE_MANIFEST_CHANGED")
                after.extend((r["name"],r["bytes"],r["sha256"]) for r in new)
                for path in sorted(root.glob("ledger-*.jsonl")):
                    after.append((path.name,path.stat().st_size,sha(path)))
            else:
                for path in combined_files(root,streaming=True):
                    after.append((path.name,path.stat().st_size,sha(path)))
            if before!=after:
                raise ValueError("V18_ARCHIVE_REPLAY_MISMATCH")
            if reuse_verified and len(moved)==len(active):
                rr.write(root,rr.proof(new,tail,logical_batches,version))
        except BaseException:
            if original is None:manifest_path.unlink(missing_ok=True)
            else:
                tmp.write_bytes(original);tmp.replace(manifest_path)
            for path in backup.iterdir():path.replace(root/path.name)
            raise
        finally:tmp.unlink(missing_ok=True)
    print("V18_ARCHIVE_PHYSICAL_EQUIVALENCE",{"logical_batches":logical_batches,
          "shards":len(before),"new_sealed_shards":len(moved)},flush=True)
    # Report actual encoded bytes only AFTER exact remote readback and ordered
    # manifest equivalence. Counterfactual is the former codec on identical bytes.
    totals={k:sum(m[k] for m in measurements) for k in ("raw_bytes","legacy_bytes","selected_bytes","saved_bytes","previous_codec_bytes","additional_saved_bytes")}
    print("V18_ARCHIVE_MEASURED_SAVINGS",json.dumps({**totals,
          "shards":len(measurements),"zstd_shards":sum(m["codec"]=="zstd" for m in measurements),
          "roundtrip_verified":True,"manifest_equivalence_verified":True,
          "publication_verified":False},sort_keys=True),flush=True)
    return len(moved)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--seal-all", action="store_true",
                        help="Verify and archive every active shard before Git publication")
    parser.add_argument("--reuse-verified-replay", action="store_true",
                        help="Use a prior trusted evidence-branch receipt for archive maintenance only")
    args = parser.parse_args()
    moved = prepare(args.ledger, args.cache, ReleaseStore(args.repo), seal_all=args.seal_all,
                    reuse_verified=args.reuse_verified_replay)
    print("V18_ARCHIVE_VERIFIED", moved, "new sealed shards")


if __name__ == "__main__":
    main()
