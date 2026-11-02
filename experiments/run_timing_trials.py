"""Timed off/filter repeats with the timing-instrumented isolated build (output/integrated_wifi_timing).

Runs REPEATS runs per mode in parallel (separate processes, separate output folders), on the same
derived inputs and WiFi data as the integrated trials. Per run it records the loop-stage timing CSV
(STELLA_LOOP_TIMING) and whole-process user/sys CPU from wait4. Baseline outputs, the earlier isolated
build and the raw session are hash-checked before and after.

usage: python3 run_timing_trials.py <session_name> <manifest.json> <wifi_data.json> <out_dir> [repeats]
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

BUILD = ROOT / 'output/integrated_wifi_timing'
PREV = ROOT / 'output/integrated_wifi'
HEADER = ('query_kf_id,query_timestamp_s,query_host_utc_ns,cand_kf_id,cand_timestamp_s,cand_host_utc_ns,mode,'
          'decision,reason,effective_admit,common_bssids,mae_db,decision_us\n')


def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def main():
    name, manifest, data, out_root = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    repeats = int(sys.argv[5]) if len(sys.argv) > 5 else 3
    raw = Path('/root/autodl-tmp/raw') / name
    base = ROOT / 'output' / (name + '_V_RGBD_rectified_paced_run01')
    out_root.mkdir(exist_ok=False)
    built = json.loads((BUILD / 'build_success.json').read_text())
    runner = BUILD / 'runner-build/run_session'
    if sha(runner) != built['runner_sha256'] or sha(BUILD / 'install/lib/libstella_vslam.so') != built['library_sha256']:
        raise RuntimeError('Timing build changed since build_success.json')
    protected = {str(base / n): sha(base / n) for n in
                 ['loop_candidates.csv', 'frames.csv', 'keyframes.csv', 'map.msg', 'run.json', 'summary.json']}
    protected.update({str(p): sha(p) for p in [PREV / 'install/lib/libstella_vslam.so', PREV / 'runner-build/run_session',
                                                 ROOT / 'output/toolchain/install/lib/libstella_vslam.so']})
    verify(raw, manifest)
    derived = base / 'rectified_camera'
    derived_before = inventory(derived)
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = str(BUILD / 'install/lib') + ':' + str(ROOT / 'output/toolchain/install/lib')
    linkage = subprocess.check_output(['ldd', str(runner)], env=env, text=True)
    if str(BUILD / 'install/lib/libstella_vslam.so') not in next(x for x in linkage.splitlines() if 'libstella_vslam.so' in x):
        raise RuntimeError('Wrong stella library loaded')
    (out_root / 'runtime_linkage.txt').write_text(linkage)
    procs = {}
    for i in range(1, repeats + 1):
        for run_name, mode in [(f'V_control_off_run{i:02d}', 'off'), (f'VW_filter_run{i:02d}', 'filter')]:
            out = out_root / run_name
            out.mkdir()
            shutil.copy2(base / 'camera.yaml', out / 'camera.yaml')
            (out / 'wifi_gate.csv').write_text(HEADER)
            command = [str(runner), '--session', str(raw), '--config', str(out / 'camera.yaml'),
                       '--vocab', str(ROOT / 'output/toolchain/vocab/orb_vocab.fbow'), '--output', str(out),
                       '--image-root', str(derived), '--mask', str(derived / 'mask.png'),
                       '--drain-timeout', '600', '--replay-rate', '1']
            re = env.copy()
            re.update(STELLA_WIFI_MODE=mode, STELLA_WIFI_DATA=str(data), STELLA_WIFI_AUDIT=str(out / 'wifi_gate.csv'),
                      STELLA_LOOP_TIMING=str(out / 'loop_timing.csv'))
            (out / 'run.json').write_text(json.dumps(dict(command=command, mode=mode, **built), indent=2))
            log = (out / 'run.log').open('x')
            p = subprocess.Popen(command, env=re, stdout=log, stderr=subprocess.STDOUT)
            procs[p.pid] = (run_name, mode, out, time.perf_counter(), log)
            print('START', run_name, flush=True)
    results = {}
    while procs:
        pid, status, ru = os.wait4(-1, 0)
        if pid not in procs:
            continue
        run_name, mode, out, t0, log = procs.pop(pid)
        log.close()
        code = os.waitstatus_to_exitcode(status)
        results[run_name] = dict(mode=mode, exit_code=code, wall_s=time.perf_counter() - t0,
                                 user_cpu_s=ru.ru_utime, sys_cpu_s=ru.ru_stime, max_rss_kb=ru.ru_maxrss)
        print('DONE', run_name, json.dumps(results[run_name]), flush=True)
        if code:
            raise RuntimeError(f'{run_name} exit {code}')
        postprocess(out)
    verify(raw, manifest)
    if inventory(derived) != derived_before:
        raise RuntimeError('Shared derived image inputs changed')
    for p, h in protected.items():
        if sha(p) != h:
            raise RuntimeError('Protected file changed: ' + p)
    (out_root / 'process_cpu.json').write_text(json.dumps(dict(results=results, repeats=repeats, parallel=True,
                                                                protected_unchanged=True, raw_and_derived_unchanged=True), indent=2))
    print('TIMING TRIALS OK', flush=True)


if __name__ == '__main__':
    main()
