"""Data for the paper's teaser and system-figure assets (read-only on all inputs; writes one new folder).

Takes the first wrong relocalization of Exp. 2 (5F-on map, 6F-on live, gate off), finds the gate decision for the
same (live frame, map keyframe) pair in every G3 run, and copies what the figure needs: both pseudo-GT
trajectories, the two RGB images (plus the live depth image), the scan sizes, the RSS values of the live scan.
Every number goes to teaser.json and provenance.md with its source.

usage: python3 teaser_extract.py <out_dir>   (out_dir must not exist)
"""
import csv
import json
import re
import shutil
import sys
from bisect import bisect_left
from pathlib import Path

O = Path('/root/autodl-tmp/visual_baseline/output')
RAW = Path('/root/autodl-tmp/raw')
L5, L6 = 'rgbd_20261030_200516_291_a6335d80', 'rgbd_20261031_173215_821_e98a3019'
EXP = O / 'exp2' / 'rep_5Flight_to_6Flight'           # first batch; the teaser pair comes from here
BATCHES = [EXP, O / 'exp2' / 'rep2_5Flight_to_6Flight']   # both batches of 8 runs per condition
WIFI = O / 'exp2' / 'wifi_5Flight_6Flight.json'
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=False)
prov = ['# Teaser provenance', '']

# 1. wrong relocalizations with the gate off
events = []
off_runs = [r for b in BATCHES for r in sorted(b.glob('off_run*'))]
for r in off_runs:
    for line in (r / 'run.log').read_text().splitlines():
        m = re.search(r'relocalization succeeded \(frame=(\d+), keyframe=(\d+)\)', line)
        if m:
            events.append((f'{r.parent.name}/{r.name}', int(m.group(1)), int(m.group(2))))
runs_off = len(off_runs)
_, frame, kf = events[0]
prov.append(f'- gate off: {len(events)} relocalization events in {len({e[0] for e in events})}/{runs_off} runs '
            f'({", ".join(str(b) for b in BATCHES)}, off_run*/run.log); first: {events[0]}')

# 2. gate decision for the same pair in every G3 run
dec = []
for r in [r for b in BATCHES for r in sorted(b.glob('filter_v3_run*'))]:
    with open(r / 'wifi_gate.csv') as f:
        rows = [x for x in csv.DictReader(f) if x['mode'] == 'reloc_filter'
                and int(x['query_kf_id']) == frame and int(x['cand_kf_id']) == kf]
    if rows:
        x = rows[0]
        dec.append(dict(run=r.name, decision=x['decision'], reason=x['reason'], common=int(x['common_bssids']),
                        qt=float(x['query_timestamp_s']), ct=float(x['cand_timestamp_s']),
                        qns=int(x['query_host_utc_ns']), cns=int(x['cand_host_utc_ns'])))
runs_g3 = sum(len(list(b.glob('filter_v3_run*'))) for b in BATCHES)
assert dec and len({(d['decision'], d['reason'], d['common']) for d in dec}) == 1, dec
d0 = dec[0]
prov.append(f'- G3: pair (frame {frame}, keyframe {kf}) checked in {len(dec)}/{runs_g3} runs, every time '
            f'{d0["decision"]} / {d0["reason"]}, common BSSIDs {d0["common"]} (filter_v3_run*/wifi_gate.csv of '
            f'both batches); G3 relocalizations in all runs: '
            f'{sum("relocalization succeeded" in (r / "run.log").read_text() for b in BATCHES for r in b.glob("filter_v3_run*"))}')

# 3. scan sizes from the merged WiFi index used by the runs
w = json.loads(WIFI.read_text())
by_t = {f[0]: f[2] for f in w['frames']}
sq, sc = w['signatures'][by_t[d0['qt']]], w['signatures'][by_t[d0['ct']]]
common = sorted(set(sq['rssi']) & set(sc['rssi']))
assert len(common) == d0['common']
prov.append(f'- scans ({WIFI}): live |S_q| = {len(sq["rssi"])}, map |S_c| = {len(sc["rssi"])}, common {len(common)}')


# 4. images: raw frames whose host time equals the gate timestamps
def frame_file(session, ns):
    with open(RAW / session / 'camera' / 'frames.csv') as f:
        for x in csv.DictReader(f):
            if int(x['host_utc_ns']) == ns:
                return RAW / session / 'camera', x
    raise KeyError(ns)


camq, xq = frame_file(L6, d0['qns'])
camc, xc = frame_file(L5, d0['cns'])
shutil.copy(camq / xq['frame_filename'], out / 'live_rgb.png')
shutil.copy(camq / xq['depth_filename'], out / 'live_depth.png')
shutil.copy(camc / xc['frame_filename'], out / 'map_rgb.png')
prov.append(f'- images: live {L6}/camera/{xq["frame_filename"]} (+ {xq["depth_filename"]}), '
            f'map {L5}/camera/{xc["frame_filename"]}')
# a second map keyframe for the system figure: the map keyframe closest in time to 60 s after keyframe kf
with open(O / f'{L5}_V_RGBD_rectified_paced_run01' / 'keyframes_final.csv') as f:
    kfs = sorted(float(x['timestamp_s']) for x in csv.DictReader(f))
t2 = kfs[min(bisect_left(kfs, d0['ct'] + 60), len(kfs) - 1)]
with open(RAW / L5 / 'camera' / 'frames.csv') as f:
    x2 = min(csv.DictReader(f), key=lambda x: abs(int(x['host_utc_ns']) / 1e9 - t2))
shutil.copy(RAW / L5 / 'camera' / x2['frame_filename'], out / 'map_rgb2.png')
prov.append(f'- second map keyframe image: {L5}/camera/{x2["frame_filename"]}')

# 5. pseudo ground truth of both sessions, and the positions of the two frames in them
for name, sub in (('pgt_5F.tum', 'pseudo_gt_1030light'), ('pgt_6F.tum', 'pseudo_gt_1031_6f_light')):
    shutil.copy(O / sub / 'pseudo_gt.tum', out / name)
prov.append('- trajectories: pseudo_gt_1030light/pseudo_gt.tum, pseudo_gt_1031_6f_light/pseudo_gt.tum')

# 6. the 6F walk as tracked inside the 5F map by the first gate-off run (the wrong-floor trajectory)
wrong_run = EXP / events[0][0].split('/')[1]
shutil.copy(wrong_run / 'frame_trajectory.tum', out / 'wrong_floor_track.tum')
# the map's own trajectory (same coordinate frame as the loaded map), to bring the 5F pseudo-GT into that frame
map_run = O / f'{L5}_V_RGBD_rectified_paced_run01'
shutil.copy(map_run / 'frame_trajectory.tum', out / 'map_track.tum')
prov.append(f'- wrong-floor trajectory: {wrong_run}/frame_trajectory.tum; map frame: {map_run}/frame_trajectory.tum')

# 7. offline ORB + RANSAC matches between the two images (illustration of "vision says same place";
#    stella's own relocalization uses BoW matching + PnP, not this)
import cv2  # noqa: E402
import numpy as np  # noqa: E402
ia, ib = cv2.imread(str(out / 'live_rgb.png'), 0), cv2.imread(str(out / 'map_rgb.png'), 0)
orb = cv2.ORB_create(2000)
ka, da = orb.detectAndCompute(ia, None)
kb, db = orb.detectAndCompute(ib, None)
mm = [a for a, b in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2) if a.distance < 0.8 * b.distance]
pa = np.float32([ka[m.queryIdx].pt for m in mm]); pb = np.float32([kb[m.trainIdx].pt for m in mm])
cv2.setRNGSeed(0)
_, mask = cv2.findFundamentalMat(pa, pb, cv2.FM_RANSAC, 1.5, 0.999)
inl = mask.ravel().astype(bool)
np.savetxt(out / 'orb_inliers.csv', np.hstack([pa[inl], pb[inl]]), delimiter=',', fmt='%.1f',
           header='xa,ya,xb,yb', comments='')
prov.append(f'- ORB (2000 features, ratio test 0.8) + fundamental-matrix RANSAC (1.5 px): {len(mm)} matches, '
            f'{int(inl.sum())} inliers (offline illustration)')

# 8. a true same-place revisit of the live frame on 6F: the frame of another lap nearest in pseudo-GT position
#    (at least 60 s apart), and the gate decision for (live, revisit) computed with the same rule
p6 = np.loadtxt(out / 'pgt_6F.tum')
iq = int(np.argmin(np.abs(p6[:, 0] - d0['qt'])))
far = np.abs(p6[:, 0] - d0['qt']) > 60
dist = np.linalg.norm(p6[:, 1:4] - p6[iq, 1:4], axis=1)
dist[~far] = np.inf
times = sorted(by_t)
cand = [k for k in np.argsort(dist)[:200] if p6[k, 0] in by_t]   # pgt stamps are frame stamps
ir = cand[0]
sr = w['signatures'][by_t[p6[ir, 0]]]


def gate(a, b, keep=6., rej=12., m=20):
    com = [k for k in a if k in b]
    if len(com) < m:
        return ('reject' if len(a) >= m and len(b) >= m else 'admit'), len(com), None
    mae = sum(abs(a[k] - b[k]) for k in com) / len(com)
    return ('reject' if mae >= rej else 'admit'), len(com), mae


g_rev = gate(sq['rssi'], sr['rssi'])
g_map = gate(sq['rssi'], sc['rssi'])
assert g_map[0] == d0['decision'] and g_map[1] == d0['common']
prov.append(f'- same-place revisit on 6F: pgt time {p6[ir, 0]:.3f}, {dist[ir]:.2f} m from the live frame, '
            f'{abs(p6[ir, 0] - d0["qt"]):.0f} s apart; scan {len(sr["rssi"])} BSSIDs, common {g_rev[1]}, '
            f'MAE {g_rev[2]:.1f} dB -> {g_rev[0]} (same rule as the gate)')
union = sorted(set(sq['rssi']) | set(sr['rssi']) | set(sc['rssi']),
               key=lambda k: (-sq['rssi'].get(k, -200), -sr['rssi'].get(k, -200), -sc['rssi'].get(k, -200)))
# columns are anonymous indices; BSSIDs themselves are not exported
(out / 'barcode.json').write_text(json.dumps(dict(
    live=[sq['rssi'].get(k) for k in union], revisit=[sr['rssi'].get(k) for k in union],
    map=[sc['rssi'].get(k) for k in union],
    revisit_common=g_rev[1], revisit_mae=g_rev[2], revisit_decision=g_rev[0], revisit_dist_m=float(dist[ir]),
    map_common=g_map[1], map_decision=g_map[0])))

info = dict(frame=frame, keyframe=kf, orb_matches=len(mm), orb_inliers=int(inl.sum()), off_events=len(events), off_runs_with_event=len({e[0] for e in events}),
            off_runs=runs_off, g3_checked=len(dec), g3_runs=runs_g3, decision=d0['decision'], reason=d0['reason'],
            common=d0['common'], live_scan=len(sq['rssi']), map_scan=len(sc['rssi']), live_t=d0['qt'], map_t=d0['ct'],
            live_rssi_top=sorted(sq['rssi'].values(), reverse=True)[:12])
(out / 'teaser.json').write_text(json.dumps(info, indent=1))
(out / 'provenance.md').write_text('\n'.join(prov) + '\n')
print('\n'.join(prov))
print(json.dumps(info))
