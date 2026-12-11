"""Exact in-process projections of already verified V18 batches.

No persisted authority, changed statistics, or history pruning. Reuse the
same coverage/forward validators while the main state consumes each batch.
"""
from collections import Counter
from research_v4 import v18_strategy_coverage as coverage
from research_v4 import v18_strategy_forward as forward


class ReplaySummary:
    def __init__(self, cohort):
        self.cohort=cohort
        self.cohort_seen=False
        self.coverage={}
        self.forward=({}, {})
        self.attempts=0
        self.asset_scans=0
        self.asset_registrations=0
        self.v8_counts=Counter()
        self.v8_complete=set()
        self.v8_latest={}
        self.batches=0

    def observe(self,batch):
        coverage.restore((batch,),states=self.coverage)
        forward.restore((batch,),restored=self.forward)
        self.attempts+=len(batch['attempts'])
        self.asset_scans+=len(batch.get('asset_scan',[]))
        self.asset_registrations+=len(batch.get('asset_forward_new',[]))
        if batch.get('source',{}).get('CRYPTO',{}).get('cohort')==self.cohort:
            self.cohort_seen=True
        for row in batch.get('v8_recovery',[]):
            key=row['id'];status=row['status']
            self.v8_counts[status]+=1
            if status=='COMPLETE_MARK_ONLY':
                self.v8_complete.add(key)
                self.v8_latest.pop(key,None)
            elif key not in self.v8_complete:
                stamp=batch['observed_ms']
                self.v8_latest[key]=max(stamp,self.v8_latest.get(key,stamp))
        self.batches+=1

    def stream(self,batches):
        for batch in batches:
            self.observe(batch)
            yield batch

    def known_v8(self,asof,day):
        return self.v8_complete | {key for key,stamp in self.v8_latest.items() if asof-stamp<day}

    def v8_totals(self,new):
        counts=self.v8_counts.copy()
        counts.update(row['status'] for row in new)
        return dict(counts)
