"""Summarize loop-stage CPU/wall timing of the timed off/filter repeats (read-only).

detect = loop_detector->detect_loop_candidates() (BoW query + continuity + WiFi gate in filter mode)
validate = loop_detector->validate_candidates() (geometric verification / Sim3; only runs when detect found
candidates). Times are per-thread CPU of the global-optimization thread and wall time of the same calls.

usage: python3 analyze_timing.py <timing_trials_dir> <out_report.md>
"""
import csv
import json
import statistics as st
import sys
from pathlib import Path


def rows(p):
    with open(p, newline='') as f:
        return list(csv.DictReader(f))


def fsum(rs, k):
    return sum(float(r[k]) for r in rs if r[k])


def ms(v):
    return f'{st.mean(v):.1f} ± {st.stdev(v):.1f}' if len(v) > 1 else f'{v[0]:.1f}'


def main():
    d, report = Path(sys.argv[1]), Path(sys.argv[2])
    proc = json.loads((d / 'process_cpu.json').read_text())['results']
    per = {}
    for name in sorted(proc):
        t = rows(d / name / 'loop_timing.csv')
        lc = rows(d / name / 'loop_candidates.csv')
        gate = rows(d / name / 'wifi_gate.csv')
        v = [r for r in t if r['detected'] == '1']
        per[name] = dict(
            mode=proc[name]['mode'],
            detect_calls=len(t), validate_calls=len(v),
            geo_attempts=sum(r['passed_continuity'] == '1' and r['stage_rejected'] != 'wifi_gate' for r in lc),
            accepted=sum(r['accepted_loop'] == '1' for r in lc),
            detect_cpu_ms=fsum(t, 'detect_cpu_us') / 1e3, detect_wall_ms=fsum(t, 'detect_wall_us') / 1e3,
            validate_cpu_ms=fsum(v, 'validate_cpu_us') / 1e3, validate_wall_ms=fsum(v, 'validate_wall_us') / 1e3,
            validate_cpu_per_call_ms=fsum(v, 'validate_cpu_us') / 1e3 / max(len(v), 1),
            gate_ms=fsum(gate, 'decision_us') / 1e3, gate_calls=len(gate),
            process_cpu_s=proc[name]['user_cpu_s'] + proc[name]['sys_cpu_s'], wall_s=proc[name]['wall_s'])
    (d / 'timing_summary.json').write_text(json.dumps(per, indent=2))
    keys = [('detect_calls', 'detect calls (keyframes queried)'), ('validate_calls', 'validate calls'),
            ('geo_attempts', 'candidates sent to geometry'), ('accepted', 'accepted loops'),
            ('validate_cpu_ms', 'validate (geometry) CPU, ms'), ('validate_wall_ms', 'validate (geometry) wall, ms'),
            ('validate_cpu_per_call_ms', 'geometry CPU per validate call, ms'),
            ('detect_cpu_ms', 'detect (BoW+continuity+gate) CPU, ms'), ('gate_ms', 'WiFi gate decision time, ms'),
            ('process_cpu_s', 'whole-process CPU (user+sys), s'), ('wall_s', 'process wall, s')]
    modes = {m: [p for p in per.values() if p['mode'] == m] for m in ('off', 'filter')}
    out = ['# Compute cost of the integrated WiFi gate (timed repeats)', '',
           f'{len(modes["off"])} off + {len(modes["filter"])} filter runs, run in parallel on one 80-core server, '
           'paced replay (rate 1). Values: mean ± sd across repeats.', '',
           '| metric | off | filter | filter − off |', '|---|---|---|---|']
    for k, label in keys:
        a = [p[k] for p in modes['off']]
        b = [p[k] for p in modes['filter']]
        out.append(f'| {label} | {ms(a)} | {ms(b)} | {st.mean(b) - st.mean(a):+.1f} |')
    out += ['', '## Per run', '| run | geo attempts | validate CPU ms | detect CPU ms | gate ms | process CPU s | accepted |',
            '|---|---|---|---|---|---|---|']
    for n, p in per.items():
        out.append(f'| {n} | {p["geo_attempts"]} | {p["validate_cpu_ms"]:.1f} | {p["detect_cpu_ms"]:.1f} | '
                   f'{p["gate_ms"]:.2f} | {p["process_cpu_s"]:.1f} | {p["accepted"]} |')
    report.write_text('\n'.join(out) + '\n', encoding='utf-8')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
