"""Accepted-loop outcomes over repeated off/filter runs of one session (read-only).

For every run in <repeats_dir> (V_control_off_runNN / VW_filter_runNN), each accepted loop (query, candidate) is
judged with three independent cues:
  - reference distance: positions of the two timestamps in a reference trajectory from a run with a clean, closed
    map (argument), not from the run itself (a false loop pulls its own trajectory together);
  - WiFi MAE of the two frames' fingerprints (shadow_wifi_gate, same as the gate);
  - marker label (same / different marker within 3 s of presses).
A loop is FALSE if reference distance > 5 m, TRUE if < 2 m, otherwise unclear.
Map corruption per run: max and median same-marker horizontal spread at marker presses (run's own trajectory).

usage: python3 analyze_repeats.py <raw_session> <repeats_dir> <reference_frame_trajectory.tum> <scene.json> <out.md>
"""
import csv
import itertools
import json
import math
import statistics as st
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, '/root/autodl-tmp/visual_baseline/scripts')
from audit_entry_wifi import load_scans            # noqa: E402
from shadow_wifi_gate import decision, fingerprint  # noqa: E402


def rows(p):
    with open(p, newline='') as f:
        return list(csv.DictReader(f))


def load_tum(p):
    t, xyz = [], []
    for line in Path(p).read_text().split('\n'):
        if line.strip():
            v = list(map(float, line.split()))
            t.append(v[0])
            xyz.append(v[1:4])
    return t, xyz


def at(traj, ts):
    t, xyz = traj
    i = bisect_left(t, ts)
    j = min((k for k in (i - 1, i) if 0 <= k < len(t)), key=lambda k: abs(t[k] - ts))
    return xyz[j] if abs(t[j] - ts) < 0.1 else None


def fisher(a1, n1, a2, n2):
    """Two-sided Fisher exact p for a 2x2 table [[a1, n1-a1], [a2, n2-a2]]."""
    k, n = a1 + a2, n1 + n2

    def pmf(x):
        return math.comb(n1, x) * math.comb(n2, k - x) / math.comb(n, k)
    p0 = pmf(a1)
    return min(1.0, sum(pmf(x) for x in range(max(0, k - n2), min(k, n1) + 1) if pmf(x) <= p0 * (1 + 1e-9)))


def main():
    raw, rep, ref_p, scene_p, out_p = map(Path, sys.argv[1:6])
    scans, _ = load_scans(raw / 'wifi_scans.csv')
    times = [s['read_utc_ns'] for s in scans]
    ref = load_tum(ref_p)
    scene = json.loads(scene_p.read_text(encoding='utf-8'))
    ids = [m['id'] for m in scene['markers']]
    twins = {frozenset(p) for p in scene.get('twins', [])}
    ev = rows(raw / 'session_events.csv')
    undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
    presses = [(e['marker_id'], int(e['loop']), int(e['host_utc_ns']) / 1e9) for e in ev
               if e['event_type'] == 'MARKER' and e['event_id'] not in undone]

    def marker(ts):
        b = min(presses, key=lambda x: abs(x[2] - ts))
        return b[0] if abs(b[2] - ts) <= 3.0 else None

    runs = sorted(d for d in rep.iterdir() if d.is_dir() and (d / 'loop_candidates.csv').exists())
    out = ['# Accepted loops over repeated runs', '', f'session: {raw.name}; reference trajectory: {ref_p}', '',
           'FALSE = reference distance > 5 m; TRUE = < 2 m. WiFi MAE >= 12 dB is what the gate rejects.', '',
           '| run | mode | tracking lost frames | accepted | true | false | unclear | false loops (q->c: ref dist, MAE, markers) | '
           'max / median same-marker spread (m) |', '|---|---|---|---|---|---|---|---|---|']
    per_mode = defaultdict(list)
    for d in runs:
        rj = json.loads((d / 'run.json').read_text()) if (d / 'run.json').exists() else {}
        mode = rj.get('condition') or rj.get('mode') or ('original' if 'original' in d.name else
                                                       'off' if 'off' in d.name else 'filter')
        frames = {float(r['timestamp_s']): int(r['host_utc_ns']) for r in rows(d / 'frames.csv')}
        lost = sum(r.get('tracking_state', 'Tracking') != 'Tracking' for r in rows(d / 'frames.csv'))
        acc = [r for r in rows(d / 'loop_candidates.csv') if r['accepted_loop'] == '1']
        verdicts, false_desc = Counter(), []
        for r in acc:
            tq, tc = float(r['query_timestamp_s']), float(r['cand_timestamp_s'])
            pq, pc = at(ref, tq), at(ref, tc)
            dist = math.dist(pq, pc) if pq and pc else float('nan')
            dd = decision(fingerprint(scans, times, frames[tq]), fingerprint(scans, times, frames[tc]))
            v = 'false' if dist > 5 else ('true' if dist < 2 else 'unclear')
            verdicts[v] += 1
            if v != 'true':
                false_desc.append(f'{v}: KF{r["query_kf_id"]}->KF{r["cand_kf_id"]} {dist:.1f} m, '
                                  f'{dd["common_rssi_mae_db"] if dd["common_rssi_mae_db"] is None else round(dd["common_rssi_mae_db"], 1)} dB, '
                                  f'{marker(tq)}/{marker(tc)}')
        own = load_tum(d / 'frame_trajectory.tum')
        spread = []
        by_m = defaultdict(list)
        for m, lp, ts in presses:
            p = at(own, ts)
            if p:
                by_m[m].append((p[0], p[2]))
        for m, ps in by_m.items():
            spread += [math.dist(a, b) for a, b in itertools.combinations(ps, 2)]
        mx, md = (max(spread), st.median(spread)) if spread else (float('nan'), float('nan'))
        per_mode[mode].append(dict(acc=len(acc), false=verdicts['false'], unclear=verdicts['unclear'], max=mx, med=md, lost=lost))
        out.append(f'| {d.name} | {mode} | {lost} | {len(acc)} | {verdicts["true"]} | {verdicts["false"]} | {verdicts["unclear"]} | '
                   f'{"; ".join(false_desc) or "-"} | {mx:.2f} / {md:.2f} |')
    out += ['', '## Per mode', '', '| mode | runs | runs with >= 1 false loop | false loops total | accepted loops (mean) | '
            'runs with tracking loss | max same-marker spread, median over runs (m) | worst run (m) |', '|---|---|---|---|---|---|---|---|']
    for mode in sorted(per_mode):
        L = per_mode[mode]
        out.append(f'| {mode} | {len(L)} | {sum(x["false"] > 0 for x in L)} | {sum(x["false"] for x in L)} | '
                   f'{st.mean(x["acc"] for x in L):.1f} | {sum(x["lost"] > 0 for x in L)} | '
                   f'{st.median(x["max"] for x in L):.2f} | {max(x["max"] for x in L):.2f} |')
    out += ['', '## Pairwise Fisher exact test (runs with >= 1 false loop), two-sided', '']
    for m1, m2 in itertools.combinations(sorted(per_mode), 2):
        a1 = sum(x['false'] > 0 for x in per_mode[m1]); n1 = len(per_mode[m1])
        a2 = sum(x['false'] > 0 for x in per_mode[m2]); n2 = len(per_mode[m2])
        out.append(f'- {m1} {a1}/{n1} vs {m2} {a2}/{n2}: p = {fisher(a1, n1, a2, n2):.3f}')
    out_p.write_text('\n'.join(out) + '\n', encoding='utf-8')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
