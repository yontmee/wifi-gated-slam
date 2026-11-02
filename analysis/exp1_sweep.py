"""Exp. 1 threshold sensitivity of the WiFi gate, and its trade-off against the cosine baselines.

Input: results/fig_data/features_{56,4f}.csv from tools/server_wifi/exp1_pair_features.py.
Gate G2 with parameters (n_min common BSSIDs, tau reject MAE, n_scan for the disjoint rule):
  reject if common >= n_min and MAE >= tau;  reject if common < n_min and both scans have >= n_scan BSSIDs.
Pairs without a scan on either side are admitted by every rule.
usage: python tools/exp1_sweep.py results/fig_data results/exp1_sweep.md"""
import csv
import sys
from pathlib import Path

import numpy as np

src, dst = Path(sys.argv[1]), Path(sys.argv[2])


def load(name):
    with open(src / f'features_{name}.csv') as f:
        R = list(csv.DictReader(f))
    g = lambda k, d=np.nan: np.array([float(r[k]) if r[k] != '' else d for r in R])
    return dict(cross=g('cross').astype(bool), avail=g('avail').astype(bool), nq=g('n_q'), nc=g('n_c'),
                com=g('common'), mae=g('mae'), cos=g('cos'), cosap=g('cosap'))


D = {'5F/6F': load('56'), '4F (held out)': load('4f')}


def g2(d, n_min=20, tau=12.0, n_scan=None):
    n_scan = n_min if n_scan is None else n_scan
    rej = np.where(d['com'] >= n_min, d['mae'] >= tau, (d['nq'] >= n_scan) & (d['nc'] >= n_scan))
    return rej & d['avail']


def counts(d, rej):
    return int((rej & d['cross']).sum()), int(d['cross'].sum()), int((rej & ~d['cross']).sum()), int((~d['cross']).sum())


def cell(d, rej):
    a, A, b, B = counts(d, rej)
    return f'{a}/{A} | {b}/{B}'


L = ['# Exp. 1: sensitivity of the WiFi gate thresholds', '',
     'Each cell: cross-floor pairs rejected | same-place pairs rejected. Default: n_min = n_scan = 20, tau = 12 dB.', '']
hdr = '| ' + ' | '.join(f'{k}: cross | same' for k in D) + ' |'
L += ['## n_min (common BSSIDs, also the scan size of the disjoint rule), tau = 12 dB', '',
      '| n_min ' + hdr, '|---' * (1 + 2 * len(D)) + '|']
for n in (5, 10, 15, 20, 25, 30, 40):
    L.append(f'| {n} | ' + ' | '.join(cell(d, g2(d, n_min=n)) for d in D.values()) + ' |')
L += ['', '## tau (reject MAE, dB), n_min = 20', '', '| tau ' + hdr, '|---' * (1 + 2 * len(D)) + '|']
for t in (6, 8, 10, 12, 14, 16, 20, 30):
    L.append(f'| {t} | ' + ' | '.join(cell(d, g2(d, tau=t)) for d in D.values()) + ' |')
L += ['', '## n_scan (disjoint rule: both scans at least this many BSSIDs), n_min = 20, tau = 12', '',
      '| n_scan ' + hdr, '|---' * (1 + 2 * len(D)) + '|']
for s in (1, 10, 20, 30, 40, 60):
    L.append(f'| {s} | ' + ' | '.join(cell(d, g2(d, n_scan=s)) for d in D.values()) + ' |')
# full grid: how many settings keep the default's result
grid = [(n, t) for n in (10, 15, 20, 25, 30) for t in (8, 10, 12, 14, 16)]
L += ['', '## grid n_min x tau (n_scan = n_min): settings with the same counts as the default', '']
for k, d in D.items():
    ref = counts(d, g2(d))
    same = [(n, t) for n, t in grid if counts(d, g2(d, n, t)) == ref]
    L.append(f'- {k}: {len(same)}/{len(grid)} settings give the default {ref[0]}/{ref[1]} | {ref[2]}/{ref[3]}; '
             f'others: ' + ', '.join(f'({n},{t}): {counts(d, g2(d, n, t))[0]}|{counts(d, g2(d, n, t))[2]}'
                                    for n, t in grid if (n, t) not in same))
# where are the pairs: why the thresholds hardly matter
L += ['', '## pair statistics (pairs with scans on both sides)', '']
for k, d in D.items():
    for lab, m in (('cross-floor', d['cross']), ('same-place', ~d['cross'])):
        m = m & d['avail']
        c, e = d['com'][m], d['mae'][m & (d['com'] >= 20)]
        L.append(f'- {k} {lab}: {m.sum()} pairs; common BSSIDs median {np.median(c):.0f} '
                 f'(min {c.min():.0f}, max {c.max():.0f}); share with < 20 common {np.mean(c < 20):.2f}; '
                 f'MAE (common >= 20) median {np.median(e) if len(e) else np.nan:.1f}, '
                 f'max {e.max() if len(e) else np.nan:.1f}; scan sizes min {min(d["nq"][m].min(), d["nc"][m].min()):.0f}')
# cosine trade-off: at the threshold that loses as many same-place pairs as G2
L += ['', '## cosine baselines at matched same-place loss (oracle threshold, chosen on these labels)', '',
      '| set | G2 | COS at same loss | COS-AP at same loss | AUROC COS | AUROC COS-AP |', '|---|---|---|---|---|---|']


def at_loss(d, key, k):
    s = d[key]
    m = d['avail']
    pos = np.sort(s[m & ~d['cross']])
    t = pos[k]                                       # reject s < t loses exactly k same-place pairs (no ties)
    rej = m & (s < t)
    return rej, t


def auroc(d, key):
    m = d['avail']
    pos, neg = d[key][m & ~d['cross']], d[key][m & d['cross']]
    return np.mean(pos[:, None] > neg[None, :]) + 0.5 * np.mean(pos[:, None] == neg[None, :])


for k, d in D.items():
    a, A, b, B = counts(d, g2(d))
    cells = []
    for key in ('cos', 'cosap'):
        rej, t = at_loss(d, key, b)
        x = counts(d, rej)
        cells.append(f'{x[0]}/{A} | {x[2]}/{B} (t={t:.3f})')
    L.append(f'| {k} | {a}/{A} | {b}/{B} | ' + ' | '.join(cells) + f' | {auroc(d, "cos"):.3f} | {auroc(d, "cosap"):.3f} |')
# ablation: cosine with G2's abstention (admit when either scan has < 20 BSSIDs), zero-loss oracle threshold
L += ['', '## cosine with the same abstention as G2 (admit if either scan has < 20 BSSIDs)', '',
      '| set | rule | cross rejected | same rejected |', '|---|---|---|---|']
for k, d in D.items():
    thick = d['avail'] & (d['nq'] >= 20) & (d['nc'] >= 20)
    for key in ('cos', 'cosap'):
        t0 = d[key][thick & ~d['cross']].min()
        for nm, t in ((f'< {t0:.3f} (highest zero-loss, oracle)', t0), ('< 0.2', 0.2), ('< 0.3', 0.3), ('< 0.5', 0.5)):
            x = counts(d, thick & (d[key] < t))
            L.append(f'| {k} | {key.upper()} + abstain {nm} | {x[0]}/{x[1]} | {x[2]}/{x[3]} |')
    thin_same = (~thick & d['avail'] & ~d['cross']).sum()
    L.append(f'| {k} | (same-place pairs with a thin scan, < 20 BSSIDs) | | {thin_same} |')
dst.write_text('\n'.join(L) + '\n', encoding='utf-8')
print('\n'.join(L))
