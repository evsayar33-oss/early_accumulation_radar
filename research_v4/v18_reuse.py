"""Run-local reuse of a fully verified materialization; no persistent trust."""

class RestoredPrior:
    def __init__(self, history, restore):
        self.history = history
        self.state = restore(history)

    def take(self, history):
        if history is not self.history or self.state is None:
            raise ValueError('V18_RESTORED_PRIOR_MISMATCH')
        result = self.state
        self.state = None
        self.history = None
        return result


def oldest_pending_pairs(pending, asof, limit):
    oldest = {}
    eligible = set()
    for row in pending:
        pair = row['symbol'], row['venue']
        seen = row['seen']
        oldest[pair] = min(oldest.get(pair, seen), seen)
        if row['market'] == 'CRYPTO' and asof-seen >= 4*3600000:
            eligible.add(pair)
    return sorted(eligible, key=oldest.__getitem__)[:2*limit]
