import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from research_v4 import v18_adaptive as a, v18_archive as archive, v18_history
from research_v4 import v18_materialized as m
from test_v18_archive import Store


def batch(stamp,**extra):
    return {'schema':a.VERSION,'observed_ms':stamp,'cursor':stamp,'observations':[],
            'settlements':[],'attempts':[],'locks':[],'decisions':[],'shadows':[],**extra}


class MaterializedTests(unittest.TestCase):
    def test_ordered_stream_preserves_every_feature_and_unknown(self):
        import io,json
        features={'zz_long_feature':True,'aa_long_feature':False,'num':3.5,'unknown':None}
        obj={'state':[{'one':{'features':features,'other':1},
                       'two':{'other':2,'features':{'zz_long_feature':False}}},{},{},{},{},{},4],
             'summary':{'count':2},'history':{'count':2}}
        data=b''.join(m.line_bytes(x) for x in m.packed_records(obj))
        got=m.read_packed(io.BytesIO(data),len(data))
        self.assertEqual(json.dumps(got),json.dumps(obj))
        with self.assertRaises(ValueError):m.read_packed(io.BytesIO(data+b'x'),len(data))
        with self.assertRaises(ValueError):m.read_packed(io.BytesIO(data[:-1]),len(data))

    def test_bitpack_shared_catalogue_and_bounded_pattern_fallback(self):
        import io,json
        keys=[f'e_feature_{i:04d}' for i in range(2000)]
        rows={str(i):{'features':{k: (j%3==0) for j,k in enumerate(keys)},
                       'feature_catalog_keys':keys+[keys[0]],'kind':'FIRST_SEEN'} for i in range(30)}
        rows['0']['features'][keys[0]]=0
        rows['0']['features'][keys[1]]=None
        rows['0']['features'][keys[2]]=1.0
        obj={'state':[rows,{},{},{},{},{},4],'summary':{},'history':{}}
        data=b''.join(m.line_bytes(x) for x in m.packed_records(obj))
        self.assertEqual(json.dumps(m.read_packed(io.BytesIO(data),len(data))),json.dumps(obj))
        self.assertLess(len(data),len(m.line_bytes(obj))//10)
        with patch.object(m,'MAX_PATTERNS',0):
            data=b''.join(m.line_bytes(x) for x in m.packed_records(obj))
            self.assertEqual(json.dumps(m.read_packed(io.BytesIO(data),len(data))),json.dumps(obj))

    def test_cold_warm_exact_suffix_and_cache_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger';cache=Path(d)/'cache';store=Store(Path(d)/'release')
            snapshots=Path(d)/'state'
            with patch.dict(os.environ,{'V18_MATERIALIZED_CACHE':str(snapshots)}):
                a.append_batch(root,[],batch(1,catalog={'CRYPTO':{'e_x':{'generation':1}}},attempts=[{'rule_id':'x'}]))
                archive.prepare(root,cache,store,seal_all=True)
                with a.verified_projected_prior(root) as (p,materialized):
                    self.assertTrue((root/m.RECEIPT).is_file())
                    self.assertTrue(m.cache_key(root,snapshots))
                    state,summary=materialized.take(p)
                    self.assertEqual(state,a.restore(a.read_state(root)))
                    a.append_batch(root,p,batch(2,catalog={'CRYPTO':{'e_y':{'generation':2}}}))
                archive.prepare(root,cache,store,seal_all=True)
                rows=a.read_state(root);expected,expected_summary=a.materialize_research(rows)
                with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                    with a.verified_projected_prior(root) as (p,materialized):
                        state,summary=materialized.take(p)
                        self.assertEqual(decode.call_count,1)
                        self.assertEqual(state,expected)
                        self.assertEqual(summary.__dict__,expected_summary.__dict__)
                        self.assertEqual(a.retained_catalogues(p,{'e_x'}),a.retained_catalogues(rows,{'e_x'}))
                (snapshots/m.FILE).write_bytes(b'corrupt')
                with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                    with a.verified_projected_prior(root) as (p,materialized):
                        self.assertEqual(materialized.take(p)[0],expected)
                        self.assertEqual(decode.call_count,2)

    def test_version_change_and_archive_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger';cache=Path(d)/'cache';store=Store(Path(d)/'release')
            with patch.dict(os.environ,{'V18_MATERIALIZED_CACHE':str(Path(d)/'state')}):
                a.append_batch(root,[],batch(1))
                archive.prepare(root,cache,store,seal_all=True)
                with a.verified_projected_prior(root):pass
                self.assertIsNone(m.receipt(root,archive.manifest(root),version='different'))
                f=cache/'ledger-000000.jsonl'
                f.write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError,'SHARD_INTEGRITY'):
                    with a.verified_projected_prior(root):self.fail('damaged archive accepted')


    def test_refresh_suffix_preserves_exact_state_and_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger';cache=Path(d)/'cache';store=Store(Path(d)/'release')
            snapshots=Path(d)/'state'
            with patch.dict(os.environ,{'V18_MATERIALIZED_CACHE':str(snapshots)}), patch.object(m,'REFRESH_SUFFIX_SHARDS',1):
                a.append_batch(root,[],batch(1))
                archive.prepare(root,cache,store,seal_all=True)
                with a.verified_projected_prior(root) as (p,materialized):
                    old_key=m.cache_key(root,snapshots)
                    a.append_batch(root,p,batch(2))
                archive.prepare(root,cache,store,seal_all=True)
                expected=a.restore(a.read_state(root))
                with a.verified_projected_prior(root) as (p,materialized):
                    self.assertEqual(materialized.take(p)[0],expected)
                self.assertNotEqual(m.cache_key(root,snapshots),old_key)
                self.assertEqual(m.receipt(root,archive.manifest(root))['batches'],2)
                with patch.object(v18_history,'decode',wraps=v18_history.decode) as decode:
                    with a.verified_projected_prior(root) as (p,materialized):
                        self.assertEqual(materialized.take(p)[0],expected)
                        self.assertEqual(decode.call_count,0)

    def test_sparse_materialization_reads_tail_and_suffix_without_full_hydration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"ledger";cache=Path(d)/"cache";store=Store(Path(d)/"release");store.repo="owner/repo"
            snapshots=Path(d)/"state"
            with patch.dict(os.environ,{"V18_MATERIALIZED_CACHE":str(snapshots)}):
                a.append_batch(root,[],batch(1))
                archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
                with a.verified_projected_prior(root) as (p,materialized):
                    a.append_batch(root,p,batch(2))
                archive.prepare(root,cache,store,seal_all=True,reuse_verified=True)
                expected=a.restore(a.read_state(root));rows=archive.manifest(root);fresh=Path(d)/"fresh"
                with patch.dict(os.environ,{"V18_SPARSE_ARCHIVE":"1","V18_ARCHIVE_CACHE":str(fresh),"GITHUB_REPOSITORY":"owner/repo"}),patch.object(
                        archive,"ReleaseStore",return_value=store),patch(
                        "research_v4.v18_archive_cache.remote_receipts",return_value={r["name"] for r in rows}):
                    with patch.object(v18_history,"decode",wraps=v18_history.decode) as decode:
                        with a.verified_projected_prior(root) as (p,materialized):
                            self.assertEqual(materialized.take(p)[0],expected)
                        self.assertEqual(decode.call_count,1)
                    self.assertFalse(list(fresh.glob("ledger-*.jsonl")))

    def test_durable_projection_exact_readback_and_corruption(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);payload=b'projection';sha=hashlib.sha256(payload).hexdigest()
            r={'bytes':len(payload),'sha256':sha}
            def remote(*args):
                target=Path(args[args.index('--dir')+1])/args[args.index('--pattern')+1]
                target.write_bytes(payload)
                return ''
            with patch.object(m,'durable_command',side_effect=remote):
                self.assertTrue(m.durable_readback('owner/repo',r,root))
            self.assertEqual((root/m.FILE).read_bytes(),payload)
            with patch.object(m,'durable_command',side_effect=remote):
                self.assertFalse(m.durable_readback('owner/repo',{**r,'sha256':'a'*64},root))
            self.assertEqual((root/m.FILE).read_bytes(),payload)

    def test_durable_publish_preserves_all_remote_projections(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);name='projection-'+'a'*64+'.json.gz'
            r={'bytes':10,'sha256':'a'*64}
            items=[{'name':name,'id':1,'state':'uploaded','size':10}]+[
                {'name':'projection-'+str(i)*64+'.json.gz','id':i,'state':'uploaded','created_at':str(i)} for i in range(2,6)]
            with patch.object(m,'receipt',return_value=r),patch.object(m,'cache_key',return_value='key'),patch.object(m.archive,'manifest',return_value=[]),patch.object(m,'durable_inventory',return_value=items),patch.object(m,'durable_readback',return_value=False),patch.object(m,'durable_command') as command:
                self.assertFalse(m.durable_publish(root,root,'owner/repo'))
                command.assert_not_called()
            with patch.object(m,'receipt',return_value=r),patch.object(m,'cache_key',return_value='key'),patch.object(m.archive,'manifest',return_value=[]),patch.object(m,'durable_inventory',return_value=items),patch.object(m,'durable_readback',return_value=True),patch.object(m,'durable_command') as command:
                self.assertTrue(m.durable_publish(root,root,'owner/repo'))
                command.assert_not_called()

    def test_durable_inventory_cap_preserves_remote_assets(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);r={'bytes':10,'sha256':'a'*64}
            items=[{'name':'projection-'+str(i)*64+'.json.gz','id':i,'state':'uploaded'} for i in range(8)]
            with patch.object(m,'receipt',return_value=r),patch.object(m,'cache_key',return_value='key'),patch.object(m.archive,'manifest',return_value=[]),patch.object(m,'durable_inventory',return_value=items),patch.object(m,'durable_command') as command:
                self.assertFalse(m.durable_publish(root,root,'owner/repo'))
                command.assert_not_called()

    def test_measured_budget_rejects_without_losing_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger';cache=Path(d)/'cache';store=Store(Path(d)/'release')
            snapshots=Path(d)/'state'
            a.append_batch(root,[],batch(1))
            archive.prepare(root,cache,store,seal_all=True)
            with patch.dict(os.environ,{'V18_MATERIALIZED_CACHE':str(snapshots)}), patch.object(m,'raw_budget',return_value=1):
                with a.verified_projected_prior(root) as (p,materialized):
                    self.assertEqual(materialized.take(p)[0],a.restore(a.read_state(root)))
                self.assertFalse((root/m.RECEIPT).exists())
                self.assertFalse((snapshots/m.FILE).exists())
                self.assertEqual(len(a.read_state(root)),1)

if __name__=='__main__':unittest.main()
