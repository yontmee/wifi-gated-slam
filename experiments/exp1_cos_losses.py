"""Which same-place pairs does cosine similarity reject? Prints scan sizes of same-place pairs with cosine < t.
Reuses exp1_baselines.py by import-free copy of its loading (read-only on all inputs).
usage: python3 exp1_cos_losses.py <exp1_config.json> <pairs.csv> <t>"""
import sys
import runpy

t = float(sys.argv[3])
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2], '/dev/null']
g = runpy.run_path(sys.argv[0].replace('exp1_cos_losses.py', 'exp1_baselines.py'), run_name='x')
sig, cosine = g['sig'], g['cosine']
import csv
rows = []
with open(sys.argv[2]) as f:
    for r in csv.DictReader(f):
        if r['label'] != 'same_marker' or int(r['inliers'] or 0) < 20:
            continue
        a, b = sig[r['query'], int(r['q_kf'])], sig[r['cand'], int(r['c_kf'])]
        if not (a['available'] and b['available'] and a['rssi'] and b['rssi']):
            continue
        c = cosine(a['rssi'], b['rssi'])
        if c < t:
            na, nb = len(a['rssi']), len(b['rssi'])
            rows.append((min(na, nb), max(na, nb), len(set(a['rssi']) & set(b['rssi'])), round(c, 3)))
rows.sort()
print(f'{len(rows)} same-place pairs with cosine < {t}')
print('min scan size: ', sorted(r[0] for r in rows))
print('pairs with both scans >= 20 BSSIDs:', sum(r[0] >= 20 for r in rows))
for r in rows[-10:]:
    print('min,max,common,cos =', r)
