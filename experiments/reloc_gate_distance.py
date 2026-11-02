"""Same-floor check of the v3 relocalization veto without needing a relocalization to happen (read-only).
The live session's pseudo-GT is aligned to the map session's pseudo-GT with a 2D rigid fit (x, z; no scale) on the
per-marker mean positions (same marker number = same physical spot). Every reloc_filter row of wifi_gate.csv then gets
the physical distance between the live frame and the candidate map keyframe; admitted vs rejected by distance.
usage: python3 reloc_gate_distance.py <map_pgt_dir> <live_pgt_dir> <wifi_gate.csv> <out.md> [<rows_out.csv>]"""
import bisect
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np


def markers(d):
    m = defaultdict(list)
    with open(Path(d) / 'marker_positions.csv') as f:
        for r in csv.DictReader(f):
            m[r['marker']].append((float(r['x']), float(r['z'])))
    return {k: np.mean(v, axis=0) for k, v in m.items()}


def tum(d):
    a = np.loadtxt(Path(d) / 'pseudo_gt.tum')
    return list(a[:, 0]), a[:, [1, 3]]


def pos(ts, xy, t, tol=0.1):
    i = bisect.bisect_left(ts, t)
    best = min((j for j in (i - 1, i) if 0 <= j < len(ts)), key=lambda j: abs(ts[j] - t))
    if abs(ts[best] - t) > tol:
        return None
    return xy[best]


mp, lp = markers(sys.argv[1]), markers(sys.argv[2])
common = sorted(set(mp) & set(lp))
A = np.array([lp[k] for k in common]); B = np.array([mp[k] for k in common])
ca, cb = A.mean(0), B.mean(0)
U, _, Vt = np.linalg.svd((A - ca).T @ (B - cb))
R = (U @ Vt).T
if np.linalg.det(R) < 0:
    Vt[-1] *= -1; R = (U @ Vt).T
t = cb - R @ ca
res = np.linalg.norm((A @ R.T + t) - B, axis=1)

mts, mxy = tum(sys.argv[1]); lts, lxy = tum(sys.argv[2])
bins = [(0, 2), (2, 5), (5, 1e9)]
cnt = defaultdict(int); reasons = defaultdict(int); nopos = 0; out_rows = []
with open(sys.argv[3]) as f:
    for r in csv.DictReader(f):
        if r['mode'] != 'reloc_filter':
            continue
        q = pos(lts, lxy, float(r['query_timestamp_s'])); c = pos(mts, mxy, float(r['cand_timestamp_s']))
        if q is None or c is None:
            nopos += 1; continue
        d = np.linalg.norm(R @ q + t - c)
        b = next(i for i, (lo, hi) in enumerate(bins) if lo <= d < hi)
        adm = r['effective_admit'] == '1'
        cnt[(b, adm)] += 1
        out_rows.append((f'{d:.3f}', int(adm), r['reason'], r['common_bssids'], r['mae_db']))
        if not adm:
            reasons[(b, r['reason'])] += 1

L = [f'# Relocalization veto vs physical distance', '', f'map pGT `{sys.argv[1]}`, live pGT `{sys.argv[2]}`, gate `{sys.argv[3]}`', '',
     f'Alignment on {len(common)} markers: residual mean {res.mean():.2f} m, max {res.max():.2f} m. Rows without pose: {nopos}.', '',
     '| distance | admitted | rejected | rejected share |', '|---|---|---|---|']
for i, (lo, hi) in enumerate(bins):
    a, rj = cnt[(i, True)], cnt[(i, False)]
    L.append(f"| {lo}-{hi if hi < 1e9 else 'inf'} m | {a} | {rj} | {rj / max(a + rj, 1):.1%} |")
L += ['', '| distance bin | reject reason | count |', '|---|---|---|']
for (b, why), n in sorted(reasons.items()):
    L.append(f'| {bins[b][0]}-{bins[b][1] if bins[b][1] < 1e9 else "inf"} m | {why} | {n} |')
Path(sys.argv[4]).write_text('\n'.join(L) + '\n')
if len(sys.argv) > 5:
    with open(sys.argv[5], 'x', newline='') as f:
        w = csv.writer(f)
        w.writerow(['distance_m', 'admit', 'reason', 'common_bssids', 'mae_db'])
        w.writerows(out_rows)
print('\n'.join(L))
