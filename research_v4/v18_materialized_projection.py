"""Bounded disposable checkpoint of exact research state; read-only migration pilot.

A caller must supply a trusted receipt tied to an independently verified sealed
manifest prefix. Never use a receipt obtained solely from an Actions cache.
Original ledger and independent genesis replay remain authoritative.
"""
from collections import Counter
import gzip
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import shutil
import re
from research_v4.v18_replay_summary import ReplaySummary

SCHEMA='EAR.v18.materialized-projection.v2'
LIMIT=512*1024**2
LINE_LIMIT=32*1024**2
GIB=1024**3
FIELDS=('observations','settlements','attempts','locks','decisions','shadows')
MAX_FEATURE_PATTERNS=2048


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()+b'\n'


def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def manifest_hash(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def verifier():
    root=Path(__file__).parent
    modules=('v18_adaptive.py','v18_replay_summary.py','v18_strategy_coverage.py',
             'v18_strategy_forward.py','v18_history.py','v18_replay.py','v18_archive.py',
             'v18_materialized_projection.py')
    return hashlib.sha256(encode([[(name,sha(root/name)) for name in modules],
              os.environ.get('V18_EAVERSE_PIN','LOCAL_TEST'),os.environ.get('V18_SUPERLAB_PIN','LOCAL_TEST')])).hexdigest()


def pack_features(features):
    packed=bytearray((len(features)+3)//4)
    for i,value in enumerate(features.values()):
        code=0 if value is None else 1 if value is False else 2 if value is True else 3
        if code==3:return None
        packed[i//4]|=code<<((i%4)*2)
    return base64.b64encode(packed).decode('ascii')


def unpack_features(keys,encoded):
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)!=(len(keys)+3)//4 or (len(keys)%4 and raw[-1]>>(2*(len(keys)%4))):
        raise ValueError('projection feature length or padding')
    values={}
    for i,key in enumerate(keys):
        code=(raw[i//4]>>((i%4)*2))&3
        if code==3:raise ValueError('projection feature code')
        values[key]=(None,False,True)[code]
    return values


class Projection:
    def __init__(self,cohort):
        self.summary=ReplaySummary(cohort)
        self.state=({}, {}, {}, {}, {}, {}, 0)
        self.catalogs=[]
        self.tail=None

    def advance(self,batches):
        from research_v4.v18_adaptive import restore
        def observed():
            for batch in batches:
                self.summary.observe(batch)
                self.catalogs.append(batch.get('catalog',{}))
                self.tail={k:batch[k] for k in ('observed_ms','scan_utc_ms','sha256')}
                yield batch
        self.state=restore(observed(),state=self.state)
        return self

    def prefix(self,rows):
        if not rows or not self.tail or self.summary.batches<1:
            raise ValueError('empty materialized prefix')
        return dict(manifest_sha256=manifest_hash(rows),shards=len(rows),
                    batches=self.summary.batches,tail=self.tail,verifier=verifier())

    def records(self):
        s=self.summary
        yield ['meta',None,dict(cursor=self.state[-1],cohort=s.cohort,
            cohort_seen=s.cohort_seen,attempts=s.attempts,asset_scans=s.asset_scans,
            asset_registrations=s.asset_registrations,batches=s.batches,tail=self.tail)]
        patterns={}
        for name,table in zip(FIELDS,self.state):
            for key,row in table.items():
                features=row.get('features') if name=='observations' and isinstance(row,dict) else None
                if isinstance(features,dict):
                    keys=tuple(features)
                    if keys in patterns or len(patterns)<MAX_FEATURE_PATTERNS:
                        packed=pack_features(features)
                        if packed is not None:
                            if keys not in patterns:
                                patterns[keys]=len(patterns)
                                yield ['feature_keys',patterns[keys],list(keys)]
                            yield ['observations_packed',key,[patterns[keys],packed,{**row,'features':None}]]
                            continue
                yield [name,key,row]
        for market,value in s.coverage.items():
            yield ['coverage',market,{k:v for k,v in value.items() if k!='debt'}]
            for (size,rank),v in value['debt'].items():
                yield ['debt',[market,size,rank],list(v)]
        for section,table in zip(('registered','forward_decisions'),s.forward):
            for key,row in table.items():yield [section,key,row]
        for key,row in s.v8_counts.items():yield ['v8_counts',key,row]
        for key in sorted(s.v8_complete):yield ['v8_complete',key,True]
        for key,row in s.v8_latest.items():yield ['v8_latest',key,row]
        for i,row in enumerate(self.catalogs):yield ['catalog',i,row]

    def fingerprint(self):
        h=hashlib.sha256()
        for row in self.records():h.update(encode(row))
        return h.hexdigest()


def save(projection,path,rows,*,max_bytes=LIMIT):
    path=Path(path)
    if path.exists() or path.is_symlink():raise FileExistsError(path)
    if type(max_bytes) is not int or not 0<max_bytes<=LIMIT:raise ValueError('projection budget')
    prefix=projection.prefix(rows)
    disk=shutil.disk_usage(path.parent)
    if max_bytes>max(0,disk.free-max(GIB,disk.total//10)):
        raise ValueError('projection disk capacity')
    h=hashlib.sha256();count=0
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.projection-',delete=False) as raw:
        temp=Path(raw.name)
        try:
            with gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0,compresslevel=3) as out:
                out.write(encode([SCHEMA,prefix]))
                for row in projection.records():
                    line=encode(row)
                    if len(line)>LINE_LIMIT:raise ValueError('projection row capacity')
                    h.update(line);out.write(line);count+=1
                    if raw.tell()>max_bytes:raise ValueError('projection compressed capacity')
            raw.flush();os.fsync(raw.fileno())
            if not 0<temp.stat().st_size<=max_bytes:raise ValueError('projection compressed capacity')
            raw.close()
            receipt=dict(schema=SCHEMA,prefix=prefix,bytes=temp.stat().st_size,
                         sha256=sha(temp),projection_sha256=h.hexdigest(),records=count)
            os.link(temp,path)
            return receipt
        finally:temp.unlink(missing_ok=True)


def line_from(stream):
    line=stream.readline(LINE_LIMIT+1)
    if line and (len(line)>LINE_LIMIT or not line.endswith(b'\n')):raise ValueError('projection row capacity or truncation')
    return line


def load(path,receipt,expected_prefix,*,cohort,max_bytes=LIMIT):
    from research_v4.v18_history import available_memory
    path=Path(path)
    if (set(receipt)!={'schema','prefix','bytes','sha256','projection_sha256','records'}
        or receipt['schema']!=SCHEMA or receipt['prefix']!=expected_prefix
        or expected_prefix['verifier']!=verifier()
        or type(receipt['bytes']) is not int or not 0<receipt['bytes']<=min(max_bytes,LIMIT)
        or type(receipt['records']) is not int or receipt['records']<1
        or not all(isinstance(receipt[k],str) and re.fullmatch('[a-f0-9]{64}',receipt[k]) for k in ('sha256','projection_sha256'))
        or path.is_symlink() or path.stat().st_size!=receipt['bytes'] or sha(path)!=receipt['sha256']):
        raise ValueError('projection receipt mismatch')
    p=Projection(cohort);s=p.summary;meta=None;h=hashlib.sha256();count=0;patterns=[]
    tables={**dict(zip(FIELDS,p.state)), 'registered':s.forward[0],
            'forward_decisions':s.forward[1],'v8_counts':s.v8_counts,'v8_latest':s.v8_latest}
    with gzip.open(path,'rb') as stream:
        if json.loads(line_from(stream))!=[SCHEMA,expected_prefix]:raise ValueError('projection header')
        while line:=line_from(stream):
            if len(line)>available_memory()//5:raise ValueError('projection measured memory')
            h.update(line);count+=1
            if count>receipt['records']:raise ValueError('projection extra records')
            section,key,value=json.loads(line)
            if section=='meta':
                if count!=1 or meta is not None or key is not None:raise ValueError('projection metadata')
                meta=value
            elif section=='feature_keys':
                if (type(key) is not int or key!=len(patterns) or len(patterns)>=MAX_FEATURE_PATTERNS
                    or not isinstance(value,list) or not all(isinstance(k,str) for k in value)
                    or len(value)!=len(set(value))):raise ValueError('projection feature keys')
                patterns.append(value)
            elif section=='observations_packed':
                idx,encoded,row=value
                if (type(idx) is not int or not 0<=idx<len(patterns) or key in p.state[0]
                    or 'features' not in row or row['features'] is not None):
                    raise ValueError('projection packed observation')
                p.state[0][key]={**row,'features':unpack_features(patterns[idx],encoded)}
            elif section in tables:
                if key in tables[section]:raise ValueError('projection duplicate key')
                tables[section][key]=value
            elif section=='coverage':
                if key in s.coverage or set(value)!={'features','frontier','visits'}:raise ValueError('projection coverage')
                s.coverage[key]={**value,'debt':{}}
            elif section=='debt':
                market,size,rank=key;debt=s.coverage[market]['debt']
                if (size,rank) in debt or len(value)!=3:raise ValueError('projection debt')
                debt[size,rank]=tuple(value)
            elif section=='v8_complete':
                if key in s.v8_complete or value is not True:raise ValueError('projection complete')
                s.v8_complete.add(key)
            elif section=='catalog':
                if type(key) is not int or key!=len(p.catalogs):raise ValueError('projection catalog order')
                p.catalogs.append(value)
            else:raise ValueError('projection unknown section')
    if (meta is None or set(meta)!={'cursor','cohort','cohort_seen','attempts','asset_scans','asset_registrations','batches','tail'}
        or meta['cohort']!=cohort or meta['tail']!=expected_prefix['tail']
        or meta['batches']!=expected_prefix['batches'] or len(p.catalogs)!=meta['batches']
        or count!=receipt['records'] or h.hexdigest()!=receipt['projection_sha256']):
        raise ValueError('projection payload mismatch')
    for key in ('cohort_seen','attempts','asset_scans','asset_registrations','batches'):
        setattr(s,key,meta[key])
    p.tail=meta['tail'];p.state=(*p.state[:-1],meta['cursor'])
    if p.fingerprint()!=receipt['projection_sha256']:raise ValueError('projection typed roundtrip')
    return p
