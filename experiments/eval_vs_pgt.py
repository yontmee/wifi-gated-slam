"""Evaluate repeated SLAM runs against the marker-constrained pseudo ground truth (numpy only, read-only).

Per run: ATE (rigid Umeyama alignment, no scale: RGB-D is metric) RMSE and max over all frames matched by timestamp;
every accepted loop judged with the pseudo-GT distance between its two keyframes (FALSE > 5 m, TRUE < 2 m).
Per condition: runs with >= 1 false loop, ATE median / mean / max, runs with ATE RMSE > 1 m. Pairwise: Fisher exact
test on runs with a false loop, and a permutation test (two-sided, 20000 permutations) on the mean ATE RMSE.
Runs from several repeat folders are pooled by condition (run.json 'condition').

usage: python3 eval_vs_pgt.py <pseudo_gt.tum> <out.md> <repeat_dir> [<repeat_dir> ...]
"""
import csv
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np


def load_tum(p):
    a = np.loadtxt(p, ndmin=2)
    return a[:, 0], a[:, 1:4]


def nearest(t_ref, t):
    i = np.searchsorted(t_ref, t).clip(1, len(t_ref) - 1)
    return np.where(np.abs(t_ref[i - 1] - t) < np.abs(t_ref[i] - t), i - 1, i)


def ate(t, p, tg, pg):
    i = nearest(tg, t)
    ok = np.abs(tg[i] - t) < 0.02
    a, b = p[ok], pg[i[ok]]
    ma, mb = a.mean(0), b.mean(0)
    U, _, Vt = np.linalg.svd((b - mb).T @ (a - ma))
    D = np.eye(3)
    D[2, 2] = np.sign(np.linalg.det(U @ Vt))
    a = (U @ D @ Vt @ (a - ma).T).T + mb
    e = np.linalg.norm(a - b, axis=1)
    return float(np.sqrt((e ** 2).mean())), float(e.max()), int(ok.sum())


def fisher(a1, n1, a2, n2):
    k, n = a1 + a2, n1 + n2
    pmf = lambda x: math.comb(n1, x) * math.comb(n2, k - x) / math.comb(n, k)
    p0 = pmf(a1)
    return min(1.0, sum(pmf(x) for x in range(max(0, k - n2), min(k, n1) + 1) if pmf(x) <= p0 * (1 + 1e-9)))


def perm_test(x, y, n=20000, seed=0):
    x, y = np.asarray(x), np.asarray(y)
    obs = abs(x.mean() - y.mean())
    z = np.concatenate([x, y])
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(n):
        rng.shuffle(z)
        hits += abs(z[:len(x)].mean() - z[len(x):].mean()) >= obs - 1e-12
    return (hits + 1) / (n + 1)


def main():
    pgt, out = Path(sys.argv[1]), Path(sys.argv[2])
    tg, pg = load_tum(pgt)
    runs = []
    for rep in map(Path, sys.argv[3:]):
        for d in sorted(x for x in rep.iterdir() if (x / 'frame_trajectory.tum').exists() and (x / 'loop_candidates.csv').exists()):
            rj = json.loads((d / 'run.json').read_text()) if (d / 'run.json').exists() else {}
            cond = rj.get('condition') or ('original' if 'original' in d.name else 'off' if 'off' in d.name else 'filter')
            t, p = load_tum(d / 'frame_trajectory.tum')
            rmse, emax, n = ate(t, p, tg, pg)
            nf = nt = nu = 0
            with open(d / 'loop_candidates.csv') as f:
                for r in csv.DictReader(f):
                    if r['accepted_loop'] != '1':
                        continue
                    iq, ic = nearest(tg, np.array([float(r['query_timestamp_s']), float(r['cand_timestamp_s'])]))
                    dist = float(np.linalg.norm(pg[iq] - pg[ic]))
                    nf += dist > 5
                    nt += dist < 2
                    nu += 2 <= dist <= 5
            runs.append(dict(folder=rep.name, run=d.name, cond=cond, ate=rmse, ate_max=emax, frames=n,
                             true=nt, false=nf, unclear=nu))
    by = {}
    for r in runs:
        by.setdefault(r['cond'], []).append(r)
    L = ['# SLAM runs vs marker-constrained pseudo ground truth', '', f'pseudo-GT: `{pgt}`; folders: '
         + ', '.join(f'`{Path(x).name}`' for x in sys.argv[3:]), '',
         'ATE = RMSE of positions after rigid alignment (no scale). Loop FALSE if the pseudo-GT distance between its '
         'two keyframes > 5 m, TRUE if < 2 m.', '', '## Per condition', '',
         '| condition | runs | runs with >= 1 false loop | false loops | ATE RMSE median (m) | mean | max | runs with ATE > 1 m |',
         '|---|---|---|---|---|---|---|---|']
    for c in sorted(by):
        R = by[c]
        a = np.array([r['ate'] for r in R])
        L.append(f'| {c} | {len(R)} | {sum(r["false"] > 0 for r in R)} | {sum(r["false"] for r in R)} | '
                 f'{np.median(a):.3f} | {a.mean():.3f} | {a.max():.2f} | {int((a > 1).sum())} |')
    L += ['', '## Pairwise tests', '']
    groups = dict(by)
    vis = [r for c in ('original', 'off') for r in by.get(c, [])]
    if 'original' in by and 'off' in by:
        groups['visual-only (original + off)'] = vis
    for c1, c2 in itertools.combinations(sorted(groups), 2):
        if {c1, c2} & {'visual-only (original + off)'} and ({c1, c2} & {'original', 'off'}):
            continue
        A, B = groups[c1], groups[c2]
        fa, fb = sum(r['false'] > 0 for r in A), sum(r['false'] > 0 for r in B)
        L.append(f'- {c1} vs {c2}: false-loop runs {fa}/{len(A)} vs {fb}/{len(B)}, Fisher p = {fisher(fa, len(A), fb, len(B)):.4f}; '
                 f'mean ATE {np.mean([r["ate"] for r in A]):.3f} vs {np.mean([r["ate"] for r in B]):.3f} m, '
                 f'permutation p = {perm_test([r["ate"] for r in A], [r["ate"] for r in B]):.4f}')
    L += ['', '## Per run', '', '| folder | run | condition | ATE RMSE (m) | ATE max (m) | accepted true / false / unclear |', '|---|---|---|---|---|---|']
    for r in sorted(runs, key=lambda r: (r['cond'], -r['ate'])):
        L.append(f'| {r["folder"]} | {r["run"]} | {r["cond"]} | {r["ate"]:.3f} | {r["ate_max"]:.2f} | '
                 f'{r["true"]} / {r["false"]} / {r["unclear"]} |')
    out.write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('\n'.join(L[:L.index('## Per run')]))
    with open(out.with_suffix('.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(runs[0]))
        w.writeheader()
        w.writerows(runs)


if __name__ == '__main__':
    main()
