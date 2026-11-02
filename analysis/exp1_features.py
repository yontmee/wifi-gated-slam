"""Exp. 1 per-pair WiFi features from the released data only (portable version of experiments/exp1_pair_features.py).

Pairs: data/exp1/pairs_{56,4f}.csv.gz, kept if labelled cross_floor or same_marker with >= 20 PnP inliers.
Each keyframe takes the WiFi signature of the frame with its timestamp (within 5 ms), from
data/sessions/<label>/wifi.json.gz and v_keyframes_final.csv. Output columns as data/exp1/features_*.csv.
usage: python analysis/exp1_features.py <data_dir> <56|4f> <out.csv>"""
import csv
import gzip
import io
import json
import math
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

data, tag, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with gzip.open(data / 'exp1' / f'pairs_{tag}.csv.gz', 'rt') as f:
    pairs = [r for r in csv.DictReader(f)
             if r['label'] in ('cross_floor', 'same_marker') and int(r['inliers'] or 0) >= 20]

sig = {}
for lab in sorted({r['query'] for r in pairs} | {r['cand'] for r in pairs}):
    S = data / 'sessions' / lab
    with open(S / 'v_keyframes_final.csv') as f:
        kts = {int(r['kf_id']): float(r['timestamp_s']) for r in csv.DictReader(f)}
    with gzip.open(S / 'wifi.json.gz', 'rt') as f:
        wd = json.load(f)
    fr = sorted(wd['frames'])
    wt = [x[0] for x in fr]
    for k, t in kts.items():
        i = bisect_left(wt, t)
        j = min((j for j in (i - 1, i) if 0 <= j < len(wt)), key=lambda j: abs(wt[j] - t))
        if abs(wt[j] - t) > 0.005:
            raise ValueError(f'{lab} KF{k}: no WiFi frame within 5 ms')
        sig[lab, k] = wd['signatures'][fr[j][2]]


def merge_ap(r):
    g = defaultdict(list)
    for k, v in r.items():
        g[k.lower()[:14]].append(v)       # first 5 bytes = one access point (kept by the pseudo-MACs)
    return {k: sum(v) / len(v) for k, v in g.items()}


def cosine(ra, rb):
    keys = set(ra) | set(rb)
    x = [ra.get(k, -100.0) + 100.0 for k in keys]
    y = [rb.get(k, -100.0) + 100.0 for k in keys]
    nx, ny = math.sqrt(sum(v * v for v in x)), math.sqrt(sum(v * v for v in y))
    return sum(p * q for p, q in zip(x, y)) / (nx * ny) if nx and ny else 0.0


rows = []
for r in pairs:
    a, b = sig[r['query'], int(r['q_kf'])], sig[r['cand'], int(r['c_kf'])]
    av = bool(a['available'] and b['available'] and a['rssi'] and b['rssi'])
    ra, rb = (a['rssi'], b['rssi']) if av else ({}, {})
    com = [k for k in ra if k in rb]
    rows.append(dict(query=r['query'], cand=r['cand'], q_kf=r['q_kf'], c_kf=r['c_kf'],
                     cross=int(r['label'] == 'cross_floor'), inliers=r['inliers'], avail=int(av),
                     n_q=len(ra), n_c=len(rb), common=len(com),
                     mae=round(sum(abs(ra[k] - rb[k]) for k in com) / len(com), 3) if com else '',
                     cos=round(cosine(ra, rb), 5) if av else '',
                     cosap=round(cosine(merge_ap(ra), merge_ap(rb)), 5) if av else ''))
buf = io.StringIO()
w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator='\r\n')   # same bytes as the server csv module
w.writeheader()
w.writerows(rows)
out.write_bytes(buf.getvalue().encode())
print(len(rows), 'pairs ->', out)
