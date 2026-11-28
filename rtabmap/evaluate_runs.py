"""Label every rtab_replay run under <root> with the paper's rules (read-only on pseudo-GT). Writes <root>/runs.csv and prints a table.
Same-session constraint: endpoint distance in that session's pseudo-GT. Between sessions of one floor: session pseudo-GTs are
aligned by a 2D rigid fit of their mean marker positions (as reloc_gate_distance.py). Between floors: always false.
> 5 m false, < 2 m true, otherwise uncertain. type 1 = global closure, type 2 = proximity (local space).
usage: evaluate_runs.py <run-root> --reference-root <reference-root> [--detail]"""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

SESS = {'5F-day': (5, '1030day'), '5F-on': (5, '1030light'), '5F-off': (5, '1030dark'), '6F-on': (6, '1031_6f_light'), '6F-off': (6, '1031_6f_dark'),
        '4F-A': (4, '1101_4f_light'), '4F-B': (4, '1101_4f_light2'), '4F-off': (4, '1101_4f_dark'), '5F-on2': (5, '1102_5f_light'),
        '6F-on2': (6, '1102_6f_light'), '4F-C': (4, '1102_4f_light')}
REF = {5: '5F-on', 6: '6F-on', 4: '4F-A'}


def markers(reference_root, tag):
    m = defaultdict(list)
    for r in csv.DictReader(open(reference_root / f'pseudo_gt_{tag}/marker_positions.csv')):
        m[r['marker']].append((float(r['x']), float(r['z'])))
    return {k: np.mean(v, axis=0) for k, v in m.items()}


def rigid2d(a, b):      # b ~ R a + t
    ca, cb = a.mean(0), b.mean(0)
    U, _, Vt = np.linalg.svd((a - ca).T @ (b - cb))
    R = Vt.T @ U.T
    if np.linalg.det(R) < 0:
        Vt[-1] *= -1; R = Vt.T @ U.T
    return R, cb - R @ ca


class World:
    def __init__(self, reference_root):
        self.t, self.p3, self.xy, self.floor, self.name = [], [], [], [], []
        mk = {k: markers(reference_root, v[1]) for k, v in SESS.items()}
        for k, (fl, tag) in SESS.items():
            a = np.loadtxt(reference_root / f'pseudo_gt_{tag}/pseudo_gt.tum')
            common = sorted(set(mk[k]) & set(mk[REF[fl]]))
            A = np.array([mk[k][c] for c in common]); B = np.array([mk[REF[fl]][c] for c in common])
            R, tr = rigid2d(A, B)
            self.t.append(a[:, 0]); self.p3.append(a[:, 1:4]); self.xy.append((R @ a[:, [1, 3]].T).T + tr)
            self.floor.append(fl); self.name.append(k)
        self.start = [x[0] for x in self.t]; self.end = [x[-1] for x in self.t]

    def locate(self, t):
        for i in range(len(self.t)):
            if self.start[i] - 1 <= t <= self.end[i] + 1:
                j = np.searchsorted(self.t[i], t)
                j = min(max(j, 0), len(self.t[i]) - 1)
                if j > 0 and abs(self.t[i][j - 1] - t) < abs(self.t[i][j] - t):
                    j -= 1
                return i, j
        raise ValueError(f'no session for t={t}')


def ate(run, W):
    rows = list(csv.DictReader(open(run / 'poses.csv')))
    if not rows:
        return None, 0, 0, None
    a = np.array([[float(r['x']), float(r['y']), float(r['z'])] for r in rows]); b = []
    keep = []
    for k, r in enumerate(rows):
        i, j = W.locate(float(r['stamp']))
        if abs(W.t[i][j] - float(r['stamp'])) < 0.1:
            b.append(W.p3[i][j]); keep.append(k)
    if len(keep) < 5:
        return None, len(rows), len(rows), None
    A, B = a[keep], np.array(b)
    ca, cb = A.mean(0), B.mean(0)
    U, _, Vt = np.linalg.svd((A - ca).T @ (B - cb))
    S = np.diag([1, 1, np.sign(np.linalg.det(Vt.T @ U.T))])
    R = Vt.T @ S @ U.T
    e = np.linalg.norm((R @ (A - ca).T).T + cb - B, axis=1)
    maps = len({r['map'] for r in rows})
    return float(np.sqrt((e ** 2).mean())), len(rows), maps, None


def evaluate(run, W, detail=False):
    res = dict(run=run.name, wall=None, nodes=0, lost=0, g_true=0, g_false=0, g_unc=0, g_xfloor=0, g_inter_same=0, g_inter_same_true=0,
               p_true=0, p_false=0, p_unc=0, p_xfloor=0, rejects=0, ate=None, n_pose=0, maps=0)
    j = json.load(open(run / 'run.json'))
    res['wall'] = round(j['wall_s']); res['nodes'] = j['nodes_fed']; res['lost'] = j['odom_lost']
    false_list = []
    all_links = run / 'all_links.csv'
    for r in csv.DictReader(open(all_links if all_links.exists() else run / 'constraints.csv')):
        ty = int(r['type'])
        if ty not in (1, 2):
            continue
        p = 'g' if ty == 1 else 'p'
        s1, s2 = float(r['from_stamp']), float(r['to_stamp'])
        (i1, j1), (i2, j2) = W.locate(s1), W.locate(s2)
        if W.floor[i1] != W.floor[i2]:
            res[p + '_xfloor'] += 1; res[p + '_false'] += 1
            false_list.append((p, W.name[i1], W.name[i2], s1, s2, None)); continue
        d = np.linalg.norm(W.xy[i1][j1] - W.xy[i2][j2]) if i1 != i2 else np.linalg.norm(W.p3[i1][j1] - W.p3[i2][j2])
        lab = 'true' if d < 2 else 'false' if d > 5 else 'unc'
        res[f'{p}_{lab}'] += 1
        if p == 'g' and i1 != i2:
            res['g_inter_same'] += 1; res['g_inter_same_true'] += lab == 'true'
        if lab == 'false':
            false_list.append((p, W.name[i1], W.name[i2], s1, s2, round(float(d), 2)))
    q = run / 'query_log.csv'
    if q.exists():
        res['rejects'] = sum(1 for r in csv.DictReader(open(q)) if r['above_thr'] == '1' and r['admit'] == '0')
    if not all_links.exists():
        a, n, m, _ = ate(run, W)
        res['ate'] = None if a is None else round(a, 3); res['n_pose'] = n; res['maps'] = m
    else:
        comp = defaultdict(set)
        for r in csv.DictReader(open(run / 'all_poses.csv')):
            comp[r['comp']].add(W.floor[W.locate(float(r['stamp']))[0]])
        res['maps'] = len(comp); res['n_pose'] = sum(len(v) > 1 for v in comp.values())   # components spanning more than one floor
    if detail:
        for x in false_list:
            print('  FALSE', run.name, x)
    return res


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--reference-root', type=Path, required=True)
    parser.add_argument('--detail', action='store_true')
    args = parser.parse_args()
    root = args.root
    world = World(args.reference_root)
    runs = sorted(p for p in root.iterdir() if (p / 'run.json').is_file())
    if not runs:
        parser.error(f'no replay runs under {root}')
    rows = [evaluate(run, world, args.detail) for run in runs]
    with open(root / 'runs.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    groups = defaultdict(list)
    for r in rows:
        groups[r['run'].rsplit('_', 1)[0]].append(r)
    print('group | n | runs with g_false | g_true med | g_false total | xfloor runs | inter-same(true) med | prox false total | rejects med | ATE med | wall med')
    for g, v in sorted(groups.items()):
        ates = [x['ate'] for x in v if x['ate'] is not None]
        print(g, '|', len(v), '|', sum(x['g_false'] > 0 for x in v), '|', np.median([x['g_true'] for x in v]), '|', sum(x['g_false'] for x in v), '|',
              sum(x['g_xfloor'] > 0 for x in v), '|', f"{np.median([x['g_inter_same'] for x in v])}({np.median([x['g_inter_same_true'] for x in v])})", '|',
              sum(x['p_false'] for x in v), '|', np.median([x['rejects'] for x in v]), '|', round(float(np.median(ates)), 3) if ates else None, '|', np.median([x['wall'] for x in v]))


if __name__ == '__main__':
    main()
