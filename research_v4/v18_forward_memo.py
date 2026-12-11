"""Bounded reusable statistics for exact, still-immature forward windows.

Cache bytes are accepted only from a prior trusted evidence report, with an
exact evaluator commit and full input identity. No decision or ledger is cached.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import zlib

SCHEMA='EAR.v18.forward-calculation-cache.v1'
MAX_PACKED=512*1024
MAX_RAW=8*1024*1024
MAX_ENTRIES=4096
SHA=re.compile(r'[0-9a-f]{64}')
PIN=re.compile(r'[0-9a-f]{40}')


def encoded(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def meta(report, version):
    try:
        m=json.loads(Path(report).read_bytes())['forward_calculation_cache']['receipt']
        if set(m)!={'schema','version','sha256','bytes','entries'} or m['schema']!=SCHEMA or m['version']!=version or not PIN.fullmatch(version):return None
        if not SHA.fullmatch(m['sha256']) or type(m['bytes']) is not int or not 0<m['bytes']<=MAX_PACKED or type(m['entries']) is not int or not 0<m['entries']<=MAX_ENTRIES:return None
        return m
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None


def key(m):
    return 'ear-v18-forward-memo-v1-'+m['sha256']


def read_verified(path,m):
    with Path(path).open('rb') as f:raw=f.read(MAX_PACKED+1)
    if len(raw)!=m['bytes'] or hashlib.sha256(raw).hexdigest()!=m['sha256']:raise ValueError('forward memo integrity')
    d=zlib.decompressobj();plain=d.decompress(raw,MAX_RAW+1)
    if len(plain)>MAX_RAW or not d.eof or d.unused_data or d.unconsumed_tail:raise ValueError('forward memo capacity')
    payload=json.loads(plain)
    if set(payload)!={'schema','version','entries'} or payload['schema']!=SCHEMA or payload['version']!=m['version'] or not isinstance(payload['entries'],dict) or len(payload['entries'])!=m['entries']:raise ValueError('forward memo schema')
    if any(not SHA.fullmatch(k) or not valid_stats(v) for k,v in payload['entries'].items()):raise ValueError('forward memo stats')
    return payload['entries']


def valid_stats(v):
    return isinstance(v,dict) and type(v.get('valid')) is int and v['valid']>=0 and isinstance(v.get('reason'),str) and isinstance(v.get('transfer'),dict)


class ForwardMemo:
    def __init__(self,version,entries=None):
        if not PIN.fullmatch(version):raise ValueError('forward memo evaluator pin')
        self.version=version;self.previous=entries or {};self.current={};self.raw=256
        self.hits=self.misses=self.skipped=0

    @classmethod
    def load(cls,version,report,cache):
        m=meta(report,version)
        try:entries=read_verified(cache,m) if m else {}
        except (OSError,ValueError,TypeError,KeyError,AttributeError,zlib.error):entries={}
        return cls(version,entries)

    def window_digest(self,rows,row_hashes):
        keys=[]
        for row in rows:
            i=row['id']
            if i not in row_hashes:row_hashes[i]=digest(row)
            keys.append(row_hashes[i])
        return digest(keys)

    def evaluate(self,rows,rule,window,evaluate):
        k=digest([self.version,rule,window])
        stats=self.current.get(k,self.previous.get(k))
        if stats is not None:self.hits+=1
        else:stats=evaluate(rows,rule);self.misses+=1
        if k not in self.current and valid_stats(stats):
            try:n=len(encoded(stats))+len(k)+8
            except (TypeError,ValueError):n=MAX_RAW+1
            if len(self.current)<MAX_ENTRIES and self.raw+n<=MAX_RAW:
                self.current[k]=stats;self.raw+=n
            else:self.skipped+=1
        return stats

    def write(self,path):
        result={'hits':self.hits,'fresh_evaluations':self.misses,'not_cached_budget':self.skipped,'receipt':None}
        items=list(self.current.items())
        while items:
            raw=encoded({'schema':SCHEMA,'version':self.version,'entries':dict(items)})
            packed=zlib.compress(raw,3)
            if len(raw)<=MAX_RAW and len(packed)<=MAX_PACKED:
                path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as f:f.write(packed)
                result['receipt']={'schema':SCHEMA,'version':self.version,'sha256':hashlib.sha256(packed).hexdigest(),'bytes':len(packed),'entries':len(items)}
                break
            items=items[:len(items)//2]
        return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--report',required=True);p.add_argument('--version',required=True);p.add_argument('--cache')
    a=p.parse_args();m=meta(a.report,a.version)
    if m and a.cache:read_verified(a.cache,m)
    if m:
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:f.write('key='+key(m)+'\n')

if __name__=='__main__':main()
