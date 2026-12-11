"""Optional cross-run materialization, pinned by the authoritative evidence branch.

The full archive is always retained and physically checked. The cache is never
an evidence source: a missing, invalid, old-code or over-budget snapshot causes
a full replay. Only a fully replayed sealed prefix may publish a cache receipt.
"""
from collections import Counter
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from research_v4 import v18_archive as archive, v18_replay, v18_replay_receipt as rr
from research_v4.v18_history import available_memory, MIB, GIB
from research_v4.v18_projected_history import ProjectedHistory
from research_v4.v18_replay_summary import ReplaySummary
from radar.ledger import digest

SCHEMA='EAR.v18.materialized.v1'
RECEIPT='materialized_receipt.json'
FILE='state.json.gz'
MAX_COMPRESSED=256*MIB
MAX_RAW=GIB
MAX_SUFFIX_SHARDS=16
REFRESH_SUFFIX_SHARDS=8
SHA=re.compile(r'[a-f0-9]{64}')


def fingerprint():
    root=Path(__file__).parent
    files=sorted(root.glob('v18_*.py'))+[root.parent/'radar'/'ledger.py']
    return rr.digest({'files':[(p.name,archive.sha(p)) for p in files],
        'python':list(sys.version_info[:3]),'eaverse':os.getenv('V18_EAVERSE_PIN','LOCAL_TEST'),
        'superlab':os.getenv('V18_SUPERLAB_PIN','LOCAL_TEST')})


def raw_budget(directory):
    usage=shutil.disk_usage(directory)
    return max(0,min(MAX_RAW,available_memory()//8,usage.free-max(GIB,usage.total//10)))


def receipt(root, rows, *, version=None):
    try:
        p=Path(root)/RECEIPT
        if p.stat().st_size>4096:return None
        r=json.loads(p.read_bytes())
        if set(r)!={'schema','version','shards','manifest_sha256','batches','tail_sha256',
                   'tail_scan_ms','observed_ms','sha256','bytes','raw_bytes'}:return None
        if r['schema']!=SCHEMA or r['version']!=(version or fingerprint()):return None
        if any(not isinstance(r[k],str) or not SHA.fullmatch(r[k]) for k in ('sha256','tail_sha256','manifest_sha256')):return None
        if any(type(r[k]) is not int or r[k]<=0 for k in ('shards','batches','bytes','raw_bytes','tail_scan_ms','observed_ms')):return None
        if not 0<=len(rows)-r['shards']<=MAX_SUFFIX_SHARDS:return None
        if r['bytes']>MAX_COMPRESSED or r['raw_bytes']>MAX_RAW:return None
        if rr.digest(rows[:r['shards']])!=r['manifest_sha256']:return None
        return r
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None


def encode(prior,state,summary):
    # JSON object insertion order is preserved. Tuple-keyed coverage debt is
    # encoded explicitly; no pickle or executable data is accepted.
    coverage={m:{**s,'debt':[[list(k),list(v)] for k,v in s['debt'].items()]}
              for m,s in summary.coverage.items()}
    counters={k:getattr(summary,k) for k in ('cohort','cohort_seen','attempts','asset_scans',
                                             'asset_registrations','v8_latest','batches')}
    return {'state':list(state),'summary':{**counters,'coverage':coverage,
            'forward':list(summary.forward),'v8_counts':dict(summary.v8_counts),
            'v8_complete':sorted(summary.v8_complete)},
            'history':{'count':prior.count,'tail':prior.tail,
            'catalogues':[base64.b64encode(x).decode('ascii') for x in prior.catalogues]}}


def decode(obj, r, cohort):
    if set(obj)!={'state','summary','history'}:raise ValueError('materialized shape')
    state=obj['state'];s=obj['summary'];h=obj['history']
    if (len(state)!=7 or any(not isinstance(x,dict) for x in state[:6]) or
            type(state[6]) is not int or s['cohort']!=cohort or
            h['count']!=r['batches'] or s['batches']!=r['batches']):
        raise ValueError('materialized state identity')
    tail=h['tail']
    if any(tail[k]!=r[k] for k in ('observed_ms',)) or tail['sha256']!=r['tail_sha256'] or tail['scan_utc_ms']!=r['tail_scan_ms']:
        raise ValueError('materialized tail mismatch')
    p=ProjectedHistory()
    p.catalogues=[base64.b64decode(x,validate=True) for x in h['catalogues']]
    p.catalogue_bytes=sum(map(len,p.catalogues))
    if p.catalogue_bytes>p.budget:raise ValueError('materialized catalogue capacity')
    p.count=h['count'];p.tail=tail
    summary=ReplaySummary(cohort)
    for k in ('cohort_seen','attempts','asset_scans','asset_registrations','v8_latest','batches'):
        setattr(summary,k,s[k])
    summary.coverage={m:{**v,'debt':{tuple(k):tuple(x) for k,x in v['debt']}} for m,v in s['coverage'].items()}
    summary.forward=tuple(s['forward'])
    summary.v8_counts=Counter(s['v8_counts']);summary.v8_complete=set(s['v8_complete'])
    return p,(tuple(state),summary)


def physical_tail(file):
    last=None
    with file.open(encoding='utf8') as src:
        for last in src:pass
    if last is None:raise ValueError('empty sealed tail')
    row=json.loads(last);h=row.pop('sha256')
    if digest(row)!=h:raise ValueError('sealed tail digest')
    return h,row['scan_utc_ms'],row['observed_ms']


def load(root,directory,cohort):
    root,directory=Path(root),Path(directory)
    if list(root.glob('ledger-*.jsonl')):return None
    rows=archive.manifest(root);r=receipt(root,rows)
    if r is None:return None
    path=directory/FILE
    try:
        if path.stat().st_size!=r['bytes'] or archive.sha(path)!=r['sha256'] or r['raw_bytes']>raw_budget(directory):
            return None
        with gzip.open(path,'rb') as src:
            raw=src.read(r['raw_bytes']+1)
        if len(raw)!=r['raw_bytes']:return None
        p,initial=decode(json.loads(raw),r,cohort)
    except (OSError,EOFError,ValueError,TypeError,KeyError,AttributeError):return None
    # Do NOT catch archive errors: a cached projection cannot mask damage.
    files=archive.combined_files(root,streaming=True)
    if physical_tail(files[r['shards']-1])!=(r['tail_sha256'],r['tail_scan_ms'],r['observed_ms']):
        raise ValueError('V18_MATERIALIZED_PHYSICAL_TAIL_MISMATCH')
    return p,initial,rows,files,r


def atomic_receipt(root,r):
    with tempfile.NamedTemporaryFile(dir=root,prefix='.materialized-',delete=False) as out:
        tmp=Path(out.name)
        try:
            out.write(json.dumps(r,sort_keys=True,separators=(',',':'),allow_nan=False).encode()+b'\n')
            out.flush();os.fsync(out.fileno());out.close()
            os.replace(tmp,root/RECEIPT)
        finally:tmp.unlink(missing_ok=True)


def cache_skip(reason, **metrics):
    print('V18_MATERIALIZED_SKIP '+json.dumps({'reason':reason,**metrics},sort_keys=True),flush=True)
    return False


def save(root,directory,prior,state,summary):
    root,directory=Path(root),Path(directory)
    if prior._sealed_prefix is None or list(root.glob('ledger-*.jsonl')):
        return cache_skip('UNSEALED_PREFIX')
    rows=archive.manifest(root)
    v18_replay.check_prefix(prior._sealed_prefix,root,rows,prior[-1],len(prior))
    directory.mkdir(parents=True,exist_ok=True)
    limit=raw_budget(directory)
    if limit<=0:return cache_skip('MEASURED_HEADROOM',raw_budget_bytes=limit)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(dir=directory,prefix='.state-',delete=False) as raw:
            temporary=Path(raw.name);n=0
            with gzip.GzipFile(fileobj=raw,mode='wb',mtime=0,filename='',compresslevel=3) as out:
                for piece in json.JSONEncoder(ensure_ascii=False,separators=(',',':'),allow_nan=False).iterencode(encode(prior,state,summary)):
                    chunk=piece.encode();n+=len(chunk)
                    if n>limit:return cache_skip('RAW_BUDGET',raw_bytes_at_least=n,raw_budget_bytes=limit)
                    out.write(chunk)
            raw.flush();os.fsync(raw.fileno())
        size=temporary.stat().st_size
        if not 0<size<=MAX_COMPRESSED:
            return cache_skip('COMPRESSED_BUDGET',compressed_bytes=size,compressed_budget_bytes=MAX_COMPRESSED,raw_bytes=n)
        r={'schema':SCHEMA,'version':fingerprint(),'shards':len(rows),'manifest_sha256':rr.digest(rows),
           'batches':len(prior),'tail_sha256':prior[-1]['sha256'],'tail_scan_ms':prior[-1]['scan_utc_ms'],
           'observed_ms':prior[-1]['observed_ms'],'sha256':archive.sha(temporary),'bytes':size,'raw_bytes':n}
        os.replace(temporary,directory/FILE)
        atomic_receipt(root,r)
        print('V18_MATERIALIZED_SNAPSHOT '+json.dumps({'batches':len(prior),'bytes':size,'raw_bytes':n},sort_keys=True),flush=True)
        return True
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)


def cache_key(root,directory=None):
    root=Path(root)
    r=receipt(root,archive.manifest(root))
    if r is None:return ''
    if directory is not None:
        p=Path(directory)/FILE
        if not p.is_file() or p.stat().st_size!=r['bytes'] or archive.sha(p)!=r['sha256']:return ''
    return 'ear-v18-materialized-v1-'+r['sha256']


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--ledger',type=Path,required=True)
    parser.add_argument('--cache',type=Path)
    args=parser.parse_args()
    print(cache_key(args.ledger,args.cache))
