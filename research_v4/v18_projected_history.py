"""Bounded catalogue-only history for streaming, verified research materialization.

All logical batches are consumed and verified by the caller. This is a run-local
projection, not an independent evidence store or a cache that can replace replay.
"""
import json
import zlib
from research_v4.v18_history import available_memory, MIB


class ProjectionBudgetExceeded(ValueError):
    pass


class ProjectedHistory:
    def __init__(self, *, budget=None):
        self.budget = min(64*MIB, available_memory()//16) if budget is None else budget
        self.catalogues = []
        self.catalogue_bytes = 0
        self.count = 0
        self.tail = None
        self._sealed_prefix = None

    def capture(self, batches):
        for batch in batches:
            catalog = batch.get('catalog', {})
            # Preserve dictionary ordering, including older parameter definitions.
            raw = json.dumps(catalog,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
            packed = zlib.compress(raw,1)
            # Consecutive identical catalogues are interchangeable in reverse
            # missing-key search: the first match already removes every key.
            if not self.catalogues or self.catalogues[-1] != packed:
                if self.catalogue_bytes+len(packed)>self.budget:
                    raise ProjectionBudgetExceeded('V18_CATALOGUE_PROJECTION_BUDGET')
                self.catalogues.append(packed)
                self.catalogue_bytes += len(packed)
            self.tail = {k:batch[k] for k in ('observed_ms','scan_utc_ms','sha256')}
            self.tail['catalog'] = catalog
            self.count += 1
            yield batch

    def __len__(self):
        return self.count

    def __getitem__(self, index):
        if index != -1 or self.tail is None:
            raise IndexError(index)
        return self.tail

    def __iter__(self):
        # A future caller must not accidentally treat a projection as raw history.
        raise TypeError('V18_PROJECTED_HISTORY_NOT_FULL_LEDGER')

    def catalogue_history(self):
        for packed in reversed(self.catalogues):
            yield {'catalog':json.loads(zlib.decompress(packed))}
