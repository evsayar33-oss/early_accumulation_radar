"""Bounded, disposable SHA-256 keyed cache of immutable V18 archive groups.

Release assets and their original manifest remain authoritative. A cache hit
is never proof of evidence: every restored shard must match its raw receipt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from research_v4.v18_archive import manifest, verify, tag_for

GROUP_SHARDS = 16
MAX_GROUPS = 8
KEY_PREFIX = 'ear-v18-raw-v1-'


def groups(rows):
    full = len(rows) // GROUP_SHARDS
    result = []
    for i in range(max(0, full - MAX_GROUPS), full):
        group = rows[i * GROUP_SHARDS:(i + 1) * GROUP_SHARDS]
        identity = [[r['name'], r['bytes'], r['sha256']] for r in group]
        digest = hashlib.sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()
        result.append({'key': KEY_PREFIX + digest, 'rows': group})
    return result


def plan(root, output, plan_file):
    selected = groups(manifest(root))
    plan_file.write_text(json.dumps(selected, sort_keys=True))
    with output.open('a') as stream:
        for i in range(MAX_GROUPS):
            key = selected[i]['key'] if i < len(selected) else ''
            stream.write(f'key{i}={key}\n')
    print('V18_CACHE_PLAN', json.dumps({'groups': len(selected),
          'shards': sum(len(g['rows']) for g in selected),
          'raw_bytes': sum(r['bytes'] for g in selected for r in g['rows'])}), flush=True)


def load_plan(root, plan_file):
    selected = json.loads(plan_file.read_text())
    if selected != groups(manifest(root)):
        raise ValueError('V18_CACHE_PLAN_CHANGED')
    return selected


def remote_receipts(selected, repo):
    """Only reuse cache when the original remote asset still has its exact receipt."""
    verified = set()
    by_tag = {}
    for group in selected:
        for row in group['rows']:
            by_tag.setdefault(tag_for(row), []).append(row)
    for tag, rows in by_tag.items():
        try:
            release = json.loads(subprocess.run(
                ['gh', 'api', f'repos/{repo}/releases/tags/{tag}'],
                check=True, capture_output=True, text=True, timeout=30).stdout)
            pages = json.loads(subprocess.run(
                ['gh', 'api', '--paginate', '--slurp',
                 f'repos/{repo}/releases/{release["id"]}/assets?per_page=100'],
                check=True, capture_output=True, text=True, timeout=60).stdout)
            assets = {}
            for page in pages:
                for asset in page:
                    if asset['name'] in assets:
                        raise ValueError('V18_CACHE_DUPLICATE_REMOTE_ASSET')
                    assets[asset['name']] = asset
            for row in rows:
                asset = assets.get(row['asset'], {})
                if (asset.get('state') == 'uploaded'
                        and asset.get('size') == row.get('transport_bytes', row['bytes'])
                        and asset.get('digest') == 'sha256:' + row.get('transport_sha256', row['sha256'])):
                    verified.add(row['name'])
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            # Any incomplete remote check falls back to ordinary verified download.
            continue
    return verified


def import_cache(selected, buckets, cache, remote_verified):
    cache.mkdir(parents=True, exist_ok=True)
    reused = invalid = 0
    reused_bytes = 0
    for group in selected:
        directory = buckets / group['key']
        if directory.is_symlink() or not directory.is_dir():
            continue
        for row in group['rows']:
            if row['name'] not in remote_verified:
                continue
            src, dst = directory / row['name'], cache / row['name']
            try:
                if src.is_symlink() or not src.is_file():
                    continue
                verify(src, row)
                if dst.exists() or dst.is_symlink():
                    continue
                os.link(src, dst)
            except (OSError, ValueError):
                invalid += 1
                continue
            reused += 1
            reused_bytes += row['bytes']
    report = {'reused_shards': reused, 'reused_raw_bytes': reused_bytes,
              'invalid_or_unusable': invalid, 'remote_verified_shards': len(remote_verified)}
    print('V18_CACHE_IMPORT', json.dumps(report, sort_keys=True), flush=True)
    return report


def stage_cache(selected, buckets, cache):
    # Only local disposable cache paths are replaced, never Release/Git evidence.
    buckets.mkdir(parents=True, exist_ok=True)
    staged = 0
    for group in selected:
        directory = buckets / group['key']
        for row in group['rows']:
            src = cache / row['name']
            if src.is_symlink():
                raise ValueError('V18_CACHE_STAGE_SYMLINK')
            verify(src, row)
        if directory.is_symlink():
            directory.unlink()
        elif directory.is_dir():
            shutil.rmtree(directory)
        elif directory.exists():
            directory.unlink()
        directory.mkdir()
        for row in group['rows']:
            os.link(cache / row['name'], directory / row['name'])
        staged += 1
    print('V18_CACHE_STAGE', json.dumps({'groups': staged}), flush=True)
    return staged


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('plan', 'import', 'stage'))
    parser.add_argument('--ledger', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--buckets', type=Path)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--repo')
    args = parser.parse_args()
    if args.command == 'plan':
        plan(args.ledger, Path(os.environ['GITHUB_OUTPUT']), args.plan)
    else:
        selected = load_plan(args.ledger, args.plan)
        if args.command == 'import':
            import_cache(selected, args.buckets, args.cache, remote_receipts(selected, args.repo))
        else:
            stage_cache(selected, args.buckets, args.cache)


if __name__ == '__main__':
    main()
