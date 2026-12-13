"""Optional cross-run materialization, pinned by the authoritative evidence branch.

The full archive is always retained. A sealed prefix may use exact remote transport digests with raw readback fallback; suffix and tail bytes are verified. The cache is never
an evidence source: a missing, invalid, old-code or over-budget snapshot causes
a full replay. Only a fully replayed sealed prefix may publish a cache receipt.
"""
from collections import Counter
import base64
import struct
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

SCHEMA='EAR.v18.materialized.v3'
MAX_LINE_BYTES=64*MIB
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



def line_bytes(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()+b'\n'

# Bound reusable key layouts, not the number of observations or features.
MAX_PATTERNS=4096
MAX_PATTERN_IDS=2_000_000

def pack_ids(ids):
    return base64.b64encode(struct.pack('<'+'I'*len(ids),*ids)).decode('ascii')

def unpack_ids(value,limit):
    if not isinstance(value,str):raise ValueError('materialized ID vector')
    raw=base64.b64decode(value,validate=True)
    if len(raw)%4:raise ValueError('materialized ID vector length')
    ids=tuple(x[0] for x in struct.iter_unpack('<I',raw))
    if any(i>=limit for i in ids):raise ValueError('materialized ID range')
    return ids

def packed_records(obj):
    """Exact ordered feature layouts and boolean bits; absent keys stay absent.

    Repeated catalogue vectors use the same bounded dictionary. Other values
    remain JSON, including null and numeric 0/1. This is only a derived cache.
    """
    state=obj['state']
    names=set()
    for row in state[0].values():
        if isinstance(row,dict):
            if isinstance(row.get('features'),dict):names.update(row['features'])
            cat=row.get('feature_catalog_keys')
            if isinstance(cat,list) and all(isinstance(k,str) for k in cat):names.update(cat)
    keys=sorted(names);ranks={k:i for i,k in enumerate(keys)}
    patterns={};pattern_ids=0
    def layout(names):
        nonlocal pattern_ids
        ids=tuple(ranks[k] for k in names)
        if ids in patterns:return patterns[ids],None
        encoded=pack_ids(ids)
        if len(patterns)<MAX_PATTERNS and pattern_ids+len(ids)<=MAX_PATTERN_IDS:
            i=len(patterns);patterns[ids]=i;pattern_ids+=len(ids)
            return i,['pattern',i,encoded]
        return encoded,None
    yield ['header',keys,state[6]]
    counts=[]
    for i,mapping in enumerate(state[:6]):
        counts.append(len(mapping))
        for key,row in mapping.items():
            flags=0
            if i==0 and isinstance(row,dict):
                row=dict(row)
                features=row.get('features')
                if isinstance(features,dict):
                    layout_id,definition=layout(features)
                    if definition is not None:yield definition
                    bits=bytearray((len(features)+7)//8);extra=[]
                    for j,value in enumerate(features.values()):
                        if type(value) is bool:
                            if value:bits[j//8]|=1<<(j%8)
                        else:extra.append([j,value])
                    row['features']=[layout_id,base64.b64encode(bits).decode('ascii'),extra]
                    flags|=1
                cat=row.get('feature_catalog_keys')
                if isinstance(cat,list) and all(isinstance(k,str) for k in cat):
                    layout_id,definition=layout(cat)
                    if definition is not None:yield definition
                    row['feature_catalog_keys']=layout_id;flags|=2
            yield ['row',i,key,row,flags]
    yield ['summary',obj['summary']]
    yield ['history',obj['history']]
    yield ['end',counts]

def read_packed(src,total):
    remaining=total
    def read():
        nonlocal remaining
        if remaining<=0:raise ValueError('materialized truncated')
        raw=src.readline(min(remaining,MAX_LINE_BYTES)+1)
        if not raw or len(raw)>remaining or len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'):
            raise ValueError('materialized line bound')
        remaining-=len(raw)
        return json.loads(raw)
    header=read()
    if not isinstance(header,list) or len(header)!=3 or header[0]!='header':
        raise ValueError('materialized header')
    keys,cursor=header[1:]
    if (not isinstance(keys,list) or not all(isinstance(k,str) for k in keys)
        or keys!=sorted(set(keys)) or type(cursor) is not int):
        raise ValueError('materialized feature dictionary')
    patterns=[];pattern_ids=0
    def resolve(value):
        if type(value) is int:
            if not 0<=value<len(patterns):raise ValueError('materialized pattern reference')
            return patterns[value]
        return unpack_ids(value,len(keys))
    state=[{} for _ in range(6)];last=-1;count=0
    while True:
        record=read()
        if not isinstance(record,list) or not record:raise ValueError('materialized record')
        if record[0]=='pattern':
            if len(record)!=3 or type(record[1]) is not int or record[1]!=len(patterns) or len(patterns)>=MAX_PATTERNS:
                raise ValueError('materialized pattern identity')
            ids=unpack_ids(record[2],len(keys));pattern_ids+=len(ids)
            if pattern_ids>MAX_PATTERN_IDS:raise ValueError('materialized pattern budget')
            patterns.append(ids);continue
        if record[0]=='summary':
            if len(record)!=2:raise ValueError('materialized summary')
            summary=record[1];break
        if len(record)!=5 or record[0]!='row':
            raise ValueError('materialized row')
        _,i,key,row,flags=record
        if (type(i) is not int or not last<=i<6 or not isinstance(key,str) or key in state[i]
            or type(flags) is not int or not 0<=flags<=3 or (flags and (i!=0 or not isinstance(row,dict)))):
            raise ValueError('materialized row identity')
        last=i
        if flags&1:
            vals=row.get('features')
            if not isinstance(vals,list) or len(vals)!=3:raise ValueError('materialized feature row')
            ids=resolve(vals[0]);bits=base64.b64decode(vals[1],validate=True)
            if len(set(ids))!=len(ids) or len(bits)!=(len(ids)+7)//8 or (len(ids)%8 and bits[-1]>>(len(ids)%8)):
                raise ValueError('materialized feature bits')
            extras={}
            for pos,value in vals[2]:
                if type(pos) is not int or not 0<=pos<len(ids) or pos in extras or type(value) is bool or bits[pos//8]&(1<<(pos%8)):
                    raise ValueError('materialized extra value')
                extras[pos]=value
            row['features']={keys[k]:extras[j] if j in extras else bool(bits[j//8]&(1<<(j%8))) for j,k in enumerate(ids)}
        if flags&2:row['feature_catalog_keys']=[keys[k] for k in resolve(row['feature_catalog_keys'])]
        state[i][key]=row;count+=1
        if count%256==0 and available_memory()<512*MIB:
            raise ValueError('materialized decode headroom')
    history=read();end=read()
    if (not isinstance(history,list) or len(history)!=2 or history[0]!='history'
        or end!=['end',[len(x) for x in state]] or remaining!=0 or src.read(1)):
        raise ValueError('materialized footer')
    return {'state':state+[cursor],'summary':summary,'history':history[1]}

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
            obj=read_packed(src,r['raw_bytes'])
        p,initial=decode(obj,r,cohort)
    except (OSError,EOFError,ValueError,TypeError,KeyError,AttributeError):return None
    # Do NOT catch archive errors: a cached projection cannot mask damage.
    if archive.sparse_enabled():
        tail=archive.sparse_tail(root,r["shards"])
        actual=(tail["sha256"],tail["scan_utc_ms"],tail["observed_ms"])
        files=archive.verified_suffix(root,rows,r["shards"])
    else:
        all_files=archive.combined_files(root,streaming=True)
        actual=physical_tail(all_files[r["shards"]-1])
        files=all_files[r["shards"]:]
    if actual!=(r["tail_sha256"],r["tail_scan_ms"],r["observed_ms"]):
        raise ValueError("V18_MATERIALIZED_PHYSICAL_TAIL_MISMATCH")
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
                for record in packed_records(encode(prior,state,summary)):
                    chunk=line_bytes(record);n+=len(chunk)
                    if len(chunk)>MAX_LINE_BYTES:return cache_skip('RECORD_BUDGET',record_bytes=len(chunk))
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
    return 'ear-v18-materialized-v3-'+r['sha256']



# Derived, disposable projections only. The sealed evidence remains authoritative.
DURABLE_TAG='v18-derived-materialization-v1'
DURABLE_NAME=re.compile(r'projection-([a-f0-9]{64})\.json\.gz')

def durable_command(*args):
    import subprocess
    return subprocess.check_output(['gh',*args],stderr=subprocess.PIPE,timeout=120,text=True)

def durable_inventory(repo):
    release=json.loads(durable_command('api',f'repos/{repo}/releases/tags/{DURABLE_TAG}'))
    pages=json.loads(durable_command('api','--paginate','--slurp',f'repos/{repo}/releases/{release["id"]}/assets?per_page=100'))
    items=[x for page in pages for x in page]
    if len({x['name'] for x in items})!=len(items):raise ValueError('duplicate projection assets')
    return items

def durable_readback(repo,r,directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    name='projection-'+r['sha256']+'.json.gz'
    if r['bytes']>max(0,shutil.disk_usage(directory).free-max(GIB,shutil.disk_usage(directory).total//10)):
        return False
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        durable_command('release','download',DURABLE_TAG,'-R',repo,'--pattern',name,'--dir',tmp)
        p=Path(tmp)/name
        if p.stat().st_size!=r['bytes'] or archive.sha(p)!=r['sha256']:return False
        os.replace(p,directory/FILE)
    return True

def durable_restore(root,directory,repo):
    import subprocess
    r=receipt(Path(root),archive.manifest(Path(root)))
    if r is None:return False
    if cache_key(root,directory):return True
    try:
        return durable_readback(repo,r,directory)
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return cache_skip('DURABLE_RESTORE_UNAVAILABLE')

def durable_publish(root,directory,repo):
    import subprocess
    root,directory=Path(root),Path(directory)
    r=receipt(root,archive.manifest(root))
    if r is None or not cache_key(root,directory):return False
    name='projection-'+r['sha256']+'.json.gz'
    try:
        try:items=durable_inventory(repo)
        except subprocess.CalledProcessError as exc:
            if 'HTTP 404' not in str(exc.stderr):raise
            durable_command('release','create',DURABLE_TAG,'-R',repo,'--target',os.environ['GITHUB_SHA'],
                            '--title','Derived V18 projections (disposable)','--notes','Non-authoritative cache only. Original evidence retained separately.','--latest=false')
            items=durable_inventory(repo)
        existing=[x for x in items if x['name']==name]
        if not existing:
            # Never overwrite an immutable projection or exceed a bounded cache inventory.
            if len(items)>=8:return cache_skip('DURABLE_INVENTORY_BUDGET')
            with tempfile.TemporaryDirectory(dir=directory) as tmp:
                p=Path(tmp)/name
                os.link(directory/FILE,p)
                durable_command('release','upload',DURABLE_TAG,str(p),'-R',repo)
        items=durable_inventory(repo)
        match=[x for x in items if x['name']==name and x.get('state')=='uploaded' and x.get('size')==r['bytes']]
        if len(match)!=1:return cache_skip('DURABLE_REMOTE_IDENTITY')
        digest_value=match[0].get('digest')
        if digest_value and digest_value!='sha256:'+r['sha256']:return cache_skip('DURABLE_REMOTE_DIGEST')
        # A fresh upload must be read back. An already published exact asset
        # with matching server digest needs no repeated network transfer.
        if not existing or not digest_value:
            with tempfile.TemporaryDirectory(dir=directory) as tmp:
                if not durable_readback(repo,r,Path(tmp)):return cache_skip('DURABLE_REMOTE_READBACK')
        # Retain this exact projection and the two newest other derived copies.
        # The authoritative ledger is not in this dedicated release.
        others=sorted((x for x in items if x['name']!=name and DURABLE_NAME.fullmatch(x['name'])
                       and x.get('state')=='uploaded' and type(x.get('id')) is int
                       and isinstance(x.get('created_at'),str)),
                      key=lambda x:(x['created_at'],x['id']),reverse=True)
        for old in others[2:]:
            durable_command('api','--method','DELETE',f'repos/{repo}/releases/assets/{old["id"]}')
        print('V18_DURABLE_MATERIALIZED '+json.dumps({'bytes':r['bytes'],'sha256':r['sha256']}),flush=True)
        return True
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return cache_skip('DURABLE_PUBLISH_UNAVAILABLE')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--ledger',type=Path,required=True)
    parser.add_argument('--cache',type=Path)
    parser.add_argument('--durable',choices=['restore','publish'])
    args=parser.parse_args()
    if args.durable:
        if args.cache is None:parser.error('--cache required')
        action=durable_restore if args.durable=='restore' else durable_publish
        action(args.ledger,args.cache,os.environ['GITHUB_REPOSITORY'])
    else:print(cache_key(args.ledger,args.cache))
