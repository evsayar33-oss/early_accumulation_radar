from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from research_v4 import v18_adaptive as a, v18_history
from research_v4.v18_projected_history import ProjectedHistory, ProjectionBudgetExceeded


def batch(stamp, catalog, **extra):
    return {'schema':a.VERSION,'observed_ms':stamp,'cursor':stamp,
            'observations':[],'settlements':[],'attempts':[],'locks':[],
            'decisions':[],'shadows':[],'catalog':catalog,**extra}


class ProjectedHistoryTests(unittest.TestCase):
    def test_exact_restore_catalogue_and_append(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger'
            first={'CRYPTO':{'e_old':{'generation':1},'e_changed':{'generation':1}}}
            second={'CRYPTO':{'e_changed':{'generation':2},'n_new':{'generation':2}}}
            third={'BIST':{'e_bist':{'generation':3}}}
            rows=[]
            for stamp,cat in enumerate((first,second,second,third),1):
                a.append_batch(root,rows,batch(stamp,cat))
                rows=a.read_state(root)
            keep={'e_old','e_changed','n_new','e_bist','e_missing'}
            expected=a.retained_catalogues(rows,keep)
            state,summary=a.materialize_research(rows)
            with patch.object(v18_history,'verified_history',side_effect=AssertionError('unexpected spool')):
                with a.verified_projected_prior(root) as (p,materialized):
                    self.assertIsInstance(p,ProjectedHistory)
                    self.assertEqual(len(p),4)
                    self.assertEqual(len(p.catalogues),3)
                    self.assertEqual(p[-1]['sha256'],rows[-1]['sha256'])
                    self.assertEqual(a.retained_catalogues(p,keep),expected)
                    self.assertEqual(list(a.retained_catalogues(p,keep)['CRYPTO']),list(expected['CRYPTO']))
                    got,actual=materialized.take(p)
                    self.assertEqual(got,state);self.assertEqual(actual.__dict__,summary.__dict__)
                    with self.assertRaises(TypeError):list(p)
                    a.append_batch(root,p,batch(5,third))
            self.assertEqual(a.read_state(root)[:4],rows)
            self.assertEqual(a.read_state(root)[-1]['observed_ms'],5)

    def test_budget_falls_back_to_original_verified_history(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger';a.append_batch(root,[],batch(1,{'CRYPTO':{'e_x':{'generation':1}}}))
            with patch.object(a,'ProjectedHistory',return_value=ProjectedHistory(budget=0)):
                with a.verified_projected_prior(root) as (p,m):
                    self.assertEqual(len(p),1)
                    self.assertEqual(m.take(p)[0],a.restore(a.read_state(root)))

    def test_empty_and_corruption_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'ledger'
            with a.verified_projected_prior(root) as (p,m):
                self.assertEqual(len(p),0);self.assertEqual(m.take(p)[0],a.restore([]))
            a.append_batch(root,[],batch(1,{}))
            file=next(root.glob('ledger-*.jsonl'))
            file.write_text(file.read_text().replace('"prev_sha256":"GENESIS"','"prev_sha256":"INVALID"'))
            with self.assertRaises(ValueError):
                with a.verified_projected_prior(root):self.fail('corrupt prefix accepted')


if __name__=='__main__':unittest.main()
