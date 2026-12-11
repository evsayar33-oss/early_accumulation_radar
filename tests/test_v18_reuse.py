import random
import unittest
from research_v4.v18_reuse import RestoredPrior, oldest_pending_pairs

class Test(unittest.TestCase):
    def test_once(self):
        history=[]; calls=[]
        def restore(h):
            calls.append(h)
            return ({}, {}, {}, {}, {}, {}, 0)
        m=RestoredPrior(history,restore)
        self.assertEqual(len(calls),1)
        with self.assertRaises(ValueError): m.take([])
        self.assertIs(m.state[0],m.take(history)[0])
        with self.assertRaises(ValueError): m.take(history)
        self.assertEqual(len(calls),1)
    def test_pairs(self):
        rng=random.Random(12); asof=100000000
        for i in range(50):
            pending=[{'symbol':str(rng.randrange(12)), 'venue':str(rng.randrange(3)), 'seen':rng.randrange(asof), 'market':rng.choice(('CRYPTO','BIST'))} for _ in range(i*10)]
            limit=rng.randrange(1,20)
            req=sorted({(r['symbol'],r['venue']) for r in pending if r['market']=='CRYPTO' and asof-r['seen']>=4*3600000},key=lambda pair:min(r['seen'] for r in pending if (r['symbol'],r['venue'])==pair))[:2*limit]
            self.assertEqual(req,oldest_pending_pairs(pending,asof,limit))
if __name__=='__main__': unittest.main()
