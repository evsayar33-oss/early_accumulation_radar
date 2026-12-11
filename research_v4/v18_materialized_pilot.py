"""One read-only real archive cold/warm projection parity benchmark."""
import gc
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from research_v4 import v18_adaptive as a,v18_archive as ar,v18_replay as replay,v18_history as history
from research_v4 import v18_materialized_projection as p

PINS=('8713729ea6d53da3324d88966251a7f15b0ea623','fc973ff6f08af09c4f8f88d1badc3e0474c20abc')
MANIFEST='research_archive/v18/ledger/archive_manifest.json'


def main():
    with tempfile.TemporaryDirectory(prefix='v18-projection-pilot-',dir=os.environ['RUNNER_TEMP']) as tmp:
        root=Path(tmp);manifests=[]
        for i,pin in enumerate(PINS):
            subprocess.run(['git','fetch','-q','--depth=1','origin',pin],check=True)
            actual=subprocess.check_output(['git','rev-parse','FETCH_HEAD'],text=True).strip()
            if actual!=pin:raise ValueError('immutable evidence pin mismatch')
            folder=root/str(i);folder.mkdir()
            (folder/ar.MANIFEST).write_bytes(subprocess.check_output(['git','show',pin+':'+MANIFEST]))
            manifests.append(ar.manifest(folder))
        prefix,rows=manifests
        if not len(prefix)<len(rows) or rows[:len(prefix)]!=prefix:raise ValueError('manifest not exact extension')
        raw_bytes=sum(x['bytes'] for x in rows)
        disk=shutil.disk_usage(root)
        if raw_bytes+p.LIMIT+ar.MAX_SHARD*8>disk.free-max(ar.GIB,disk.total//10):raise ValueError('pilot disk capacity')
        cache=root/'raw';cache.mkdir();store=ar.ReleaseStore(os.environ['GITHUB_REPOSITORY'])
        def download(row):
            dest=cache/row['name'];store.download(row,dest);ar.verify(dest,row)
        with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(download,rows))
        files=[cache/x['name'] for x in rows]
        start=time.monotonic()
        old=p.Projection(a.source.COHORT).advance(replay.iter_verified_files(files[:len(prefix)],digest=a.digest,decode=history.decode))
        cold_prefix=time.monotonic()-start
        trusted_prefix=old.prefix(prefix);snapshot=root/'projection.gz'
        start=time.monotonic();receipt=p.save(old,snapshot,prefix);save_seconds=time.monotonic()-start
        del old;gc.collect()
        start=time.monotonic()
        warm=p.load(snapshot,receipt,trusted_prefix,cohort=a.source.COHORT)
        warm.advance(replay.iter_verified_files(files[len(prefix):],digest=a.digest,decode=history.decode,
                   start=len(prefix),prev=trusted_prefix['tail']['sha256'],last=trusted_prefix['tail']['scan_utc_ms']))
        warm_seconds=time.monotonic()-start
        actual=warm.fingerprint();counts={'observations':len(warm.state[0]),'attempts':warm.summary.attempts,
                                       'forward_registrations':len(warm.summary.forward[0]),'batches':warm.summary.batches}
        del warm;gc.collect()
        start=time.monotonic()
        full=p.Projection(a.source.COHORT).advance(replay.iter_verified_files(files,digest=a.digest,decode=history.decode))
        cold_seconds=time.monotonic()-start
        if actual!=full.fingerprint():raise ValueError('incremental projection differs from genesis')
        print('V18_DURABLE_PROJECTION_PILOT '+json.dumps(dict(status='EXACT_GENESIS_PROJECTION_PARITY',
            pins=PINS,prefix_batches=trusted_prefix['batches'],suffix_batches=counts['batches']-trusted_prefix['batches'],
            prefix_shards=len(prefix),total_shards=len(rows),snapshot_bytes=receipt['bytes'],
            logical_archive_bytes=raw_bytes,projection_sha256=actual,cold_prefix_seconds=cold_prefix,
            save_seconds=save_seconds,warm_restore_and_suffix_seconds=warm_seconds,
            full_replay_seconds=cold_seconds,counts=counts,production_selection=False),sort_keys=True),flush=True)


if __name__=='__main__':main()
