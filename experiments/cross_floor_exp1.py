"""Experiment 1: cross-floor place confusion (5F vs 6F) and what the WiFi gate does with it (read-only on all inputs).

Every keyframe of one session is used as a query against every keyframe of another session. A pair whose two
sessions are on different floors is a false place match by construction, so its label needs no ground truth.
For reference, pairs within the same floor are labelled with the marker presses (both keyframes within 3 s of a
press: same marker = true revisit, twin markers = twin, other markers = other).

Stages, applied to every query's top-K retrieved keyframes of the other session:
  1. retrieval: TF-IDF bag of words on ORB descriptors (k-means vocabulary built from all sessions). This is an
     offline stand-in for stella's DBoW2 retrieval, not the same vocabulary.
  2. geometric verification: ORB matching (cross-check) + depth of the query -> PnP RANSAC; inliers counted at
     reprojection error 3 px. Pairs with >= 20 / >= 40 inliers are reported (stella needs >= 20 optimised inliers).
  3. WiFi gate: the same rule as wifi_gate.h (keep <= 6 dB, reject >= 12 dB, >= 20 common BSSIDs, otherwise
     'insufficient' = admitted), applied to the signatures stella itself used (integrated_wifi_<tag>/wifi_data.json).
     Jaccard overlap of the BSSID sets is also reported.

usage: python3 cross_floor_exp1.py <config.json> <out_dir>
config: {"sessions": [{"label": "5F_light", "floor": 5, "name": "rgbd_...", "wifi_data": ".../wifi_data.json",
                        "scene": ".../scene_annotated.json"}, ...], "top_k": 5}
"""
import csv
import json
import math
import re
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

cv2.setNumThreads(8)          # leave cores for paced SLAM runs on the same server
OUT_ROOT = Path('/root/autodl-tmp/visual_baseline/output')
RAW_ROOT = Path('/root/autodl-tmp/raw')
N_ORB = 1000
VOCAB = 1000
PRESS_WINDOW = 3.0
SAME_SESSION_MIN_DT = 30.0       # s; within a session, ignore retrieval hits closer in time than this (not revisits)
KEEP, REJECT, MIN_COMMON = 6.0, 12.0, 20


def intrinsics(yaml_path):
    txt = Path(yaml_path).read_text()
    g = lambda k: float(re.search(rf'^\s*{k}:\s*([-\d.eE+]+)', txt, re.M).group(1))
    return np.array([[g('fx'), 0, g('cx')], [0, g('fy'), g('cy')], [0, 0, 1]]), g('depthmap_factor')


def gate(qa, qb):
    """wifi_gate.h evaluate(): returns state, common, mae, jaccard."""
    if not qa['available'] or not qb['available']:
        return 'insufficient', -1, float('nan'), float('nan')
    a, b = qa['rssi'], qb['rssi']
    common = [k for k in a if k in b]
    mae = sum(abs(a[k] - b[k]) for k in common) / len(common) if common else float('nan')
    jac = len(common) / len(set(a) | set(b)) if (a or b) else float('nan')
    if len(common) < MIN_COMMON:
        return 'insufficient', len(common), mae, jac
    if mae <= KEEP:
        return 'retain', len(common), mae, jac
    if mae >= REJECT:
        return 'reject', len(common), mae, jac
    return 'insufficient', len(common), mae, jac


class Session:
    def __init__(self, cfg, orb):
        self.label, self.floor, self.name = cfg['label'], cfg['floor'], cfg['name']
        V = OUT_ROOT / f"{self.name}_V_RGBD_rectified_paced_run01"
        self.rect = V / 'rectified_camera'
        self.K, self.depth_factor = intrinsics(V / 'camera.yaml')
        mask = cv2.imread(str(self.rect / 'mask.png'), 0)
        fn = {}
        with open(V / 'frames.csv') as f:
            for r in csv.DictReader(f):
                fn[round(float(r['timestamp_s']), 4)] = r['frame_filename']
        with open(V / 'keyframes_final.csv') as f:
            kfs = [(int(r['kf_id']), float(r['timestamp_s'])) for r in csv.DictReader(f)]
        self.kf_id = [k for k, _ in kfs]
        self.ts = np.array([t for _, t in kfs])
        self.files = [fn[round(t, 4)] for _, t in kfs]
        wd = json.loads(Path(cfg['wifi_data']).read_text())
        wt = [fr[0] for fr in sorted(wd['frames'])]
        ws = [fr[2] for fr in sorted(wd['frames'])]
        self.sig = []
        for t in self.ts:
            i = bisect_left(wt, t)
            j = min((j for j in (i - 1, i) if 0 <= j < len(wt)), key=lambda j: abs(wt[j] - t))
            if abs(wt[j] - t) > 0.005:
                raise ValueError(f'{self.label}: keyframe {t} has no WiFi frame within 5 ms')
            self.sig.append(wd['signatures'][ws[j]])
        # marker label per keyframe
        with open(RAW_ROOT / self.name / 'session_events.csv') as f:
            ev = list(csv.DictReader(f))
        undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
        presses = sorted((int(e['host_utc_ns']) / 1e9, e['marker_id'], int(e['loop'])) for e in ev
                         if e['event_type'] == 'MARKER' and e['event_id'] not in undone)
        pt = [p[0] for p in presses]
        self.marker = []
        for t in self.ts:
            i = bisect_left(pt, t)
            best = min((abs(pt[j] - t), j) for j in (i - 1, i) if 0 <= j < len(pt)) if pt else (99, -1)
            self.marker.append((presses[best[1]][1], presses[best[1]][2]) if best[0] <= PRESS_WINDOW else None)
        self.twins = {frozenset(p) for p in json.loads(Path(cfg['scene']).read_text(encoding='utf-8')).get('twins', [])}
        self.kp, self.des = [], []
        for fname in self.files:
            img = cv2.imread(str(self.rect / fname), cv2.IMREAD_GRAYSCALE)
            kp, des = orb.detectAndCompute(img, mask)
            self.kp.append(kp)
            self.des.append(des if des is not None else np.zeros((0, 32), np.uint8))
        self._depth = {}

    def depth(self, i):
        if i not in self._depth:
            self._depth[i] = cv2.imread(str(self.rect / self.files[i].replace('rgb/', 'depth/')),
                                        cv2.IMREAD_UNCHANGED).astype(float) / self.depth_factor
        return self._depth[i]


def bits(des):
    return np.unpackbits(des, axis=1).astype(np.float32)


def main():
    cfg = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=False)
    top_k = cfg.get('top_k', 5)
    orb = cv2.ORB_create(N_ORB)
    S = [Session(c, orb) for c in cfg['sessions']]
    for s in S:
        print(f'{s.label}: {len(s.ts)} keyframes, {sum(m is not None for m in s.marker)} near a marker press', flush=True)

    # ---- vocabulary + TF-IDF vectors
    rng = np.random.default_rng(0)
    pool = np.concatenate([d[rng.choice(len(d), min(len(d), 150), replace=False)] for s in S for d in s.des if len(d)])
    pool = bits(pool[rng.choice(len(pool), min(len(pool), 60000), replace=False)])
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, _, centers = cv2.kmeans(pool, VOCAB, None, crit, 1, cv2.KMEANS_PP_CENTERS)
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    hist = {}
    df = np.zeros(VOCAB)
    for si, s in enumerate(S):
        for i, d in enumerate(s.des):
            h = np.zeros(VOCAB)
            if len(d):
                w = [m.trainIdx for m in matcher.match(bits(d), centers)]
                h = np.bincount(w, minlength=VOCAB).astype(float)
            hist[si, i] = h
            df += h > 0
    idf = np.log(len(hist) / (1 + df))
    vec = {}
    for k, h in hist.items():
        v = h / max(h.sum(), 1) * idf
        vec[k] = v / (np.linalg.norm(v) + 1e-12)
    M = {si: np.array([vec[si, i] for i in range(len(s.ts))]) for si, s in enumerate(S)}

    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    def verify(sa, a, sb, b):
        """PnP inliers of query keyframe a (with depth) observed in candidate b."""
        da, db = sa.des[a], sb.des[b]
        if len(da) < 10 or len(db) < 10:
            return 0, 0
        D = sa.depth(a)
        K = sa.K
        obj, img = [], []
        ms = bf.match(da, db)
        for mt in ms:
            u, v = sa.kp[a][mt.queryIdx].pt
            z = D[int(round(v)), int(round(u))]
            if 0.2 < z < 8.0:
                obj.append([(u - K[0, 2]) * z / K[0, 0], (v - K[1, 2]) * z / K[1, 1], z])
                img.append(sb.kp[b][mt.trainIdx].pt)
        if len(obj) < 12:
            return len(ms), 0
        ok, _, _, inl = cv2.solvePnPRansac(np.float32(obj), np.float32(img), sb.K, None, iterationsCount=300,
                                           reprojectionError=3.0, confidence=0.999)
        return len(ms), (len(inl) if ok and inl is not None else 0)

    rows = []
    for qi, sq in enumerate(S):
        for ci, sc in enumerate(S):
            sim = M[qi] @ M[ci].T
            for a in range(len(sq.ts)):
                order = np.argsort(-sim[a])
                picked = []
                for b in order:
                    if qi == ci and abs(sq.ts[a] - sc.ts[b]) < SAME_SESSION_MIN_DT:
                        continue
                    picked.append(b)
                    if len(picked) == top_k:
                        break
                for rank, b in enumerate(picked):
                    if sq.floor != sc.floor:
                        label = 'cross_floor'
                    else:
                        ma, mb = sq.marker[a], sc.marker[b]
                        if ma is None or mb is None:
                            label = 'same_floor_unlabeled'
                        elif ma[0] == mb[0]:
                            label = 'same_marker' if (qi != ci or ma[1] != mb[1]) else 'same_floor_unlabeled'
                        elif frozenset((ma[0], mb[0])) in sq.twins:
                            label = 'twin'
                        else:
                            label = 'other_marker'
                    nm, ninl = verify(sq, a, sc, b)
                    st, common, mae, jac = gate(sq.sig[a], sc.sig[b])
                    rows.append(dict(query=sq.label, cand=sc.label, q_kf=sq.kf_id[a], c_kf=sc.kf_id[b],
                                     q_marker=(sq.marker[a] or ('', ''))[0], c_marker=(sc.marker[b] or ('', ''))[0],
                                     rank=rank, bow=round(float(sim[a, b]), 4), label=label, matches=nm, inliers=ninl,
                                     wifi=st, common=common, mae=round(mae, 2) if mae == mae else '',
                                     jaccard=round(jac, 3) if jac == jac else ''))
            print(f'{sq.label} -> {sc.label} done', flush=True)

    with open(out / 'pairs.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    # ---- report
    L = ['# Experiment 1: cross-floor confusion (offline)', '',
         f'sessions: ' + ', '.join(f'{s.label} ({len(s.ts)} KF)' for s in S),
         f'top-{top_k} retrieval per query keyframe and per candidate session; TF-IDF BoW, vocabulary {VOCAB}; '
         f'PnP inliers at 3 px; WiFi gate keep<={KEEP:g} / reject>={REJECT:g} dB, >= {MIN_COMMON} common BSSIDs', '']

    def table(sel, title):
        L.append(f'## {title}')
        L.append('| label | pairs | BoW score median | inliers >= 20 | inliers >= 40 | WiFi: retain / insufficient / reject '
                 '(all) | WiFi on inliers>=20: retain / insufficient / reject | admitted after gate (inl>=20) | '
                 'common BSSIDs median | MAE median | Jaccard median |')
        L.append('|' + '---|' * 11)
        for lab in ['same_marker', 'twin', 'other_marker', 'cross_floor', 'same_floor_unlabeled']:
            r = [x for x in sel if x['label'] == lab]
            if not r:
                continue
            g20 = [x for x in r if x['inliers'] >= 20]
            c_all, c20 = Counter(x['wifi'] for x in r), Counter(x['wifi'] for x in g20)
            med = lambda k, rr: (np.median([float(x[k]) for x in rr if x[k] != '' and float(x[k]) >= 0])
                                 if any(x[k] != '' and float(x[k]) >= 0 for x in rr) else float('nan'))
            L.append(f"| {lab} | {len(r)} | {med('bow', r):.3f} | {len(g20)} ({100 * len(g20) / len(r):.1f}%) | "
                     f"{sum(x['inliers'] >= 40 for x in r)} | {c_all['retain']} / {c_all['insufficient']} / "
                     f"{c_all['reject']} | {c20['retain']} / {c20['insufficient']} / {c20['reject']} | "
                     f"{c20['retain'] + c20['insufficient']} | {med('common', r):.0f} | {med('mae', r):.1f} | "
                     f"{med('jaccard', r):.2f} |")
        L.append('')

    table(rows, 'all session pairs')
    table([x for x in rows if x['rank'] == 0], 'top-1 retrieval only')
    floor_of = {s.label: s.floor for s in S}
    L.append('## cross-floor pairs by session pair')
    L.append('| query -> candidate | pairs | inliers >= 20 | of those: retain / insufficient / reject | common BSSIDs median | MAE median |')
    L.append('|---|---|---|---|---|---|')
    by = defaultdict(list)
    for x in rows:
        if x['label'] == 'cross_floor':
            by[x['query'], x['cand']].append(x)
    for (q, c), r in sorted(by.items()):
        g = [x for x in r if x['inliers'] >= 20]
        cc = Counter(x['wifi'] for x in g)
        cm = [x['common'] for x in r if x['common'] >= 0]
        ma = [float(x['mae']) for x in r if x['mae'] != '']
        L.append(f"| {q} -> {c} | {len(r)} | {len(g)} | {cc['retain']} / {cc['insufficient']} / {cc['reject']} | "
                 f"{np.median(cm) if cm else float('nan'):.0f} | {np.median(ma) if ma else float('nan'):.1f} |")
    L.append('')
    L.append('## strongest cross-floor geometric matches (top 15 by inliers)')
    L.append('| query | q_kf | q_marker | cand | c_kf | c_marker | inliers | WiFi | common | MAE |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    top = sorted((x for x in rows if x['label'] == 'cross_floor'), key=lambda x: -x['inliers'])[:15]
    for x in top:
        L.append(f"| {x['query']} | {x['q_kf']} | {x['q_marker']} | {x['cand']} | {x['c_kf']} | {x['c_marker']} | "
                 f"{x['inliers']} | {x['wifi']} | {x['common']} | {x['mae']} |")
    (out / 'report.md').write_text('\n'.join(L) + '\n')

    # side-by-side images of the strongest cross-floor matches, for manual checking
    (out / 'top_pairs').mkdir()
    idx = {s.label: s for s in S}
    kfpos = {s.label: {k: i for i, k in enumerate(s.kf_id)} for s in S}
    for n, x in enumerate(top[:8]):
        sa, sb = idx[x['query']], idx[x['cand']]
        ia = cv2.imread(str(sa.rect / sa.files[kfpos[x['query']][x['q_kf']]]))
        ib = cv2.imread(str(sb.rect / sb.files[kfpos[x['cand']][x['c_kf']]]))
        vis = np.hstack([ia, ib])
        cv2.putText(vis, f"{x['query']} KF{x['q_kf']} vs {x['cand']} KF{x['c_kf']}: {x['inliers']} inl, WiFi {x['wifi']} "
                    f"(common {x['common']}, MAE {x['mae']})", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        cv2.imwrite(str(out / 'top_pairs' / f'{n:02d}.jpg'), cv2.resize(vis, None, fx=0.5, fy=0.5),
                    [cv2.IMWRITE_JPEG_QUALITY, 80])
    print('\n'.join(L))


if __name__ == '__main__':
    main()
