"""Repeat the ORIGINAL baseline runner (output/toolchain/install, no WiFi code) on one session's existing rectified
inputs, to measure run-to-run variability of the unmodified visual system. Runs in parallel; outputs only in a new
folder. The baseline output folder, raw session and libraries are hash-checked before and after.

usage: python3 run_baseline_repeats.py <session_name> <manifest.json> <out_dir> [repeats]
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path('/root/autodl-tmp/visual_baseline')
sys.path.insert(0, str(ROOT / 'scripts'))
from process_session import postprocess           # noqa: E402
from make_upload_manifest import verify, inventory  # noqa: E402

TOOL = ROOT / 'output/toolchain/install'


def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def main():
    name, manifest, out_root = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    repeats = int(sys.argv[4]) if len(sys.argv) > 4 else 6
    raw = Path('/root/autodl-tmp/raw') / name
    base = ROOT / 'output' / (name + '_V_RGBD_rectified_paced_run01')
    runner = TOOL / 'bin/run_session'
    base_run = json.loads((base / 'run.json').read_text())
    if sha(runner) != base_run['runner_sha256']:
        raise RuntimeError('toolchain runner differs from the one used for the baseline')
    protected = {str(p): sha(p) for p in [base / 'loop_candidates.csv', base / 'map.msg', base / 'summary.json',
                                         runner, TOOL / 'lib/libstella_vslam.so']}
    out_root.mkdir(exist_ok=False)
    verify(raw, manifest)
    derived = base / 'rectified_camera'
    derived_before = inventory(derived)
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = str(TOOL / 'lib')
    for k in ('STELLA_WIFI_MODE', 'STELLA_WIFI_DATA', 'STELLA_WIFI_AUDIT', 'STELLA_LOOP_TIMING'):
        env.pop(k, None)
    procs = {}
    for i in range(1, repeats + 1):
        out = out_root / f'V_original_off_run{i:02d}'
        out.mkdir()
        shutil.copy2(base / 'camera.yaml', out / 'camera.yaml')
        cmd = [str(runner), '--session', str(raw), '--config', str(out / 'camera.yaml'),
               '--vocab', str(ROOT / 'output/toolchain/vocab/orb_vocab.fbow'), '--output', str(out),
               '--image-root', str(derived), '--mask', str(derived / 'mask.png'),
               '--drain-timeout', '600', '--replay-rate', '1']
        (out / 'run.json').write_text(json.dumps(dict(command=cmd, runner_sha256=base_run['runner_sha256']), indent=2))
        log = (out / 'run.log').open('x')
        p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        procs[p.pid] = (out, time.perf_counter(), log)
        print('START', out.name, flush=True)
    while procs:
        pid, status, _ = os.wait4(-1, 0)
        if pid not in procs:
            continue
        out, t0, log = procs.pop(pid)
        log.close()
        code = os.waitstatus_to_exitcode(status)
        print('DONE', out.name, 'exit', code, f'{time.perf_counter() - t0:.0f} s', flush=True)
        if code:
            raise RuntimeError(f'{out.name} exit {code}')
        postprocess(out)
    verify(raw, manifest)
    if inventory(derived) != derived_before:
        raise RuntimeError('Shared derived image inputs changed')
    for p, h in protected.items():
        if sha(p) != h:
            raise RuntimeError('Protected file changed: ' + p)
    print('BASELINE REPEATS OK', flush=True)


if __name__ == '__main__':
    main()
