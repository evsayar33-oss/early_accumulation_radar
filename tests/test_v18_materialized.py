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
