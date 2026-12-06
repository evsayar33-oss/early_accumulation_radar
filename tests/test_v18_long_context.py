import importlib.util
import unittest
from unittest.mock import Mock
from research_v4 import v18_adaptive as a, v18_sources as s


EXT=all(importlib.util.find_spec(n) for n in ("pandas","numpy","eaverse","research","scipy"))

def bars(width,n,start=0):
    return [{"start":start+i*width,"end":start+(i+1)*width,
             "open":100+i*.2,"high":101+i*.2,"low":99+i*.2,
             "close":100.5+i*.2,"volume":100+i} for i in range(n)]


class LongContext(unittest.TestCase):
    def spec(self,frame):
        return {"kind":"numeric","family":"return_pct","window":1,
                "operator":"above","threshold":0.0,"frame":frame}

    @unittest.skipUnless(EXT,"Dedicated research CI installs pinned engines")
    def test_exact_completed_context_and_no_future(self):
        day=24*3600000
        base=bars(s.BAR_MS,96*3)
        native=bars(s.CONTEXT_BAR_MS,18)
        specs={f:self.spec(f) for f in ("8h","12h","1d")}
        full,errors=a.compute_flags(base,"CRYPTO",specs,native)
        self.assertFalse(errors)
        self.assertIsNone(full["1d"][95])
        self.assertTrue(full["1d"][191])
        short,_=a.compute_flags(base[:216],"CRYPTO",specs,native[:13])
        for key in specs:self.assertEqual(short[key],full[key][:216])
        self.assertTrue(full["8h"][63])
        self.assertTrue(full["12h"][95])

    @unittest.skipUnless(EXT,"Dedicated research CI installs pinned engines")
    def test_missing_context_unknown_not_negative(self):
        base=bars(s.BAR_MS,96*3)
        specs={"daily":self.spec("1d")}
        native=bars(s.CONTEXT_BAR_MS,18)
        del native[6]
        out,_=a.compute_flags(base,"CRYPTO",specs,native)
        self.assertIsNone(out["daily"][-1]) # third day cannot bridge omitted second
        empty,_=a.compute_flags(base,"CRYPTO",specs)
        self.assertTrue(all(v is None for v in empty["daily"]))

    def test_exchange_specific_width_and_closed_timestamp(self):
        w=s.CONTEXT_BAR_MS
        now=w*3+1000
        rows=[[str(i*w),"100","102","99","101","2","4","400","1"] for i in range(4)]
        get=Mock(return_value={"code":"0","data":rows})
        data=s.fetch_context_candles("LINKUSDT","okx",now,get)
        self.assertEqual(len(data),3)
        self.assertEqual(data[-1]["end"],w*3)
        self.assertIn("bar=4H",get.call_args.args[0])
        self.assertRaises(ValueError,s.fetch_context_candles,"LINKUSDT","okx",w*5,get)

if __name__=="__main__":unittest.main()
