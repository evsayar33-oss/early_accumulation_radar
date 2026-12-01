import unittest
from unittest.mock import patch
from research_v4 import v18_sources as s
from research_v4 import v18_adaptive as a

SEEN=1800000000000
START=(SEEN//s.BAR_MS+1)*s.BAR_MS
ASOF=START+4*3600000
def bar(i,price=10.):
    return dict(start=START+i*s.BAR_MS,end=START+(i+1)*s.BAR_MS,open=price,high=price,low=price,close=price,volume=100.)

class RecoveryTests(unittest.TestCase):
    def test_exact_native_window_and_conflict(self):
        pair=("ABCUSDT","okx")
        row={"id":"abc","symbol":pair[0],"venue":pair[1],"market":"CRYPTO","seen":SEEN}
        data={pair:[bar(i) for i in range(10,16)]}
        complete=[bar(i) for i in range(16)]
        with patch("research_v4.v18_v8_recovery.native_range",return_value=complete) as fetch:
            errors={}
            result=s.recover_pending_windows(data,[row],{pair},ASOF,None,errors,1)
            fetch.assert_called_once_with(*pair,SEEN,ASOF,None)
            self.assertEqual(result["recovered_windows"],1)
            self.assertEqual(a.outcome(data[pair],"CRYPTO",SEEN,now=ASOF)["status"],"COMPLETE_MARK_ONLY")
        data={pair:[bar(10,20.)]}
        with patch("research_v4.v18_v8_recovery.native_range",return_value=complete):
            errors={};result=s.recover_pending_windows(data,[row],{pair},ASOF,None,errors,1)
            self.assertEqual(result["recovered_windows"],0)
            self.assertFalse(s.exact_outcome_window(data[pair],SEEN))
            self.assertIn("NATIVE_OUTCOME_REVISION_CONFLICT",errors["outcome:abc"])
        data={pair:[]}
        with patch("research_v4.v18_v8_recovery.native_range",return_value=complete[1:]):
            result=s.recover_pending_windows(data,[row],{pair},ASOF,None,{},1)
            self.assertEqual(result["recovered_windows"],0)
            self.assertFalse(s.exact_outcome_window(data[pair],SEEN))
