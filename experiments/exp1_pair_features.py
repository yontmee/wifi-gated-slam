"""Per-pair WiFi features of the Exp. 1 geometrically verified pairs, for the threshold sweep (read-only on inputs).

Same pair selection and signatures as exp1_baselines.py: pairs with >= 20 PnP inliers labelled cross_floor or
same_marker. One row per pair: scan sizes, common BSSIDs, MAE over common, cosine (raw and AP-merged).
usage: python3 exp1_pair_features.py <exp1_config.json> <pairs.csv> <out.csv>"""
import csv
import sys
from pathlib import Path

sys.argv, args = sys.argv[:1] + sys.argv[1:3] + ['/dev/null'], sys.argv[1:]
import exp1_baselines as B          # builds B.sig and B.P from the same config and pairs file (writes nothing useful)

rows = []
with open(args[1]) as f:
    for r in csv.DictReader(f):
        if r['label'] not in ('cross_floor', 'same_marker') or int(r['inliers'] or 0) < 20:
            continue
        a, b = B.sig[r['query'], int(r['q_kf'])], B.sig[r['cand'], int(r['c_kf'])]
        av = bool(a['available'] and b['available'] and a['rssi'] and b['rssi'])
        ra, rb = (a['rssi'], b['rssi']) if av else ({}, {})
        com = [k for k in ra if k in rb]
        rows.append(dict(query=r['query'], cand=r['cand'], q_kf=r['q_kf'], c_kf=r['c_kf'],
                         cross=int(r['label'] == 'cross_floor'), inliers=r['inliers'], avail=int(av),
                         n_q=len(ra), n_c=len(rb), common=len(com),
                         mae=round(sum(abs(ra[k] - rb[k]) for k in com) / len(com), 3) if com else '',
                         cos=round(B.cosine(ra, rb), 5) if av else '',
                         cosap=round(B.cosine(B.merge_ap(ra), B.merge_ap(rb)), 5) if av else ''))
with open(args[2], 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print(len(rows), 'pairs ->', args[2])
