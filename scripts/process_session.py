#!/usr/bin/env python3
"""One command: verify, configure, run, export audit tables, summarize."""
import argparse
import csv
import hashlib
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import sys
from common import read_frames, read_depth_frames, outside, exclusive_json
from gen_config import generate
from make_upload_manifest import verify
from self_check import rows, check

ROOT = Path(__file__).resolve().parents[1]
POSE = ['tx','ty','tz','qx','qy','qz','qw']

def write_csv(path, fields, data):
    with Path(path).open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader(); writer.writerows(data)

def postprocess(out):
    created, final = rows(out / 'keyframes_created.csv'), rows(out / 'keyframes_final.csv')
    all_kfs = {}
    for k in created:
        if k['kf_id'] in all_kfs:
            raise ValueError(f'Duplicate created keyframe ID: {k["kf_id"]}; upstream reset/reused IDs')
        all_kfs[k['kf_id']] = dict(k, pose_source='insertion_snapshot')
    for k in final: all_kfs[k['kf_id']] = dict(k, pose_source='final_map')
    write_csv(out / 'keyframes.csv', ['kf_id','timestamp_s'] + POSE + ['pose_source'],
              [all_kfs[k] for k in sorted(all_kfs, key=int)])
    corrected = {}
    for line in (out / 'frame_trajectory.tum').read_text().splitlines():
        fields = line.split()
        if len(fields) != 8: raise ValueError('Malformed official TUM trajectory')
        t = float(fields[0])
        if t in corrected: raise ValueError('Duplicate official trajectory timestamp')
        corrected[t] = dict(zip(POSE, fields[1:]))
    all_frames = []
    for row in rows(out / 'frames.csv'):
        t = float(row['timestamp_s'])
        p = corrected.pop(t, None)
        all_frames.append(dict(sequence=row['sequence'], host_utc_ns=row['host_utc_ns'],
                               timestamp_s=row['timestamp_s'], tracking_state=row['tracking_state'],
                               final_pose_available=int(p is not None),
                               **(p or dict.fromkeys(POSE, ''))))
    if corrected: raise ValueError('Official trajectory contains timestamps absent from frames.csv')
    write_csv(out / 'full_frame_trajectory.csv',
              ['sequence','host_utc_ns','timestamp_s','tracking_state','final_pose_available'] + POSE, all_frames)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('session', type=Path)
    p.add_argument('--manifest', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--vocab', type=Path, default=ROOT / 'output/toolchain/vocab/orb_vocab.fbow')
    p.add_argument('--runner', type=Path, default=ROOT / 'output/toolchain/install/bin/run_session')
    p.add_argument('--load-map', type=Path)
    p.add_argument('--rectify-inverse', action='store_true')
    p.add_argument('--setup', choices=['monocular','RGBD'], default='monocular')
    p.add_argument('--baseline-m', type=float)
    p.add_argument('--timeout', type=float, default=43200, help='Whole runner timeout, seconds')
    p.add_argument('--drain-timeout', type=float, default=600)
    p.add_argument('--replay-rate', type=float, default=0., help='0: fastest; 1: original capture cadence; timestamps never change')
    a = p.parse_args()
    session = a.session.resolve(strict=True)
    out = outside(a.output, session)
    out.mkdir(parents=True, exist_ok=False)
    try:
        if a.timeout <= 0 or a.drain_timeout <= 0: raise ValueError('Timeout must be positive')
        if not math.isfinite(a.replay_rate) or a.replay_rate < 0: raise ValueError('Replay rate must be finite and nonnegative')
        verify(session, a.manifest)
        print('Input SHA256 verified', flush=True)
        frames = read_frames(session)
        if a.setup == 'RGBD': read_depth_frames(session)
        image_root = mask = None
        if a.rectify_inverse:
            from rectify_inverse import rectify
            image_root = rectify(session, out / 'rectified_camera', rgbd=a.setup == 'RGBD')
            mask = image_root / 'mask.png'
        generate(session, out / 'camera.yaml', rectified=a.rectify_inverse, setup=a.setup, baseline_m=a.baseline_m)
        vocab, runner = a.vocab.resolve(strict=True), a.runner.resolve(strict=True)
        command = [str(runner), '--session', str(session), '--config', str(out / 'camera.yaml'),
                   '--vocab', str(vocab), '--output', str(out), '--drain-timeout', str(a.drain_timeout),
                   '--replay-rate', str(a.replay_rate)]
        if a.load_map: command += ['--load-map', str(a.load_map.resolve(strict=True))]
        if image_root: command += ['--image-root', str(image_root), '--mask', str(mask)]
        source_hashes = {}
        for name in ('CMakeLists.txt','src/run_session.cc','src/baseline_trace.h',
                     'patches/0001-observation-only-loop-trace.patch',
                     'scripts/process_session.py','scripts/common.py','scripts/gen_config.py',
                     'scripts/rectify_inverse.py','scripts/self_check.py','requirements-rectify.txt'):
            src = ROOT / name
            target = out / 'source_snapshot' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            source_hashes[name] = hashlib.sha256(src.read_bytes()).hexdigest()
        exclusive_json(out / 'run.json', dict(command=command, frame_count=len(frames),
            replay_rate=a.replay_rate, setup=a.setup, baseline_m=a.baseline_m,
            source_sha256=source_hashes,
            timestamp_source='host_utc_ns / 1e9, no offset',
            manifest_sha256=hashlib.sha256(a.manifest.read_bytes()).hexdigest(),
            vocabulary_sha256=hashlib.sha256(vocab.read_bytes()).hexdigest(),
            runner_sha256=hashlib.sha256(runner.read_bytes()).hexdigest(),
            toolchain_versions=(ROOT / 'output/toolchain/versions.lock').read_text() if (ROOT / 'output/toolchain/versions.lock').exists() else 'unavailable'))
        env = os.environ.copy()
        prefix = ROOT / 'output/toolchain/install'
        env['LD_LIBRARY_PATH'] = str(prefix / 'lib') + ':' + env.get('LD_LIBRARY_PATH', '')
        with (out / 'run.log').open('x', encoding='utf-8') as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, timeout=a.timeout)
        if result.returncode:
            raise RuntimeError(f'run_session exit={result.returncode}; see {out / "run.log"}')
        postprocess(out)
        report = check(out, require_success=False)
        if report['frames'] != len(frames): raise ValueError('Processed frame count mismatch')
        # Verify read-only invariant across the run, not just the upload.
        verify(session, a.manifest)
        exclusive_json(out / 'summary.json', report)
        exclusive_json(out / 'status.json', dict(status='success', exit_code=0))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f'SUCCESS: {out}')
    except BaseException as e:
        exclusive_json(out / 'status.json', dict(status='failed', error=str(e), exit_code=1))
        print(f'ERROR: {e}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
