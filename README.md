# WiFi-gated loop closure and relocalization for RGB-D visual SLAM

Code and data for the paper *WiFi-Gated Loop Closure and Relocalization for RGB-D Visual SLAM in Buildings with
Look-Alike Floors*.

In buildings whose floors share one layout, a visual SLAM system can accept a geometrically verified loop or a
relocalization that joins two different floors, or two look-alike places on one floor. The gate compares the WiFi
RSS scans of the two keyframes and can veto the candidate. The gate runs before loop verification and
relocalization pose estimation in [stella_vslam](https://github.com/stella-cv/stella_vslam). The FYP-I thesis
*When Floors Look Alike: A WiFi Gate Against False Loops and Wrong-Floor Merges in Visual SLAM* also
evaluates the gate before global-loop registration in RTAB-Map. The [RTAB-Map guide](rtabmap/README.md)
covers the integration and the corresponding thesis results.

**Gate rule (G2)**, applied to two scans with RSS in dBm:

| condition | decision |
|---|---|
| either keyframe has no recent scan | admit (the system falls back to the visual baseline) |
| >= 20 common BSSIDs and mean absolute RSS difference >= 12 dB | reject |
| < 20 common BSSIDs and both scans hold >= 20 BSSIDs (disjoint access-point sets) | reject |
| otherwise | admit |

## Repository layout

| path | content |
|---|---|
| `patches/0001-observation-only-loop-trace.patch` | logging of loop candidates for the baseline; does not change any decision |
| `patches/0002-wifi-gate.patch` | the gate (`experimental_wifi_gate.h`) and its two hooks in `loop_detector.cc` and `relocalizer.cc` |
| `gate/` | the gate header, its unit test (C++ decisions against the Python reference on recorded scans), runner build |
| `src/` | `run_session`, the frame-by-frame session runner |
| `scripts/` | toolchain build (`build.sh`), gate build (`build_gate.sh`), session preparation and checks |
| `experiments/` | the scripts the experiments were run with, as run (they hold our server paths) |
| `analysis/` | Exp. 1 from the released data alone: per-pair features and the threshold sweep |
| `capture/` | recording tools: D455 color + aligned depth, WiFi scans on the same clock, route markers (Windows) |
| `data/` | per-session WiFi, trajectories and pseudo ground truth; Exp. 1 pairs; result tables (below) |
| `third_party/SERVER_VERSIONS.lock` | exact versions of stella_vslam, FBoW, g2o, the vocabulary and system packages we built with |
| `rtabmap/` | RTAB-Map 0.24.2 patch, build, replay, and analysis |
| `data/rtabmap/` | RTAB-Map per-run results for thesis Table 5.2 and pair totals from Appendix C |

stella_vslam is pinned to commit `e445b5452535e781fdf6777ec33a06f5f8f5e416`.

## Build (Ubuntu 22.04)

```bash
bash scripts/build.sh        # dependencies, g2o, FBoW, stella_vslam + patch 0001, run_session (baseline)
bash scripts/build_gate.sh   # copy of that tree + patch 0002 -> output/wifi_gate/
```

Check the gate against recorded decisions:

```bash
gunzip -k data/sessions/5F_light/wifi.json.gz
LD_LIBRARY_PATH=output/wifi_gate/install/lib:output/toolchain/install/lib \
  output/wifi_gate/runner-build/test_wifi_gate data/sessions/5F_light/wifi.json
```

Running SLAM with the gate (`run_session` options as in `experiments/repeat_runner.py`):

| variable | value |
|---|---|
| `STELLA_WIFI_MODE` | `off` (baseline behaviour), `observe` (log only), `filter` (veto) |
| `STELLA_WIFI_DISJOINT` | `1`: the disjoint-set rule (G2); `0`: RSS rule only (G1) |
| `STELLA_WIFI_RELOC` | `1`: also veto relocalization candidates |
| `STELLA_WIFI_DATA` | the session's `wifi.json` (for relocalization into another session's map, the merged file in `data/reloc_wifi/`) |
| `STELLA_WIFI_AUDIT` | CSV that receives every gate decision |

## Reproduce Exp. 1 (Table III and the sensitivity analysis)

Needs Python 3 and NumPy only.

```bash
python analysis/exp1_features.py data 56 features_56.csv   # 5F/6F: 190 cross-floor / 2,733 same-place pairs
python analysis/exp1_features.py data 4f features_4f.csv   # with the held-out 4F sessions
mkdir -p mine && mv features_56.csv features_4f.csv mine/
python analysis/exp1_sweep.py mine exp1_sweep.md
```

Both feature files are byte-identical to `data/exp1/features_*.csv`, and `exp1_sweep.md` is the table behind the
paper: G2 rejects 173 of 190 cross-floor pairs and none of 2,733 same-place pairs (61 of 69 on 4F). The pair lists
with their PnP inlier counts are in `data/exp1/pairs_*.csv.gz` (from `experiments/cross_floor_exp1.py`), and the
CosPlace / EigenPlaces descriptor similarities of the same pairs in `data/exp1/sim_*.csv`.

## Data

The per-session data include eight recordings made on three floors of one building with a chest-height
RealSense D455 and a laptop scanning WiFi. The labels are `5F_day`, `5F_light` (5F-on), `5F_dark` (5F-off),
`6F_light`, `6F_dark`, `4F_A`, `4F_B`, and `4F_dark`. The RTAB-Map result tables cover the thesis's
eleven-session experiment, which also uses 5F-on2, 6F-on2, and 4F-C.

`data/sessions/<label>/`

| file | content |
|---|---|
| `wifi.json.gz` | the gate's input: every scan (`signatures`: BSSID -> RSS), the scan each camera frame uses (`frames`: timestamp s, timestamp ns, scan index), gate parameters, and reference decisions (`expected`) for the unit test |
| `pseudo_gt.tum.gz` | pseudo ground truth per frame (TUM format), built from the loop structure of the route (see the paper's evaluation protocol) |
| `marker_positions.csv`, `loop_edges.csv` | route markers per lap, and the loop constraints used for the pseudo ground truth |
| `v_keyframe_trajectory.tum`, `v_frame_trajectory.tum.gz`, `v_keyframes_final.csv` | the visual baseline V on that session (the reference build used for Exp. 1) |
| `v_accepted_loops.csv` | loops V accepted |

`data/reloc_wifi/` holds the two-session WiFi files of the relocalization runs, `data/tables/` the per-run result
tables behind the figures (ATE per repeat, gate decisions against distance to the pseudo ground truth).

The stella_vslam release asset `wifi-gated-slam-runs-v1.tar` contains per-run trajectories, accepted loops
and gate decisions (about 390 MB). The RTAB-Map CSVs provide aggregate metrics for each run.

**Anonymisation.** BSSIDs are replaced by keyed pseudo-MACs: the first five bytes are an HMAC-SHA256 of the real
first five bytes under a key that is not published (with the locally-administered bit set, so they are never real
vendor addresses); the last byte is kept. One real BSSID always maps to the same pseudo-MAC in every session, and
the BSSIDs of one access point still share a prefix, so every comparison in the paper gives the same result. SSIDs
were never stored. Camera images are not released.

## License

Code: BSD 2-Clause (`LICENSE`), as stella_vslam. Data in `data/`: CC BY 4.0 (`DATA_LICENSE.md`).
