import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zlib
from research_v4 import v18_replay as replay


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(x):
    return hashlib.sha256(canonical(x).encode()).hexdigest()


def write(path, index, observed, prev, payload=None):
    body={'observed_ms':observed,'payload':payload or 'value'}
    r={'observed_ms':observed,'scan_utc_ms':observed,'prev_sha256':prev,
       'compressed':base64.b64encode(zlib.compress(canonical(body).encode())).decode()}
    r['sha256']=digest(r)
    f=path/f'ledger-{index:06d}.jsonl';f.write_text(canonical(r)+'\n')
    return f,r


class PrefixTests(unittest.TestCase):
    def test_exact_suffix_matches_full_and_decodes_only_new_batch(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d); a,r=write(path,0,10,'GENESIS');b,s=write(path,1,20,r['sha256'])
            args={'digest':digest,'decode':zlib.decompress}
            old=list(replay.iter_verified_files([a],**args))
            rows=[{'name':a.name,'sha256':hashlib.sha256(a.read_bytes()).hexdigest(),'bytes':a.stat().st_size}]
            proof=replay.capture(path,rows,old[-1],len(old))
            replay.check_prefix(proof,path,rows,old[-1],len(old))
            calls=[]
            def decode(p):
                calls.append(len(p));return zlib.decompress(p)
            suffix=list(replay.iter_verified_files([b],digest=digest,decode=decode,start=1,prev=proof.tail_sha256,last=proof.tail_scan_ms))
            self.assertEqual(len(calls),1)
            self.assertEqual(old+suffix,list(replay.iter_verified_files([a,b],**args)))
            with self.assertRaisesRegex(ValueError,'HASH_CHAIN'):
                list(replay.iter_verified_files([b],start=1,prev='bad',last=10,**args))
            with self.assertRaisesRegex(ValueError,'HASH_CHAIN'):
                list(replay.iter_verified_files([b],start=1,prev=r['sha256'],last=20,**args))
            with self.assertRaisesRegex(ValueError,'MISSING_SHARD'):
                list(replay.iter_verified_files([b],start=2,prev=r['sha256'],last=10,**args))

    def test_prefix_rejects_all_identity_and_tail_changes(self):
        with tempfile.TemporaryDirectory() as d:
            rows=[{'name':'ledger-000000.jsonl','sha256':'a','bytes':100}]
            tail={'sha256':'tail','scan_utc_ms':2}
            p=replay.capture(d,rows,tail,1)
            for root,rs,t,n in [(d,[],tail,1),(d,[{**rows[0],'bytes':101}],tail,1),
                                (d,rows,{**tail,'sha256':'other'},1),(d,rows,{**tail,'scan_utc_ms':3},1),
                                (d,rows,tail,2),(d+'/other',rows,tail,1)]:
                with self.assertRaisesRegex(ValueError,'PREFIX_CHANGED'):
                    replay.check_prefix(p,root,rs,t,n)

    def test_fragment_across_suffix_shards(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d); a,r=write(path,0,10,'GENESIS')
            raw=canonical({'observed_ms':20,'payload':'next'}).encode()
            payload=base64.b64encode(zlib.compress(raw)).decode()
            mid=len(payload)//2; prev=r['sha256']; files=[]
            for i,chunk in enumerate([payload[:mid],payload[mid:]]):
                x={'observed_ms':20,'scan_utc_ms':20+i,'prev_sha256':prev,'compressed':chunk,
                   'fragment':{'id':digest(payload),'index':i,'total':2}}
                x['sha256']=digest(x);prev=x['sha256'];f=path/f'ledger-{i+1:06d}.jsonl';f.write_text(canonical(x)+'\n');files.append(f)
            args={'digest':digest,'decode':zlib.decompress}
            full=list(replay.iter_verified_files([a,*files],**args))
            self.assertEqual(full[1:],list(replay.iter_verified_files(files,start=1,prev=r['sha256'],last=10,**args)))
            with self.assertRaisesRegex(ValueError,'INCOMPLETE_FRAGMENT'):
                list(replay.iter_verified_files(files[:1],start=1,prev=r['sha256'],last=10,**args))


if __name__=='__main__':unittest.main()
