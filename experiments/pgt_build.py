"""Marker-constrained pseudo ground truth for one session (numpy + OpenCV only; read-only on all inputs).

Idea: visual odometry is accurate over short distances; its only problems are drift and (if loop closure is on)
false loops. So we take a stella run with loop detection DISABLED as odometry, and close loops only where the
operator's marker labels say "same place": every pair of presses of the same marker in different loops. Different
markers (twins included) are never connected. A pose graph over ~2 Hz nodes is then solved by Gauss-Newton on SE(3).

Loop edges: for the frames at the two presses (lowest walking speed within +-2 s of each press), ORB features of
frame A are lifted to 3-D with A's depth and matched to frame B; PnP-RANSAC gives the relative pose. Neighbouring
frames of B (+-0.5 s) are tried and the one with most inliers kept. A pair with < MIN_INLIERS inliers falls back to
a weak "same position" edge (translation only, sigma 0.7 m). Loop edges use a Huber loss (IRLS), so one bad edge
cannot pull the whole graph.

Outputs in <out_dir>: pseudo_gt.tum (every frame), loop_edges.csv, marker_positions.csv, report.md,
pairs/<marker>_<loopA>_<loopB>.jpg (side-by-side image pairs with inlier matches, for manual checking).

usage: python3 pgt_build.py <raw_session> <odometry_run_dir> <rectified_camera_dir> <scene.json> <out_dir>
"""
import csv
import itertools
import json
import math
import re
import sys
from bisect import bisect_left
from pathlib import Path

import cv2
import numpy as np

NODE_EVERY = 15              # frames between graph nodes (~2 Hz at 30 fps)
ODO_SIGMA_T = 0.02           # m per odometry edge
ODO_SIGMA_R = math.radians(0.3)
LOOP_SIGMA_T = 0.10          # m, PnP loop edge (operator never stands at exactly the same spot)
LOOP_SIGMA_R = math.radians(3.0)
WEAK_SIGMA_T = 0.70          # m, fallback "same position" edge
MIN_INLIERS = 40
HUBER_K = 2.0                # in sigmas


# ---------------------------------------------------------------- SE(3) helpers, tangent = (rho, phi)
def hat(w):
    return np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])


def so3_exp(w):
    th = np.linalg.norm(w)
    if th < 1e-10:
        return np.eye(3) + hat(w)
    k = hat(w / th)
    return np.eye(3) + math.sin(th) * k + (1 - math.cos(th)) * k @ k


def so3_log(R):
    c = min(1.0, max(-1.0, (np.trace(R) - 1) / 2))
    th = math.acos(c)
    if th < 1e-8:
        return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / 2
    return th / (2 * math.sin(th)) * np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])


def V_mat(w):
    th = np.linalg.norm(w)
    k = hat(w)
    if th < 1e-8:
        return np.eye(3) + 0.5 * k
    return np.eye(3) + (1 - math.cos(th)) / th**2 * k + (th - math.sin(th)) / th**3 * k @ k


def se3_exp(xi):
    T = np.eye(4)
    T[:3, :3] = so3_exp(xi[3:])
    T[:3, 3] = V_mat(xi[3:]) @ xi[:3]
    return T


def se3_log(T):
    w = so3_log(T[:3, :3])
    return np.concatenate([np.linalg.solve(V_mat(w), T[:3, 3]), w])


def inv(T):
    Ti = np.eye(4)
    Ti[:3, :3] = T[:3, :3].T
    Ti[:3, 3] = -T[:3, :3].T @ T[:3, 3]
    return Ti


def adj(T):
    R, t = T[:3, :3], T[:3, 3]
    A = np.zeros((6, 6))
    A[:3, :3] = R
    A[:3, 3:] = hat(t) @ R
    A[3:, 3:] = R
    return A


def quat_to_R(qx, qy, qz, qw):
    return np.array([[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                     [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                     [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])


def R_to_quat(R):
    w = math.sqrt(max(0.0, 1 + R[0, 0] + R[1, 1] + R[2, 2])) / 2
    x = math.copysign(math.sqrt(max(0.0, 1 + R[0, 0] - R[1, 1] - R[2, 2])) / 2, R[2, 1] - R[1, 2])
    y = math.copysign(math.sqrt(max(0.0, 1 - R[0, 0] + R[1, 1] - R[2, 2])) / 2, R[0, 2] - R[2, 0])
    z = math.copysign(math.sqrt(max(0.0, 1 - R[0, 0] - R[1, 1] + R[2, 2])) / 2, R[1, 0] - R[0, 1])
    return x, y, z, w


# ---------------------------------------------------------------- inputs
def load_tum(p):
    ts, Ts = [], []
    for line in Path(p).read_text().split('\n'):
        if line.strip() and not line.startswith('#'):
            v = list(map(float, line.split()))
            T = np.eye(4)
            T[:3, :3] = quat_to_R(*v[4:8])
            T[:3, 3] = v[1:4]
            ts.append(v[0])
            Ts.append(T)
    return ts, Ts


def intrinsics(yaml_path):
    txt = Path(yaml_path).read_text()
    g = lambda k: float(re.search(rf'^\s*{k}:\s*([-\d.eE+]+)', txt, re.M).group(1))
    return np.array([[g('fx'), 0, g('cx')], [0, g('fy'), g('cy')], [0, 0, 1]]), g('depthmap_factor')


def main():
    raw, run, rect, scene_p, out = map(Path, sys.argv[1:6])
    out.mkdir(parents=True, exist_ok=False)
    (out / 'pairs').mkdir()
    K, depth_factor = intrinsics(run / 'camera.yaml')
    ts, Todo = load_tum(run / 'frame_trajectory.tum')
    fnames = {}
    with open(run / 'frames.csv') as f:
        for r in csv.DictReader(f):
            fnames[round(float(r['timestamp_s']), 4)] = r['frame_filename']
    files = [fnames[round(t, 4)] for t in ts]
    mask = cv2.imread(str(rect / 'mask.png'), 0)
    twins = {frozenset(p) for p in json.loads(scene_p.read_text(encoding='utf-8')).get('twins', [])}

    with open(raw / 'session_events.csv') as f:
        ev = list(csv.DictReader(f))
    undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
    presses = [(e['event_id'], e['marker_id'], int(e['loop']), int(e['host_utc_ns']) / 1e9) for e in ev
               if e['event_type'] == 'MARKER' and e['event_id'] not in undone]

    def speed(i):
        a, b = max(0, i - 5), min(len(ts) - 1, i + 5)
        return np.linalg.norm(Todo[b][:3, 3] - Todo[a][:3, 3]) / max(ts[b] - ts[a], 1e-6)

    mframes = []                                  # (event, marker, loop, frame index of the stop)
    skipped = []
    for eid, m, lp, tp in presses:
        # only frames within +-2 s of the press: the trajectory has no frames while tracking is lost, and an index
        # window would then reach across the gap (a press inside a gap once picked another marker's frame)
        near = [i for i in range(max(0, bisect_left(ts, tp - 2.0)), min(len(ts), bisect_left(ts, tp + 2.0)))]
        if len(near) < 30:
            skipped.append(f'{m} loop {lp} (event {eid}): only {len(near)} tracked frames within +-2 s')
            continue
        mframes.append((eid, m, lp, min(near, key=speed)))

    orb = cv2.ORB_create(2000)
    feat_cache = {}

    def features(i):
        if i not in feat_cache:
            img = cv2.imread(str(rect / files[i]), cv2.IMREAD_GRAYSCALE)
            kp, des = orb.detectAndCompute(img, mask)
            feat_cache[i] = (kp, des)
        return feat_cache[i]

    def depth(i):
        return cv2.imread(str(rect / files[i].replace('rgb/', 'depth/')), cv2.IMREAD_UNCHANGED).astype(float) / depth_factor

    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    def rel_pose(a, b):
        """Pose of camera b in camera a (T_a_b) from A's 3-D points seen in B, and the inlier matches."""
        kpa, da = features(a)
        kpb, db = features(b)
        if da is None or db is None:
            return None, 0, []
        D = depth(a)
        matches = bf.match(da, db)
        obj, img, used = [], [], []
        for mt in matches:
            u, v = kpa[mt.queryIdx].pt
            z = D[int(round(v)), int(round(u))]
            if 0.2 < z < 8.0:
                obj.append([(u - K[0, 2]) * z / K[0, 0], (v - K[1, 2]) * z / K[1, 1], z])
                img.append(kpb[mt.trainIdx].pt)
                used.append(mt)
        if len(obj) < 12:
            return None, len(obj), []
        ok, rvec, tvec, inl = cv2.solvePnPRansac(np.float32(obj), np.float32(img), K, None, iterationsCount=500,
                                                 reprojectionError=3.0, confidence=0.999)
        if not ok or inl is None:
            return None, 0, []
        R, _ = cv2.Rodrigues(rvec)
        T_b_a = np.eye(4)
        T_b_a[:3, :3], T_b_a[:3, 3] = R, tvec.ravel()
        return inv(T_b_a), len(inl), [used[k] for k in inl.ravel()]

    # ---------------- loop edges from same-marker pairs
    loops = []
    for (ea, m1, l1, fa), (eb, m2, l2, fb) in itertools.combinations(mframes, 2):
        if m1 != m2 or l1 == l2:
            continue
        best = (None, 0, [], fb)
        for d in range(-15, 16, 3):
            j = fb + d
            if 0 <= j < len(ts):
                T, n, inl = rel_pose(fa, j)
                if n > best[1]:
                    best = (T, n, inl, j)
        T, n, inl, j = best
        kind = 'pnp' if T is not None and n >= MIN_INLIERS and np.linalg.norm(T[:3, 3]) < 2.5 else 'weak'
        loops.append(dict(marker=m1, ev_a=ea, ev_b=eb, loop_a=l1, loop_b=l2, a=fa, b=j, kind=kind, inliers=n,
                          T=T if kind == 'pnp' else None))
        ia = cv2.imread(str(rect / files[fa]))
        ib = cv2.imread(str(rect / files[j]))
        kpa, _ = features(fa)
        kpb, _ = features(j)
        vis = cv2.drawMatches(ia, kpa, ib, kpb, inl[:80], None, flags=cv2.DrawMatchesFlags_NOT_DRAW_SINGLE_POINTS)
        cv2.putText(vis, f'{m1} loop{l1} vs loop{l2}: {kind}, {n} inliers', (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (0, 255, 255), 2)
        cv2.imwrite(str(out / 'pairs' / f'{m1}_{l1}_{l2}.jpg'), cv2.resize(vis, None, fx=0.6, fy=0.6),
                    [cv2.IMWRITE_JPEG_QUALITY, 80])

    # ---------------- pose graph
    nodes = sorted(set(range(0, len(ts), NODE_EVERY)) | {lp['a'] for lp in loops} | {lp['b'] for lp in loops}
                   | {len(ts) - 1})
    nid = {f: k for k, f in enumerate(nodes)}
    X = [Todo[f].copy() for f in nodes]
    info_odo = np.diag([1 / ODO_SIGMA_T**2] * 3 + [1 / ODO_SIGMA_R**2] * 3)
    info_loop = np.diag([1 / LOOP_SIGMA_T**2] * 3 + [1 / LOOP_SIGMA_R**2] * 3)
    edges = []                                     # (i, j, Z or None, info, kind, loop record)
    for a, b in zip(nodes, nodes[1:]):
        edges.append((nid[a], nid[b], inv(Todo[a]) @ Todo[b], info_odo, 'odo', None))
    for lp in loops:
        if lp['kind'] == 'pnp':
            edges.append((nid[lp['a']], nid[lp['b']], lp['T'], info_loop, 'loop', lp))
        else:
            edges.append((nid[lp['a']], nid[lp['b']], None, np.diag([1 / WEAK_SIGMA_T**2] * 3), 'weak', lp))

    def residual(e, X):
        i, j, Z, info, kind, _ = e
        if kind == 'weak':                         # positions equal (in world), rotation free
            return X[j][:3, 3] - X[i][:3, 3]
        return se3_log(inv(Z) @ inv(X[i]) @ X[j])

    n = len(nodes)
    for it in range(15):
        H = np.zeros((6 * n, 6 * n))
        g = np.zeros(6 * n)
        H[:6, :6] += np.eye(6) * 1e8               # gauge: fix the first node
        cost = 0.0
        for e in edges:
            i, j, Z, info, kind, _ = e
            r = residual(e, X)
            if kind == 'weak':
                Ji = np.zeros((3, 6))
                Jj = np.zeros((3, 6))
                Ji[:, :3] = -X[i][:3, :3]
                Jj[:, :3] = X[j][:3, :3]
            else:
                Ji = -adj(inv(X[j]) @ X[i])
                Jj = np.eye(6)
            m2 = float(r @ info @ r)
            w = 1.0
            if kind != 'odo' and math.sqrt(m2) > HUBER_K:
                w = HUBER_K / math.sqrt(m2)        # Huber IRLS weight
            cost += m2 * w
            W = info * w
            si, sj = slice(6 * i, 6 * i + 6), slice(6 * j, 6 * j + 6)
            H[si, si] += Ji.T @ W @ Ji
            H[sj, sj] += Jj.T @ W @ Jj
            H[si, sj] += Ji.T @ W @ Jj
            H[sj, si] += Jj.T @ W @ Ji
            g[si] += Ji.T @ W @ r
            g[sj] += Jj.T @ W @ r
        dx = np.linalg.solve(H + np.eye(6 * n) * 1e-9, -g)
        for k in range(n):
            X[k] = X[k] @ se3_exp(dx[6 * k:6 * k + 6])
        print(f'iter {it}: cost {cost:.1f}, |dx| {np.abs(dx).max():.2e}', flush=True)
        if np.abs(dx).max() < 1e-6:
            break

    # ---------------- every frame: apply the correction of the nearest node
    corr = [X[k] @ inv(Todo[f]) for k, f in enumerate(nodes)]
    with open(out / 'pseudo_gt.tum', 'w') as f:
        for i, t in enumerate(ts):
            k = min(max(bisect_left(nodes, i), 0), n - 1)
            if k > 0 and abs(nodes[k - 1] - i) < abs(nodes[k] - i):
                k -= 1
            T = corr[k] @ Todo[i]
            qx, qy, qz, qw = R_to_quat(T[:3, :3])
            f.write(f'{t:.7f} {T[0, 3]:.6f} {T[1, 3]:.6f} {T[2, 3]:.6f} {qx:.9f} {qy:.9f} {qz:.9f} {qw:.9f}\n')
    pg_ts, pg_T = load_tum(out / 'pseudo_gt.tum')

    # ---------------- checks
    def hpos(Tl, i):
        return Tl[i][[0, 2], 3]                    # horizontal plane (stella camera y points down)

    with open(out / 'loop_edges.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['marker', 'loop_a', 'loop_b', 'frame_a', 'frame_b', 'kind', 'inliers', 'pnp_dist_m',
                    'residual_t_m', 'residual_r_deg'])
        res_rows = []
        for lp in loops:
            Xa, Xb = pg_T[lp['a']], pg_T[lp['b']]
            if lp['kind'] == 'pnp':
                r = se3_log(inv(lp['T']) @ inv(Xa) @ Xb)
                rt, rr = np.linalg.norm(r[:3]), math.degrees(np.linalg.norm(r[3:]))
                d = np.linalg.norm(lp['T'][:3, 3])
            else:
                rt, rr, d = np.linalg.norm(Xb[:3, 3] - Xa[:3, 3]), float('nan'), float('nan')
            res_rows.append((lp, rt, rr))
            w.writerow([lp['marker'], lp['loop_a'], lp['loop_b'], lp['a'], lp['b'], lp['kind'], lp['inliers'],
                        f'{d:.3f}', f'{rt:.3f}', f'{rr:.2f}'])
    per_m = {}
    for eid, m, lp, fi in mframes:
        per_m.setdefault(m, []).append((lp, fi))
    spread = lambda Tl: [np.linalg.norm(hpos(Tl, a) - hpos(Tl, b)) for v in per_m.values()
                         for (_, a), (_, b) in itertools.combinations(v, 2)]
    centre = {m: np.mean([hpos(pg_T, fi) for _, fi in v], axis=0) for m, v in per_m.items()}
    with open(out / 'marker_positions.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['marker', 'loop', 'frame', 'x', 'z'])
        for m, v in sorted(per_m.items()):
            for lp, fi in v:
                p = hpos(pg_T, fi)
                w.writerow([m, lp, fi, f'{p[0]:.3f}', f'{p[1]:.3f}'])
    so, sp = spread(Todo), spread(pg_T)
    L = ['# Marker-constrained pseudo ground truth', '', f'session `{raw.name}`, odometry `{run}` (loop detection off)', '',
         f'- graph: {n} nodes (every {NODE_EVERY} frames + marker frames), {len(nodes) - 1} odometry edges, '
         f'{sum(lp["kind"] == "pnp" for lp in loops)} PnP loop edges, {sum(lp["kind"] == "weak" for lp in loops)} weak edges',
         f'- same-marker horizontal spread: odometry median {np.median(so):.2f} m (max {max(so):.2f}) -> '
         f'pseudo-GT median {np.median(sp):.2f} m (max {max(sp):.2f})',
         f'- presses not used (no tracked frames near the press): {"; ".join(skipped) or "none"}', '',
         '## Loop edges (residual after optimisation)', '', '| marker | loops | kind | inliers | residual t (m) | residual r (deg) |',
         '|---|---|---|---|---|---|']
    for lp, rt, rr in res_rows:
        L.append(f'| {lp["marker"]} | {lp["loop_a"]}-{lp["loop_b"]} | {lp["kind"]} | {lp["inliers"]} | {rt:.3f} | {rr:.2f} |')
    L += ['', '## Distances between marker centres (m)', '', '| pair | distance | twin |', '|---|---|---|']
    for m1, m2 in itertools.combinations(sorted(centre), 2):
        L.append(f'| {m1}-{m2} | {np.linalg.norm(centre[m1] - centre[m2]):.2f} | '
                 f'{"yes" if frozenset((m1, m2)) in twins else ""} |')
    (out / 'report.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('\n'.join(L))


if __name__ == '__main__':
    main()
