"""Run-local verified-prefix reuse. Immutable ledger bytes remain authoritative."""
from dataclasses import dataclass
import base64
import json
from pathlib import Path


@dataclass(frozen=True)
class SealedPrefix:
    root: str
    manifest_identity: str
    shard_count: int
    batch_count: int
    tail_sha256: str
    tail_scan_ms: int


def identity(rows):
    return json.dumps(rows, sort_keys=True, separators=(',', ':'), allow_nan=False)


def capture(root, rows, tail, count):
    if not rows or tail is None or count <= 0:
        raise ValueError('V18_INVALID_VERIFIED_PREFIX')
    return SealedPrefix(str(Path(root).resolve()), identity(rows), len(rows), count,
                        tail['sha256'], tail['scan_utc_ms'])


def check_prefix(prefix, root, rows, tail, count):
    if (str(Path(root).resolve()) != prefix.root or identity(rows) != prefix.manifest_identity
            or len(rows) != prefix.shard_count or count != prefix.batch_count
            or tail['sha256'] != prefix.tail_sha256 or tail['scan_utc_ms'] != prefix.tail_scan_ms):
        raise ValueError('V18_VERIFIED_PREFIX_CHANGED')


def iter_verified_files(files, *, digest, decode, start=0, prev='GENESIS', last=0):
    """Verify every physical record and complete logical batch, including fragments.

    Non-genesis use is only for a suffix after an already verified sealed prefix.
    Caller must independently recheck the complete prefix's physical identities.
    """
    seen=False;fragments=[];fragment_id=None;fragment_total=0;fragment_clock=None
    for index,file in enumerate(files,start):
        if file.name!=f'ledger-{index:06d}.jsonl':raise ValueError('V18_MISSING_SHARD')
        with file.open(encoding='utf8') as stream:
            for line in stream:
                r=json.loads(line);h=r.pop('sha256')
                if r['prev_sha256']!=prev or digest(r)!=h or r['scan_utc_ms']<=last:
                    raise ValueError('V18_LEDGER_HASH_CHAIN_CORRUPT')
                prev=h;last=r['scan_utc_ms']
                part=r.get('fragment')
                if part is not None:
                    if not fragments:
                        fragment_id=part['id'];fragment_total=part['total'];fragment_clock=r['observed_ms']
                    if (part['id']!=fragment_id or part['total']!=fragment_total or fragment_total<2
                        or part['index']!=len(fragments) or r['observed_ms']!=fragment_clock):
                        raise ValueError('V18_LEDGER_FRAGMENT_SEQUENCE')
                    fragments.append(r['compressed'])
                    if len(fragments)<fragment_total:continue
                    payload=''.join(fragments)
                    if digest(payload)!=fragment_id:raise ValueError('V18_LEDGER_FRAGMENT_HASH')
                    fragments=[];fragment_id=None;fragment_total=0;fragment_clock=None
                else:
                    if fragments:raise ValueError('V18_LEDGER_INCOMPLETE_FRAGMENT')
                    payload=r['compressed']
                raw=decode(base64.b64decode(payload,validate=True))
                b=json.loads(raw)
                if b['observed_ms']!=r['observed_ms']:raise ValueError('V18_LEDGER_CLOCK')
                seen=True
                yield {**b,'scan_utc_ms':r['scan_utc_ms'],'sha256':h}
    if fragments:raise ValueError('V18_LEDGER_INCOMPLETE_FRAGMENT')
    if not seen:raise ValueError('V18_EXISTING_STATE_EMPTY')
