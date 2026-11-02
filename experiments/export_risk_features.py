"""Export the per-candidate feature table for method A (calibrated risk + conformal rejection). Read-only.

One row per BoW loop candidate (query q, candidate c) of a V run, after the time exclusion t_q - t_c >= 30 s.
Features follow METHOD_SPEC.md A3 without the radio-map update (U0: the candidate's entry is its own scan,
so mu_c = r_c and var_c = v0, and log_mapconf is constant and omitted).

Labels:
  proxy_label   from the run's own keyframe trajectory: +1 if distance < POS_M and heading difference < POS_DEG,
                -1 if distance > NEG_M, 0 (ignore) otherwise. This is a SLAM-derived proxy, not ground truth.
  marker_label  from digit-key presses (same marker within 3 s = +1, different markers = -1, else 0);
                marker_kind = positive / neg_twin / neg_adjacent / neg_other / unlabeled.

usage: python3 export_risk_features.py <raw_session> <v_output_dir> <scene_annotated.json> <out.csv>
"""
import csv
import json
import math
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, '/root/autodl-tmp/visual_baseline/scripts')
from audit_entry_wifi import load_scans            # noqa: E402
from shadow_wifi_gate import fingerprint           # noqa: E402

MIN_GAP_S = 30.0
POS_M, POS_DEG, NEG_M = 2.0, 45.0, 5.0
SIGMA0, V0 = 2.0, 16.0
MARKER_WINDOW_S = 3.0


def rows(p):
    with open(p, newline='') as f:
        return list(csv.DictReader(f))


def forward(qx, qy, qz, qw):
    # third column of the rotation matrix = camera z axis (viewing direction) in the world frame
    return (2 * (qx * qz + qw * qy), 2 * (qy * qz - qw * qx), 1 - 2 * (qx * qx + qy * qy))


def main():
    raw, vout, scene_p, out = map(Path, sys.argv[1:5])
    scans, _ = load_scans(raw / 'wifi_scans.csv')
    times = [s['read_utc_ns'] for s in scans]
    frames = {float(r['timestamp_s']): int(r['host_utc_ns']) for r in rows(vout / 'frames.csv')}
    traj = {}
    for line in (vout / 'frame_trajectory.tum').read_text().split('\n'):
        if line.strip():
            t, x, y, z, qx, qy, qz, qw = map(float, line.split())
            traj[t] = ((x, y, z), forward(qx, qy, qz, qw))
    tkeys = sorted(traj)

    def pose(t):
        i = min(max(bisect_left(tkeys, t), 0), len(tkeys) - 1)
        j = min((i, max(i - 1, 0)), key=lambda k: abs(tkeys[k] - t))
        if abs(tkeys[j] - t) > 0.1:
            return None
        return traj[tkeys[j]]

    scene = json.loads(scene_p.read_text(encoding='utf-8'))
    ids = [m['id'] for m in scene['markers']]
    twins = {frozenset(p) for p in scene.get('twins', [])}
    adjacent = {frozenset((ids[i], ids[(i + 1) % len(ids)])) for i in range(len(ids))}
    ev = rows(raw / 'session_events.csv')
    undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
    presses = [(e['marker_id'], int(e['host_utc_ns']) / 1e9) for e in ev
               if e['event_type'] == 'MARKER' and e['event_id'] not in undone]

    def marker_at(ns):
        b = min(presses, key=lambda x: abs(x[1] - ns / 1e9))
        return b[0] if abs(b[1] - ns / 1e9) <= MARKER_WINDOW_S else None

    fp_cache = {}

    def fp(ns):
        if ns not in fp_cache:
            fp_cache[ns] = fingerprint(scans, times, ns)
        return fp_cache[ns]

    lc = rows(vout / 'loop_candidates.csv')
    pools = defaultdict(list)
    for r in lc:
        if float(r['query_timestamp_s']) - float(r['cand_timestamp_s']) >= MIN_GAP_S:
            pools[r['query_kf_id']].append(r)
    cols = ['session', 'q_kf_id', 'c_kf_id', 't_q', 't_c', 'bow_score', 'visual_rank', 'pool_size', 'comparable',
            's_v_norm', 'rank_v_norm', 'd_mae', 'd_z', 'jaccard', 'kappa', 'log_ncommon', 'age_q', 'age_c', 'n_common',
            'passed_continuity', 'geo_verified', 'accepted_loop', 'stage_rejected',
            'proxy_label', 'proxy_dist_m', 'proxy_yaw_deg', 'marker_label', 'marker_kind']
    n = 0
    with out.open('x', newline='') as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for q, pool in pools.items():
            smax = max(float(r['bow_score']) for r in pool)
            for r in pool:
                tq, tc = float(r['query_timestamp_s']), float(r['cand_timestamp_s'])
                nq, nc = frames[tq], frames[tc]
                a, b = fp(nq), fp(nc)
                common = a['rssi'].keys() & b['rssi'].keys()
                comparable = a['available'] and b['available'] and len(common) >= 3
                row = dict(session=raw.name, q_kf_id=q, c_kf_id=r['cand_kf_id'], t_q=tq, t_c=tc, bow_score=r['bow_score'],
                           visual_rank=r['bow_rank'], pool_size=len(pool), comparable=int(comparable),
                           s_v_norm=float(r['bow_score']) / smax if smax > 0 else 0,
                           rank_v_norm=int(r['bow_rank']) / len(pool), n_common=len(common),
                           passed_continuity=r['passed_continuity'], geo_verified=r['geo_verified'],
                           accepted_loop=r['accepted_loop'], stage_rejected=r['stage_rejected'])
                if comparable:
                    d = [abs(a['rssi'][k] - b['rssi'][k]) for k in common]
                    union = a['rssi'].keys() | b['rssi'].keys()
                    row.update(d_mae=sum(d) / len(d), d_z=sum(x / math.sqrt(V0 + SIGMA0 ** 2) for x in d) / len(d),
                               jaccard=len(common) / len(union), kappa=len(common) / min(len(a['rssi']), len(b['rssi'])),
                               log_ncommon=math.log(len(common)), age_q=a['read_age_s'], age_c=b['read_age_s'])
                pq, pc = pose(tq), pose(tc)
                if pq and pc:
                    dist = math.dist(pq[0], pc[0])
                    cosang = sum(x * y for x, y in zip(pq[1], pc[1])) / (math.hypot(*pq[1]) * math.hypot(*pc[1]))
                    yaw = math.degrees(math.acos(max(-1.0, min(1.0, cosang))))
                    row.update(proxy_dist_m=round(dist, 3), proxy_yaw_deg=round(yaw, 1),
                               proxy_label=1 if dist < POS_M and yaw < POS_DEG else (-1 if dist > NEG_M else 0))
                else:
                    row.update(proxy_label=0)
                ma, mb = marker_at(nq), marker_at(nc)
                if not ma or not mb:
                    row.update(marker_label=0, marker_kind='unlabeled')
                elif ma == mb:
                    row.update(marker_label=1, marker_kind='positive')
                else:
                    p = frozenset((ma, mb))
                    row.update(marker_label=-1, marker_kind='neg_twin' if p in twins else
                               ('neg_adjacent' if p in adjacent else 'neg_other'))
                w.writerow(row)
                n += 1
    print('RISK FEATURES', n, 'rows', len(pools), 'queries ->', out, flush=True)


if __name__ == '__main__':
    main()
