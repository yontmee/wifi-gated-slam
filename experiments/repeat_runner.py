"""Many repeated runs of one session under three conditions, interleaved so that server load is the same for all:
  original  output/toolchain/install runner (unmodified stella_vslam + observation trace), no WiFi code
  off       isolated WiFi build (output/integrated_wifi), STELLA_WIFI_MODE=off
  filter    isolated WiFi build, STELLA_WIFI_MODE=filter (gate 6/12 dB, >= 20 common BSSIDs)
  filter_v2 v2 build (output/integrated_wifi_v2), filter + STELLA_WIFI_DISJOINT=1: also reject when both scans hold
            >= 20 BSSIDs but share < 20 (different floor / far apart)
  filter_v3 v3 build (output/integrated_wifi_v3): filter_v2 + the same veto on relocalization candidates (STELLA_WIFI_RELOC=1)
Runs are queued as original, off, filter, original, off, filter, ... with at most --parallel at a time. Each run
writes its own folder under <out_dir>; baseline outputs, raw data, derived inputs and both builds are hash-checked
before and after. Resumable: runs whose folder already has repeat_done.json are skipped.

usage: python3 repeat_runner.py <session_name> <manifest.json> <wifi_data.json> <out_dir> --repeats 30 --parallel 24
       [--conditions off,filter] [--loop-config stress_S2.yaml] [--load-map other_session/map.msg]
--load-map: every run first loads that map (multi-session: e.g. a 5F map, then this 6F session); the WiFi data must
then hold both sessions' frames (merge_wifi_data.py), since the gate looks up the loaded keyframes' timestamps too.
"""
import argparse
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
GATE = ROOT / 'output/integrated_wifi'
GATE2 = ROOT / 'output/integrated_wifi_v2'
GATE3 = ROOT / 'output/integrated_wifi_v3'
HEADER = ('query_kf_id,query_timestamp_s,query_host_utc_ns,cand_kf_id,cand_timestamp_s,cand_host_utc_ns,mode,'
          'decision,reason,effective_admit,common_bssids,mae_db,decision_us\n')


def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('session')
    ap.add_argument('manifest', type=Path)
    ap.add_argument('wifi_data', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--repeats', type=int, default=30)
    ap.add_argument('--parallel', type=int, default=24)
    ap.add_argument('--conditions', default='original,off,filter')
    ap.add_argument('--loop-config', type=Path, default=None,
                    help='YAML snippet with a LoopDetector: section appended to every run\'s camera.yaml '
                         '(stress test with loosened verification thresholds); default = stella defaults')
    ap.add_argument('--load-map', type=Path, default=None)
    a = ap.parse_args()
    loop_cfg = a.loop_config.read_text() if a.loop_config else ''
    if loop_cfg and not loop_cfg.lstrip().startswith('LoopDetector:'):
        raise RuntimeError('--loop-config must contain a top-level LoopDetector: section')
    raw = Path('/root/autodl-tmp/raw') / a.session
    base = ROOT / 'output' / (a.session + '_V_RGBD_rectified_paced_run01')
    built = json.loads((GATE / 'build_success.json').read_text())
    runners = {'original': TOOL / 'bin/run_session', 'gate': GATE / 'runner-build/run_session'}
    if sha(runners['original']) != json.loads((base / 'run.json').read_text())['runner_sha256']:
        raise RuntimeError('toolchain runner differs from the baseline run')
    if sha(runners['gate']) != built['runner_sha256'] or sha(GATE / 'install/lib/libstella_vslam.so') != built['library_sha256']:
        raise RuntimeError('WiFi build changed since build_success.json')
    protected = {str(p): sha(p) for p in [base / 'loop_candidates.csv', base / 'map.msg', base / 'summary.json',
                                         runners['original'], TOOL / 'lib/libstella_vslam.so', runners['gate'],
                                         GATE / 'install/lib/libstella_vslam.so', a.wifi_data]
                                        + ([a.load_map] if a.load_map else [])}
    built2 = None
    if 'filter_v2' in a.conditions.split(','):
        built2 = json.loads((GATE2 / 'build_success.json').read_text())
        runners['gate2'] = GATE2 / 'runner-build/run_session'
        if sha(runners['gate2']) != built2['runner_sha256'] or                 sha(GATE2 / 'install/lib/libstella_vslam.so') != built2['library_sha256']:
            raise RuntimeError('v2 WiFi build changed since build_success.json')
        protected.update({str(p): sha(p) for p in [runners['gate2'], GATE2 / 'install/lib/libstella_vslam.so']})
    built3 = None
    if 'filter_v3' in a.conditions.split(','):
        built3 = json.loads((GATE3 / 'build_success.json').read_text())
        runners['gate3'] = GATE3 / 'runner-build/run_session'
        if sha(runners['gate3']) != built3['runner_sha256'] or                 sha(GATE3 / 'install/lib/libstella_vslam.so') != built3['library_sha256']:
            raise RuntimeError('v3 WiFi build changed since build_success.json')
        protected.update({str(p): sha(p) for p in [runners['gate3'], GATE3 / 'install/lib/libstella_vslam.so']})
    a.out.mkdir(exist_ok=True)
    verify(raw, a.manifest)
    derived = base / 'rectified_camera'
    derived_before = inventory(derived)
    conds = a.conditions.split(',')
    queue = [(c, i) for i in range(1, a.repeats + 1) for c in conds]
    (a.out / 'plan.json').write_text(json.dumps(dict(session=a.session, conditions=conds, repeats=a.repeats,
                                                     parallel=a.parallel, gate_build=built, gate_v2_build=built2, gate_v3_build=built3,
                                                     loop_config=loop_cfg,
                                                     load_map=str(a.load_map) if a.load_map else None),
                                                indent=2))
    running, results = {}, []

    def start(cond, i):
        out = a.out / f'{cond}_run{i:02d}'
        if (out / 'repeat_done.json').exists():
            return
        if out.exists():
            shutil.rmtree(out)                    # incomplete earlier attempt of this experiment only
        out.mkdir()
        shutil.copy2(base / 'camera.yaml', out / 'camera.yaml')
        if loop_cfg:
            with (out / 'camera.yaml').open('a') as f:
                f.write('\n# stress test: loosened loop verification (repeat_runner --loop-config)\n' + loop_cfg + '\n')
        env = os.environ.copy()
        for k in ('STELLA_WIFI_MODE', 'STELLA_WIFI_DATA', 'STELLA_WIFI_AUDIT', 'STELLA_LOOP_TIMING', 'STELLA_WIFI_DISJOINT',
                  'STELLA_WIFI_RELOC'):
            env.pop(k, None)
        if cond == 'original':
            runner = runners['original']
            env['LD_LIBRARY_PATH'] = str(TOOL / 'lib')
        elif cond == 'filter_v2':
            runner = runners['gate2']
            env['LD_LIBRARY_PATH'] = str(GATE2 / 'install/lib') + ':' + str(TOOL / 'lib')
            (out / 'wifi_gate.csv').write_text(HEADER)
            env.update(STELLA_WIFI_MODE='filter', STELLA_WIFI_DISJOINT='1', STELLA_WIFI_DATA=str(a.wifi_data),
                       STELLA_WIFI_AUDIT=str(out / 'wifi_gate.csv'))
        elif cond == 'filter_v3':
            runner = runners['gate3']
            env['LD_LIBRARY_PATH'] = str(GATE3 / 'install/lib') + ':' + str(TOOL / 'lib')
            (out / 'wifi_gate.csv').write_text(HEADER)
            env.update(STELLA_WIFI_MODE='filter', STELLA_WIFI_DISJOINT='1', STELLA_WIFI_RELOC='1',
                       STELLA_WIFI_DATA=str(a.wifi_data), STELLA_WIFI_AUDIT=str(out / 'wifi_gate.csv'))
        else:
            runner = runners['gate']
            env['LD_LIBRARY_PATH'] = str(GATE / 'install/lib') + ':' + str(TOOL / 'lib')
            (out / 'wifi_gate.csv').write_text(HEADER)
            env.update(STELLA_WIFI_MODE=cond, STELLA_WIFI_DATA=str(a.wifi_data), STELLA_WIFI_AUDIT=str(out / 'wifi_gate.csv'))
        cmd = [str(runner), '--session', str(raw), '--config', str(out / 'camera.yaml'),
               '--vocab', str(ROOT / 'output/toolchain/vocab/orb_vocab.fbow'), '--output', str(out),
               '--image-root', str(derived), '--mask', str(derived / 'mask.png'), '--drain-timeout', '600', '--replay-rate', '1']
        if a.load_map:
            cmd += ['--load-map', str(a.load_map)]
        (out / 'run.json').write_text(json.dumps(dict(command=cmd, condition=cond, runner_sha256=sha(runner)), indent=2))
        log = (out / 'run.log').open('w')
        p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        running[p.pid] = (cond, i, out, time.perf_counter(), log, p)
        print('START', out.name, flush=True)

    while queue or running:
        while queue and len(running) < a.parallel:
            start(*queue.pop(0))
        if not running:
            continue
        # Keep the Popen objects and poll them. Waiting on bare pids (os.wait4) fails with ChildProcessError: a
        # Popen object that is dropped while its child still runs is reaped later by subprocess's own cleanup,
        # which postprocess()'s subprocess.run() triggers. Popen.poll() handles that case.
        pid = None
        while pid is None:
            pid = next((k for k, v in running.items() if v[5].poll() is not None), None)
            if pid is None:
                time.sleep(2)
        cond, i, out, t0, log, proc = running.pop(pid)
        log.close()
        code = proc.returncode
        print('DONE', out.name, 'exit', code, f'{time.perf_counter() - t0:.0f} s', flush=True)
        if code:
            print('FAILED', out.name, flush=True)
            continue
        postprocess(out)
        results.append(dict(run=out.name, condition=cond, wall_s=time.perf_counter() - t0))
        (out / 'repeat_done.json').write_text(json.dumps(results[-1], indent=2))
    verify(raw, a.manifest)
    if inventory(derived) != derived_before:
        raise RuntimeError('Shared derived image inputs changed')
    for p, h in protected.items():
        if sha(p) != h:
            raise RuntimeError('Protected file changed: ' + p)
    (a.out / 'process_results.json').write_text(json.dumps(results, indent=2))
    print('REPEATS OK', flush=True)


if __name__ == '__main__':
    main()
