"""Lossless cold storage for V18's physical hash-chain shards.

Release assets use content-addressed names. The manifest is committed with the
active ledger, only after every uploaded file is downloaded and byte-verified.
No archive is ever overwritten or deleted. Missing/corrupt archives fail closed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

TAG = "v18-evidence-archive-v1"
MANIFEST = "archive_manifest.json"
ROTATE_AT = 40 * 1024 * 1024
MAX_SHARD = 8 * 1024 * 1024
MAX_REPLAY = 1024 * 1024 * 1024


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest(root):
    path = root / MANIFEST
    if not path.exists():
        return []
    obj = json.loads(path.read_text())
    if obj.get("schema") != "EAR.v18.archive.v1" or not isinstance(obj.get("shards"), list):
        raise ValueError("V18_ARCHIVE_MANIFEST_SCHEMA")
    rows = obj["shards"]
    if not rows:
        raise ValueError("V18_EMPTY_ARCHIVE_MANIFEST")
    for i, row in enumerate(rows):
        if (row.get("name") != f"ledger-{i:06d}.jsonl"
                or not re.fullmatch(r"[a-f0-9]{64}", row.get("sha256", ""))
                or type(row.get("bytes")) is not int or not 0 < row["bytes"] <= MAX_SHARD
                or row.get("asset") != f"v18-shard-{i:06d}-{row['sha256']}.jsonl"):
            raise ValueError("V18_ARCHIVE_MANIFEST_INVALID")
    return rows


def verify(path, row):
    if not path.is_file() or path.stat().st_size != row["bytes"] or sha(path) != row["sha256"]:
        raise ValueError("V18_ARCHIVE_SHARD_INTEGRITY:" + row["name"])


def combined_files(root):
    rows = manifest(root)
    archived = []
    if rows:
        cache = os.getenv("V18_ARCHIVE_CACHE")
        if not cache:
            raise ValueError("V18_ARCHIVE_CACHE_REQUIRED")
        for r in rows:
            path = Path(cache) / r["name"]
            verify(path, r)
            archived.append(path)
    active = sorted(root.glob("ledger-*.jsonl"))
    files = archived + active
    if sum(f.stat().st_size for f in files) > MAX_REPLAY:
        raise ValueError("V18_REPLAY_CAPACITY_REVIEW_REQUIRED")
    for i, path in enumerate(files):
        if path.name != f"ledger-{i:06d}.jsonl":
            raise ValueError("V18_MISSING_OR_DUPLICATE_SHARD")
    return files


class ReleaseStore:
    def __init__(self, repo):
        self.repo = repo

    def gh(self, *args, check=True):
        return subprocess.run(["gh", "release", *args, "--repo", self.repo],
                              check=check, capture_output=True, text=True)

    def exists(self):
        return self.gh("view", TAG, check=False).returncode == 0

    def ensure(self):
        if not self.exists():
            self.gh("create", TAG, "--target", os.environ["GITHUB_SHA"], "--latest=false",
                    "--title", "V18 immutable evidence archive",
                    "--notes", "Content-addressed physical ledger shards. Do not delete or overwrite.")

    def download(self, row, destination):
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            self.gh("download", TAG, "--pattern", row["asset"], "--dir", tmp)
            found = Path(tmp) / row["asset"]
            verify(found, row)
            shutil.copyfile(found, destination)
        verify(destination, row)

    def save(self, path, row, destination):
        # If a previous run uploaded successfully but failed before Git push,
        # verify and reuse that exact asset; never clobber any release asset.
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            candidate = Path(tmp) / row["asset"]
            shutil.copyfile(path, candidate)
            result = self.gh("upload", TAG, str(candidate), check=False)
            try:
                self.download(row, destination)
            except Exception:
                if result.returncode:
                    raise RuntimeError("V18_ARCHIVE_UPLOAD_OR_REUSE_FAILED") from None
                raise


def prepare(root, cache, store, *, threshold=ROTATE_AT, seal_all=False):
    """Hydrate and verify the chain; seal all active shards before publishing."""
    from research_v4.v18_adaptive import read_state
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["V18_ARCHIVE_CACHE"] = str(cache.resolve())
    rows = manifest(root)
    if rows and not store.exists():
        raise ValueError("V18_ARCHIVE_RELEASE_MISSING")
    for row in rows:
        target = cache / row["name"]
        if not target.exists():
            store.download(row, target)
        verify(target, row)
    if not root.exists():
        return 0
    before = [(x["scan_utc_ms"], x["sha256"]) for x in read_state(root)]
    active = sorted(root.glob("ledger-*.jsonl"))
    if not active or (not seal_all and (
        sum(f.stat().st_size for f in active) <= threshold or len(active) < 2
    )):
        return 0
    store.ensure()
    moved = active if seal_all else active[:-1]
    new = list(rows)
    for path in moved:
        i = len(new)
        h = sha(path)
        row = dict(name=path.name, sha256=h, bytes=path.stat().st_size,
                   asset=f"v18-shard-{i:06d}-{h}.jsonl")
        store.save(path, row, cache / path.name)
        verify(cache / path.name, row)
        new.append(row)
    # SHA chain is checked again after rotation, across shard/fragment boundaries.
    tmp = root / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps({"schema":"EAR.v18.archive.v1","shards":new},sort_keys=True)+"\n")
    tmp.replace(root / MANIFEST)
    for path in moved:
        path.unlink()
    after = [(x["scan_utc_ms"], x["sha256"]) for x in read_state(root)]
    if before != after:
        raise ValueError("V18_ARCHIVE_REPLAY_MISMATCH")
    return len(moved)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--seal-all", action="store_true",
                        help="Verify and archive every active shard before Git publication")
    args = parser.parse_args()
    moved = prepare(args.ledger, args.cache, ReleaseStore(args.repo), seal_all=args.seal_all)
    print("V18_ARCHIVE_VERIFIED", moved, "new sealed shards")


if __name__ == "__main__":
    main()
