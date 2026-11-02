"""Exp. 1 baselines on the geometrically verified pairs of cross_floor_exp1.py (read-only on all inputs).

For every pair with >= 20 PnP inliers labelled cross_floor (false) or same_marker (true):
  - G1 / G2: our gate (wifi_gate.h v1, and v2 with the disjoint-set rule);
  - COS: Hashemifar-style WiFi similarity, cosine of RSS vectors over the union of BSSIDs (value rssi + 100 dBm,
    missing = 0). COS-AP: the same after merging BSSIDs of one access point (same first 5 bytes, mean RSS),
    as Hashemifar et al. merge the BSSIDs of one AP. Swept over thresholds; a pair is rejected if cosine < t.
  - VIS: stricter visual verification, reject if PnP inliers < k (offline PnP, not stella's Sim(3) count).
Pairs whose scan is unavailable on either side are admitted by every WiFi rule.
usage: python3 exp1_baselines.py <exp1_config.json> <pairs.csv> <out.md>"""
import csv
import json
import math
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

OUT_ROOT = Path('/root/autodl-tmp/visual_baseline/output')
cfg = json.loads(Path(sys.argv[1]).read_text())
sig = {}
for c in cfg['sessions']:
    V = OUT_ROOT / f"{c['name']}_V_RGBD_rectified_paced_run01"
    with open(V / 'keyframes_final.csv') as f:
        kts = {int(r['kf_id']): float(r['timestamp_s']) for r in csv.DictReader(f)}
    wd = json.loads(Path(c['wifi_data']).read_text())
    fr = sorted(wd['frames'])
    wt = [x[0] for x in fr]
    for k, t in kts.items():
        i = bisect_left(wt, t)
        j = min((j for j in (i - 1, i) if 0 <= j < len(wt)), key=lambda j: abs(wt[j] - t))
        if abs(wt[j] - t) > 0.005:
            raise ValueError(f"{c['label']} KF{k}: no WiFi frame within 5 ms")
        sig[c['label'], k] = wd['signatures'][fr[j][2]]


def gate(a, b, disjoint):
    if not a['available'] or not b['available']:
        return True
    ra, rb = a['rssi'], b['rssi']
    com = [k for k in ra if k in rb]
    if len(com) < 20:
        return not (disjoint and len(ra) >= 20 and len(rb) >= 20)
    return sum(abs(ra[k] - rb[k]) for k in com) / len(com) < 12.0


def merge_ap(r):
    g = defaultdict(list)
    for k, v in r.items():
        g[k.lower()[:14]].append(v)       # 'aa:bb:cc:dd:ee' = first 5 bytes
    return {k: sum(v) / len(v) for k, v in g.items()}


def cosine(ra, rb):
    keys = set(ra) | set(rb)
    x = [ra.get(k, -100.0) + 100.0 for k in keys]
    y = [rb.get(k, -100.0) + 100.0 for k in keys]
    nx, ny = math.sqrt(sum(v * v for v in x)), math.sqrt(sum(v * v for v in y))
    return sum(p * q for p, q in zip(x, y)) / (nx * ny) if nx and ny else 0.0


P = []
with open(sys.argv[2]) as f:
    for r in csv.DictReader(f):
        if r['label'] not in ('cross_floor', 'same_marker') or int(r['inliers'] or 0) < 20:
            continue
        a, b = sig[r['query'], int(r['q_kf'])], sig[r['cand'], int(r['c_kf'])]
        av = a['available'] and b['available'] and a['rssi'] and b['rssi']
        P.append(dict(false=r['label'] == 'cross_floor', inl=int(r['inliers']), avail=bool(av),
                      g1=gate(a, b, False), g2=gate(a, b, True),
                      cos=cosine(a['rssi'], b['rssi']) if av else None,
                      cosap=cosine(merge_ap(a['rssi']), merge_ap(b['rssi'])) if av else None))
nF, nT = sum(p['false'] for p in P), sum(not p['false'] for p in P)


def rates(admit):
    rf = sum(p['false'] and not admit(p) for p in P)
    rt = sum((not p['false']) and not admit(p) for p in P)
    return rf, rt


L = ['# Exp. 1 baselines: which rule separates cross-floor pairs from same-place pairs', '',
     f'Pairs with >= 20 PnP inliers: {nF} cross-floor (false), {nT} same-marker (true). '
     f'Scan unavailable on either side: {sum(not p["avail"] for p in P if p["false"])} false / '
     f'{sum(not p["avail"] for p in P if not p["false"])} true (admitted by every WiFi rule).', '',
     '| rule | cross-floor rejected | same-place rejected |', '|---|---|---|']
for name, fn in [('G1 (RSS rule only)', lambda p: p['g1']), ('G2 (RSS + disjoint-set rule)', lambda p: p['g2'])]:
    rf, rt = rates(fn)
    L.append(f'| {name} | {rf}/{nF} | {rt}/{nT} |')
for key, nm in [('cos', 'COS'), ('cosap', 'COS-AP')]:
    for t in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        rf, rt = rates(lambda p: p[key] is None or p[key] >= t)
        L.append(f'| {nm} < {t:.1f} | {rf}/{nF} | {rt}/{nT} |')
    # best threshold that rejects no same-place pair
    tt = sorted(p[key] for p in P if not p['false'] and p[key] is not None)
    if tt:
        t0 = tt[0]
        rf, rt = rates(lambda p: p[key] is None or p[key] >= t0)
        L.append(f'| {nm} < {t0:.3f} (highest threshold with no same-place loss, oracle) | {rf}/{nF} | {rt}/{nT} |')
for k in (40, 60, 70, 80, 100):
    rf, rt = rates(lambda p: p['inl'] >= k)
    L.append(f'| VIS: PnP inliers < {k} | {rf}/{nF} | {rt}/{nT} |')
# AUROC of the scores on pairs with scans on both sides
def auroc(key):
    s = [(p[key], p['false']) for p in P if p[key] is not None]
    pos = [v for v, f in s if not f]; neg = [v for v, f in s if f]
    if not pos or not neg:
        return float('nan')
    return sum((x > y) + 0.5 * (x == y) for x in pos for y in neg) / (len(pos) * len(neg))
L += ['', f'AUROC (same-place above cross-floor, pairs with scans): COS {auroc("cos"):.3f}, COS-AP {auroc("cosap"):.3f}']
inl_f = sorted(p['inl'] for p in P if p['false'])
L.append(f'Cross-floor PnP inliers: median {inl_f[len(inl_f) // 2]}, max {inl_f[-1]}.')
Path(sys.argv[3]).write_text('\n'.join(L) + '\n')
print('\n'.join(L))
