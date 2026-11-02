"""Compare V control (off) and V+WiFi filter runs with route-marker labels (read-only).

usage: python3 compare_trials.py <raw_session> <scene_annotated.json> <trials_dir> <out_report.md>
"""
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

WINDOW = 3.0


def rows(p):
    with open(p, newline='') as f:
        return list(csv.DictReader(f))


def main():
    raw, scene_p, trials, report = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    scene = json.loads(scene_p.read_text(encoding='utf-8'))
    ids = [m['id'] for m in scene['markers']]
    twins = {frozenset(p) for p in scene.get('twins', [])}
    adjacent = {frozenset((ids[i], ids[(i + 1) % len(ids)])) for i in range(len(ids))}
    ev = rows(raw / 'session_events.csv')
    undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
    presses = [(e['marker_id'], int(e['host_utc_ns']) / 1e9) for e in ev
               if e['event_type'] == 'MARKER' and e['event_id'] not in undone]

    def at(t):
        b = min(presses, key=lambda x: abs(x[1] - t))
        return b[0] if abs(b[1] - t) <= WINDOW else None

    def label(tq, tc):
        a, b = at(tq), at(tc)
        if not a or not b:
            return 'unlabeled'
        if a == b:
            return 'positive'
        p = frozenset((a, b))
        return 'neg_twin' if p in twins else ('neg_adjacent' if p in adjacent else 'neg_other')

    out = ['# V control vs V+WiFi filter (integrated in stella_vslam, gate after continuity, before geometry)',
           'labels: both keyframes within %.0f s of presses of the same marker = positive; different markers = negative '
           '(twin / adjacent / other); otherwise unlabeled' % WINDOW, '']
    runs = {}
    for name in ('V_control_off_run01', 'VW_filter_run01'):
        d = trials / name
        s = json.loads((d / 'summary.json').read_text())
        lc = rows(d / 'loop_candidates.csv')
        geo_attempts = [r for r in lc if r['passed_continuity'] == '1' and r['stage_rejected'] != 'wifi_gate']
        acc = [r for r in lc if r['accepted_loop'] == '1']
        kf = [list(map(float, l.split())) for l in (d / 'keyframe_trajectory.tum').read_text().split('\n') if l.strip()]
        runs[name] = dict(s=s, lc=lc, geo=geo_attempts, acc=acc, kf=kf)
        out.append(f'## {name}')
        out.append(f'- tracking: {s.get("tracking_states")}, keyframes {s.get("keyframes_total")}, candidate pairs {s.get("loop_candidate_pairs")}')
        out.append(f'- candidates passing continuity: {sum(r["passed_continuity"] == "1" for r in lc)}; '
                   f'sent to geometric verification: {len(geo_attempts)}; geo verified: {sum(r["geo_verified"] == "1" for r in lc)}')
        out.append('- accepted loops: ' + (', '.join(
            f'KF{r["query_kf_id"]}->KF{r["cand_kf_id"]} [{label(float(r["query_timestamp_s"]), float(r["cand_timestamp_s"]))}]'
            for r in acc) or 'none'))
        geo_lab = Counter(label(float(r['query_timestamp_s']), float(r['cand_timestamp_s'])) for r in geo_attempts)
        out.append(f'- geometric verification attempts by label: {dict(geo_lab)}')
        out.append(f'- stages: {dict(Counter(r["stage_rejected"] for r in lc))}')
        out.append(f'- runner wall time: {s.get("runner_wall_s", float("nan")):.1f} s; WiFi decisions: {s.get("wifi_decisions")}')
        if kf:
            first, last = kf[0][1:4], kf[-1][1:4]
            out.append(f'- first-to-last keyframe distance: {math.dist(first, last):.2f} m')
        out.append('')
    gate = rows(trials / 'VW_filter_run01' / 'wifi_gate.csv')
    tab = defaultdict(Counter)
    for r in gate:
        tab[label(float(r['query_timestamp_s']), float(r['cand_timestamp_s']))][r['decision']] += 1
    out.append('## WiFi gate decisions by marker label (filter run)')
    out.append('| label | retain | insufficient (admitted) | reject | total |')
    out.append('|---|---|---|---|---|')
    for lab in ('positive', 'neg_twin', 'neg_other', 'neg_adjacent', 'unlabeled'):
        c = tab.get(lab, Counter())
        out.append(f'| {lab} | {c["retain"]} | {c["insufficient"]} | {c["reject"]} | {sum(c.values())} |')
    us = [float(r['decision_us']) for r in gate if r['decision_us']]
    if us:
        us.sort()
        out.append(f'\ngate decision time: median {us[len(us) // 2]:.1f} us, max {us[-1]:.1f} us over {len(us)} calls')
    a, b = runs['V_control_off_run01'], runs['VW_filter_run01']
    if a['kf'] and b['kf']:
        out.append(f'\nfinal keyframe position difference off vs filter: {math.dist(a["kf"][-1][1:4], b["kf"][-1][1:4]):.2f} m '
                   f'(no ground truth; indicates whether the trajectories diverged)')
    out.append(f'geometric verification attempts: off {len(a["geo"])} -> filter {len(b["geo"])} '
               f'({100 * (1 - len(b["geo"]) / len(a["geo"])) if a["geo"] else 0:.0f}% fewer)')
    report.write_text('\n'.join(out) + '\n', encoding='utf-8')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
