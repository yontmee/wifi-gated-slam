#!/usr/bin/env python3
"""Portable JSON SHA256 manifest. Manifest must live outside the session."""
import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath
from common import outside, exclusive_json

def inventory(root):
    records = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():
            raise ValueError(f'Symlinks not allowed in raw session: {p}')
        if p.is_file():
            digest = hashlib.sha256()
            before = p.stat()
            with p.open('rb') as f:
                for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
                    digest.update(block)
            after = p.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError(f'Input changed while hashing: {p}')
            records[p.relative_to(root).as_posix()] = {'size': after.st_size, 'sha256': digest.hexdigest()}
    if not records:
        raise ValueError('Session contains no files')
    return records

def verify(root, manifest):
    doc = json.loads(Path(manifest).read_text(encoding='utf-8'))
    if doc.get('schema') != 1:
        raise ValueError('Unsupported manifest schema')
    expected = doc['files']
    for name in expected:
        rel = PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or ':' in name or '\\' in name:
            raise ValueError(f'Unsafe manifest path: {name}')
    actual = inventory(root)
    missing, extra = sorted(expected.keys() - actual.keys()), sorted(actual.keys() - expected.keys())
    damaged = sorted(k for k in actual.keys() & expected.keys() if actual[k] != expected[k])
    if missing or extra or damaged:
        raise ValueError(json.dumps(dict(missing=missing, extra=extra, damaged=damaged), ensure_ascii=False))
    return len(actual)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['create', 'verify'])
    p.add_argument('session', type=Path)
    p.add_argument('manifest', type=Path)
    args = p.parse_args()
    root = args.session.resolve(strict=True)
    target = outside(args.manifest, root)
    if args.mode == 'create':
        files = inventory(root)
        exclusive_json(target, dict(schema=1, session_name=root.name, files=files))
        print(f'MANIFEST OK: {len(files)} files -> {target}')
    else:
        print(f'VERIFY OK: {verify(root, target)} files, SHA256 and exact file set match')

if __name__ == '__main__':
    try: main()
    except Exception as e:
        print(f'ERROR: {e}', file=sys.stderr); sys.exit(1)
