import tempfile
from pathlib import Path
import unittest
from radar.ledger import digest
from research_v4 import v18_adaptive as a, v18_strategy_forward as f, v18_strategy_coverage as c
from research_v4 import v18_materialized_projection as p


def batch(stamp,**kw):
    return dict(schema=a.VERSION,observed_ms=stamp,scan_utc_ms=stamp,sha256=str(stamp)*64,
                cursor=stamp,observations=[],settlements=[],attempts=[],locks=[],decisions=[],shadows=[],**kw)


class ProjectionTests(unittest.TestCase):
    def fixtures(self):
        r={'id':digest([f.VERSION,'r']),'rule_id':'r','rule':{'market':'CRYPTO','terms':[['x',True]]},'registered_ms':1,'end':2}
        scan=dict(version=c.VERSION,market='CRYPTO',new_features=['x'],frontier=c.empty()['frontier'],
                  receipts=[dict(size=1,rank=0,status='BLOCKED_EVIDENCE',population='p',dataset='d')])
        one=batch(1,strategy_forward_new=[r],strategy_scan=[scan],catalog={'CRYPTO':{'x':{'frame':'1h'}}},
                  v8_recovery=[{'id':'v','status':'SOURCE_FAILED'}])
        one['observations']=[{'id':'o','features':{'x':True}}]
        one['attempts']=[{'rule_id':'r','stats':{'valid':1}}]
        two=batch(2,strategy_forward_decisions=[{'id':r['id'],'rule_id':'r','status':'STRATEGY_FORWARD_NOT_REPLICATED','independent_receipt':{'checks':{'x':False}}}],
                  v8_recovery=[{'id':'v','status':'COMPLETE_MARK_ONLY'}],catalog={})
        two['settlements']=[{'id':'o','outcome':{'status':'COMPLETE_MARK_ONLY'}}]
        return one,two

    def test_exact_persist_resume_and_order(self):
        one,two=self.fixtures();prefix=p.Projection(a.source.COHORT).advance([one])
        rows=[{'sha256':'a'}]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'checkpoint.gz'
            receipt=p.save(prefix,path,rows,max_bytes=1024**2)
            restored=p.load(path,receipt,prefix.prefix(rows),cohort=a.source.COHORT)
            self.assertEqual(restored.fingerprint(),prefix.fingerprint())
            restored.advance([two]);full=p.Projection(a.source.COHORT).advance([one,two])
            self.assertEqual(restored.fingerprint(),full.fingerprint())
            self.assertEqual(restored.state,a.restore([one,two]))
            self.assertEqual(restored.summary.forward,f.restore([one,two]))
            self.assertEqual(restored.summary.coverage,c.restore([one,two]))
            self.assertEqual(restored.catalogs,[one['catalog'],two['catalog']])

    def test_reject_bad_prefix_bytes_and_cap(self):
        one,_=self.fixtures();prefix=p.Projection(a.source.COHORT).advance([one]);rows=[{'sha256':'a'}]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'checkpoint.gz';receipt=p.save(prefix,path,rows,max_bytes=1024**2)
            for changed in ({**prefix.prefix(rows),'shards':2},{**prefix.prefix(rows),'verifier':'bad'}):
                with self.assertRaises(ValueError):p.load(path,receipt,changed,cohort=a.source.COHORT)
            with self.assertRaises(ValueError):p.save(prefix,Path(tmp)/'too-small',rows,max_bytes=1)
            self.assertFalse((Path(tmp)/'too-small').exists())
            path.write_bytes(path.read_bytes()+b'x')
            with self.assertRaises(ValueError):p.load(path,receipt,prefix.prefix(rows),cohort=a.source.COHORT)

    def test_exact_feature_types_order_and_non_boolean_fallback(self):
        for features in ({'z':None,'a':False,'m':True,'x':None,'b':True},{}, {'a':1}):
            packed=p.pack_features(features)
            if features=={'a':1}:
                self.assertIsNone(packed);continue
            self.assertEqual(list(p.unpack_features(list(features),packed).items()),list(features.items()))
        for raw in ('Aw==','BA==',''):
            with self.assertRaises(ValueError):p.unpack_features(['x'],raw)
        one,_=self.fixtures()
        one['observations']=[{'id':'one','features':{'z':True,'a':None}}, {'id':'two','features':{'z':False,'a':True}},
                             {'id':'mixed','features':{'z':1,'a':False}}]
        state=p.Projection(a.source.COHORT).advance([one]);rows=[{'sha256':'a'}]
        self.assertEqual(sum(r[0]=='feature_keys' for r in state.records()),1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'checkpoint.gz';receipt=p.save(state,path,rows,max_bytes=1024**2)
            loaded=p.load(path,receipt,state.prefix(rows),cohort=a.source.COHORT)
            self.assertEqual(loaded.fingerprint(),state.fingerprint())
            self.assertEqual(loaded.state,state.state)

    def test_suffix_rejects_duplicate_observation(self):
        one,_=self.fixtures();prefix=p.Projection(a.source.COHORT).advance([one])
        duplicate=batch(3);duplicate['observations']=one['observations']
        with self.assertRaises(ValueError):prefix.advance([duplicate])


if __name__=='__main__':unittest.main()
