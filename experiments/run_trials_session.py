"""Session-parameterized version of experiments/integrated_wifi/run_trials.py.

Uses the already built, isolated WiFi-gate library and runner (output/integrated_wifi, verified by
build_success.json hashes) - nothing is rebuilt and the baseline library/runner are not touched.
Runs one complete V control (STELLA_WIFI_MODE=off) and one V+WiFi filter run on the same derived
(rectified) inputs as the session's V baseline, with the same integrity checks as the original script.

usage: python3 run_trials_session.py <session_name> <manifest.json> <out_dir>
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path('/root/autodl-tmp/visual_baseline')
sys.path.insert(0, str(ROOT / 'scripts'))
from process_session import postprocess           # noqa: E402
from self_check import check, rows                 # noqa: E402
from make_upload_manifest import verify, inventory  # noqa: E402
from audit_entry_wifi import load_scans            # noqa: E402
from shadow_wifi_gate import fingerprint, decision  # noqa: E402

BUILD = ROOT / 'output/integrated_wifi'
HEADER = ('query_kf_id,query_timestamp_s,query_host_utc_ns,cand_kf_id,cand_timestamp_s,cand_host_utc_ns,mode,'
          'decision,reason,effective_admit,common_bssids,mae_db,decision_us\n')


def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def jwrite(p, data):
    with p.open('x') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def main():
    name, manifest, out_root = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    raw = Path('/root/autodl-tmp/raw') / name
    base = ROOT / 'output' / (name + '_V_RGBD_rectified_paced_run01')
    data = out_root / 'wifi_data.json'
    status_path = out_root / 'trial_status.json'
    state = dict(status='verifying', session=name, runs=[], started_utc=time.time())

    def save():
        tmp = out_root / 'trial_status.tmp'
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(status_path)

    save()
    try:
        built = json.loads((BUILD / 'build_success.json').read_text())
        runner = BUILD / 'runner-build/run_session'
        if sha(runner) != built['runner_sha256'] or sha(BUILD / 'install/lib/libstella_vslam.so') != built['library_sha256']:
            raise RuntimeError('Isolated WiFi build changed since build_success.json')
        baseline_before = json.loads((BUILD / 'baseline_before.json').read_text())
        protected = {str(base / n): sha(base / n) for n in
                     ['loop_candidates.csv', 'frames.csv', 'keyframes.csv', 'map.msg', 'run.json', 'summary.json', 'camera.yaml']}

        def protect():
            for p, h in {**protected, **baseline_before}.items():
                if sha(p) != h:
                    raise RuntimeError('Baseline output/source/library changed: ' + p)

        verify(raw, manifest)
        derived = base / 'rectified_camera'
        derived_before = inventory(derived)
        jwrite(out_root / 'derived_inputs_manifest.json', dict(schema=1, files=derived_before))
        input_rows = rows(base / 'frames.csv')
        expected_times = {float(r['timestamp_s']): int(r['host_utc_ns']) for r in input_rows}
        scans, _ = load_scans(raw / 'wifi_scans.csv')
        scan_times = [s['read_utc_ns'] for s in scans]
        env = os.environ.copy()
        env['LD_LIBRARY_PATH'] = str(BUILD / 'install/lib') + ':' + str(ROOT / 'output/toolchain/install/lib')
        linkage = subprocess.check_output(['ldd', str(runner)], env=env, text=True)
        line = next(x for x in linkage.splitlines() if 'libstella_vslam.so' in x)
        if str(BUILD / 'install/lib/libstella_vslam.so') not in line:
            raise RuntimeError('Wrong stella library loaded: ' + line)
        (out_root / 'runtime_linkage.txt').write_text(linkage)
        test = subprocess.run([str(BUILD / 'runner-build/test_wifi_gate'), str(data)], env=env,
                              capture_output=True, text=True)
        (out_root / 'gate_test.log').write_text(test.stdout + test.stderr)
        if test.returncode:
            raise RuntimeError('C++ gate test failed: ' + test.stderr)
        print(test.stdout.strip(), flush=True)
        protect()
        state['status'] = 'running'
        save()
        for run_name, mode in [('V_control_off_run01', 'off'), ('VW_filter_run01', 'filter')]:
            out = out_root / 'trials' / run_name
            out.mkdir(parents=True, exist_ok=False)
            record = dict(name=run_name, mode=mode, status='running', output=str(out), started_utc=time.time())
            state['runs'].append(record)
            save()
            shutil.copy2(base / 'camera.yaml', out / 'camera.yaml')
            (out / 'wifi_gate.csv').write_text(HEADER)
            command = [str(runner), '--session', str(raw), '--config', str(out / 'camera.yaml'),
                       '--vocab', str(ROOT / 'output/toolchain/vocab/orb_vocab.fbow'), '--output', str(out),
                       '--image-root', str(derived), '--mask', str(derived / 'mask.png'),
                       '--drain-timeout', '600', '--replay-rate', '1']
            re = env.copy()
            re.update(STELLA_WIFI_MODE=mode, STELLA_WIFI_DATA=str(data), STELLA_WIFI_AUDIT=str(out / 'wifi_gate.csv'))
            jwrite(out / 'run.json', dict(command=command, mode=mode, library_sha256=built['library_sha256'],
                                          runner_sha256=built['runner_sha256'], wifi_data_sha256=sha(data),
                                          patch_sha256=built['patch_sha256'],
                                          thresholds='keep 6 dB / reject 12 dB / >=20 common BSSIDs / scan read age 3 s / '
                                                     'per-BSSID age 5 s; fixed before this session was recorded',
                                          experiment='one run per condition; native randomness/async unchanged'))
            print('START', run_name, flush=True)
            t0 = time.perf_counter()
            with (out / 'run.log').open('x') as log:
                p = subprocess.run(command, env=re, stdout=log, stderr=subprocess.STDOUT, timeout=3600)
            elapsed = time.perf_counter() - t0
            if p.returncode:
                raise RuntimeError(f'Runner exit={p.returncode}; see {out}/run.log')
            postprocess(out)
            report = check(out, require_success=False)
            actual = rows(out / 'frames.csv')
            if len(actual) != len(input_rows):
                raise RuntimeError('Frame count mismatch')
            for o, c in zip(input_rows, actual):
                if (o['host_utc_ns'], o['frame_filename'], o['timestamp_s']) != (c['host_utc_ns'], c['frame_filename'], c['timestamp_s']):
                    raise RuntimeError('Changed input frame/timestamp')
            native = rows(out / 'loop_candidates.csv')
            audit = rows(out / 'wifi_gate.csv')
            native_pairs = {(r['query_kf_id'], r['cand_kf_id']): r for r in native}
            if mode == 'off' and audit:
                raise RuntimeError('Off mode unexpectedly evaluated WiFi')
            sigs = {}
            for r in audit:
                q, c = int(r['query_host_utc_ns']), int(r['cand_host_utc_ns'])
                for ns in (q, c):
                    if ns not in sigs:
                        sigs[ns] = fingerprint(scans, scan_times, ns)
                d = decision(sigs[q], sigs[c])
                if (r['decision'], r['reason'], int(r['effective_admit'])) != (d['decision'], d['reason'], d['effective_admit']):
                    raise RuntimeError('Runtime C++ gate differs from Python reference')
                if expected_times[float(r['query_timestamp_s'])] != q or expected_times[float(r['cand_timestamp_s'])] != c:
                    raise RuntimeError('Gate exact UTC mapping mismatch')
                nr = native_pairs[(r['query_kf_id'], r['cand_kf_id'])]
                if nr['passed_continuity'] != '1':
                    raise RuntimeError('Gate applied before continuity')
                if d['decision'] == 'reject' and (nr['stage_rejected'] != 'wifi_gate' or nr['geo_verified'] != '0'
                                                  or nr['accepted_loop'] != '0'):
                    raise RuntimeError('Rejected candidate proceeded to geometry/acceptance')
            if mode != 'off' and len(audit) != sum(r['passed_continuity'] == '1' for r in native):
                raise RuntimeError('Not every hook candidate audited')
            protect()
            jwrite(out / 'summary.json', dict(**report, mode=mode, wifi_decisions=dict(Counter(r['decision'] for r in audit)),
                                              wifi_audit_rows=len(audit), runtime_python_cpp_parity_verified=True,
                                              exact_frame_inputs_verified=True, baseline_unchanged=True,
                                              runner_wall_s=elapsed, map_sha256=sha(out / 'map.msg')))
            record.update(status='success', exit_code=0, finished_utc=time.time())
            save()
            print('COMPLETE', run_name, json.dumps({k: report.get(k) for k in ('accepted_loops', 'loop_candidate_pairs')}),
                  dict(Counter(r['decision'] for r in audit)), flush=True)
        state['status'] = 'final_verification'
        save()
        verify(raw, manifest)
        if inventory(derived) != derived_before:
            raise RuntimeError('Shared derived image inputs changed')
        protect()
        state.update(status='success', finished_utc=time.time(), raw_and_derived_unchanged=True)
        save()
        print('TWO COMPLETE INTEGRATED RUNS VERIFIED', flush=True)
    except Exception as e:
        state.update(status='failed', error=str(e), finished_utc=time.time())
        save()
        raise


if __name__ == '__main__':
    main()
