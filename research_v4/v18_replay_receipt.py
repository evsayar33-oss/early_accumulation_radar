"""Small durable proof of a fully checked sealed ledger; never a trading state cache."""
from hashlib import sha256
import json
from pathlib import Path
import os
import tempfile

NAME = 'verified_replay_receipt.json'
SCHEMA = 'EAR.v18.verified-replay.v1'
MAX_RECEIPT_BYTES = 4096


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def proof(rows, tail, count, version):
    if not rows or type(count) is not int or count < 1:
        raise ValueError('invalid replay receipt')
    return dict(schema=SCHEMA, verifier=version, shards=len(rows), manifest_sha256=digest(rows),
                batches=count, tail_sha256=tail['sha256'], tail_scan_ms=tail['scan_utc_ms'])


def load(root, rows, version, physical_tail):
    """Use only a receipt from the trusted evidence checkout, never an Actions cache."""
    try:
        path = Path(root) / NAME
        if path.stat().st_size > MAX_RECEIPT_BYTES:
            return None
        data = json.loads(path.read_bytes())
        n = data['shards']
        if type(n) is not int or not 1 <= n <= len(rows):
            return None
        if data != proof(rows[:n], physical_tail(n), data['batches'], version):
            return None
        return data
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def write(root, data):
    path = Path(root) / NAME
    raw = json.dumps(data, sort_keys=True, separators=(',', ':')).encode() + b'\n'
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError('replay receipt too large')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.replay-', delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(raw); out.flush(); os.fsync(out.fileno())
            out.close(); os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
