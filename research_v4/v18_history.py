"""Measured resource bounds and a temporary, spillable sequence of verified batches.

The original ledger and hash-chain are authoritative. Spill files are run-local,
not Git evidence. No observation, attempt, outcome or failure is dropped.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zlib

MIB=1024**2
GIB=1024**3


def available_memory():
    """Use both OS available RAM and the container's actual limit, when present."""
    values=[]
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                values.append(int(line.split()[1])*1024);break
    except (OSError,ValueError,IndexError):pass
    for limit,used in (('/sys/fs/cgroup/memory.max','/sys/fs/cgroup/memory.current'),
                       ('/sys/fs/cgroup/memory/memory.limit_in_bytes','/sys/fs/cgroup/memory/memory.usage_in_bytes')):
        try:
            values.append(max(0,int(Path(limit).read_text())-int(Path(used).read_text())))
        except (OSError,ValueError):pass
    if not values:
        try:values.append(os.sysconf('SC_AVPHYS_PAGES')*os.sysconf('SC_PAGE_SIZE'))
        except (OSError,ValueError,AttributeError):pass
    if not values:raise ValueError('V18_MEMORY_MEASUREMENT_UNAVAILABLE')
    return min(values)


def decode(payload):
    # JSON materialization can require several times its serialized size.
    # Bound decompression BEFORE allocation, from current available memory.
    limit=available_memory()//5
    if limit<8*MIB:raise ValueError('V18_MEASURED_MEMORY_CAPACITY')
    d=zlib.decompressobj()
    raw=d.decompress(payload,limit+1)
    if len(raw)>limit or d.unconsumed_tail:raise ValueError('V18_MEASURED_BATCH_CAPACITY')
    if not d.eof:raise ValueError('V18_INCOMPLETE_COMPRESSED_BATCH')
    return raw


class SpillHistory:
    def __init__(self, path, memory_budget):
        self.path=Path(path);self.memory_budget=memory_budget
        self.rows=[];self.bytes=0;self.count=0;self.db=None
    def _store(self, row, raw):
        if self.db is None:raise AssertionError
        disk=shutil.disk_usage(self.path.parent)
        if len(raw)+16*MIB>max(0,disk.free-max(GIB,disk.total//10)):
            raise ValueError('V18_HISTORY_MEASURED_DISK_CAPACITY')
        self.db.execute('INSERT INTO batches VALUES (?,?)',(row,raw))
    def add(self,batch):
        raw=json.dumps(batch,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
        # A conservative expansion allowance; switch before the list consumes RAM.
        if self.db is None and (self.bytes+len(raw)*5>self.memory_budget or available_memory()<256*MIB):
            self.db=sqlite3.connect(self.path)
            self.db.execute('PRAGMA journal_mode=OFF')
            self.db.execute('PRAGMA synchronous=OFF')
            self.db.execute('PRAGMA cache_size=-8192')
            self.db.execute('CREATE TABLE batches (seq INTEGER PRIMARY KEY, payload BLOB NOT NULL)')
            for i,b in enumerate(self.rows):
                self._store(i,json.dumps(b,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode())
            self.rows.clear()
        if self.db is None:
            self.rows.append(batch);self.bytes+=len(raw)*5
        else:self._store(self.count,raw)
        self.count+=1
    def __len__(self):return self.count
    def __getitem__(self,i):
        if i<0:i+=self.count
        if not 0<=i<self.count:raise IndexError(i)
        if self.db is None:return self.rows[i]
        raw=self.db.execute('SELECT payload FROM batches WHERE seq=?',(i,)).fetchone()[0]
        if len(raw)>available_memory()//5:raise ValueError('V18_MEASURED_BATCH_CAPACITY')
        return json.loads(raw)
    def __iter__(self):
        if self.db is None:yield from self.rows
        else:
            for i in range(self.count):yield self[i]
    def __reversed__(self):
        if self.db is None:yield from reversed(self.rows)
        else:
            for i in range(self.count-1,-1,-1):yield self[i]
    def close(self):
        if self.db is not None:self.db.close()


@contextmanager
def verified_history(batches, *, memory_budget=None):
    """Keep small histories in RAM; larger histories spill without reordering."""
    budget=min(512*MIB,available_memory()//8) if memory_budget is None else memory_budget
    with tempfile.TemporaryDirectory(prefix='v18-verified-history-') as tmp:
        history=SpillHistory(Path(tmp)/'history.sqlite',budget)
        try:
            for b in batches:history.add(b)
            if history.db is not None:history.db.commit()
            print('V18_HISTORY_CAPACITY',{'batches':len(history),'mode':'disk' if history.db is not None else 'memory',
                                         'available_memory_bytes':available_memory()},flush=True)
            yield history
        finally:history.close()
