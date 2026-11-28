# RTAB-Map experiments

This directory contains the implementation used for the second backbone in §3.5 of *When Floors Look Alike*.
The patch inserts a callback after RTAB-Map chooses its highest global-loop hypothesis and before visual
registration. The gate uses the recorded timestamp-to-WiFi association. Proximity closures are logged
separately. The upstream version is [RTAB-Map 0.24.2](https://github.com/introlab/rtabmap/releases/tag/0.24.2),
commit `8cd2f81a735722402d1e220147c4e83a1a746eaf`.

## Check the thesis results

From the repository root, run `python3 rtabmap/summarize.py`. It recomputes Table 5.2 from the
[per-run CSVs](../data/rtabmap) using the metrics produced by `evaluate_runs.py`.

| Condition | Cross-floor runs with a wrong-floor global constraint | Affected ordered pairs | Selected repeats | Reopened orders | Same-floor runs connected |
|---|---:|---:|---:|---:|---:|
| V-off | 16/240 | 7/80 | 46/70 | 7/20 | 68/90 |
| G2 | 3/240 | 2/80 | 11/70 | 0/20 | 65/90 |
| Cascade | 0/240 | 0/80 | 0/70 | 0/20 | 63/90 |

The cross-floor matrix uses three repeats for each of 80 ordered session pairs. The exact McNemar test
uses the pair as the unit. V-off versus G2 has 5 versus 0 discordant pairs (`p = 0.0625`), and V-off
versus the cascade has 7 versus 0 (`p = 0.015625`). The selected repeats add ten runs per condition to
the seven pairs that failed with V-off in the initial matrix. The reopened orders use eleven sessions.

`appendix-c-pairs.csv` transcribes the failing-pair counts in thesis Table C.2. The appendix reports
65, 15, and 0 wrong-floor runs in 1,040 runs per condition, with 9, 4, and 0 affected pairs out of 80.
It reports exact pair-level `p = 0.125` for G2 and `p = 0.00390625` for the cascade against V-off.
The archived Table 5.2 run exports do not include the additional 730 runs per condition. The cascade
was devised after inspecting these sessions, and one extension run accepted a false loop within one floor.

## Build and check the gate

Use Ubuntu 22.04 and install the core development dependencies.

```bash
sudo apt-get install build-essential cmake curl patch libopencv-dev libpcl-dev libsqlite3-dev
bash rtabmap/build.sh

python3 rtabmap/prepare_session.py data/sessions/5F_light/wifi.json.gz output/rtabmap-test/5F_light
output/rtabmap/replay-gated/rtab_replay \
  --sessions output/rtabmap-test/5F_light \
  --test-gate output/rtabmap-test/5F_light/expected.txt
```

The build checks the source archive SHA-256 and installs stock and gated RTAB-Map in separate prefixes.
The WiFi check uses the released anonymised scans and expected stella_vslam decisions. It runs without
camera images. Set `JOBS` to change build parallelism.

## Replay RGB-D sessions

Image-based replay requires the rectified RGB-D PNGs, `camera.yaml`, `frames.csv`, and the matching WiFi
JSON for each session. Prepare them with the main repository's rectification and session tools. The
original camera images and raw RTAB-Map databases are outside the release. Use image paths without whitespace.

```bash
python3 rtabmap/prepare_session.py first/wifi.json output/inputs/first --stella-run first/rectified-run
python3 rtabmap/prepare_session.py second/wifi.json output/inputs/second --stella-run second/rectified-run

replay=output/rtabmap/replay-gated/rtab_replay
"$replay" --sessions output/inputs/first --out output/map-first \
  --mode off --write-odom-cache 1 --all-graph 1
"$replay" --sessions output/inputs/second --wifi-extra output/inputs/first \
  --out output/pair-g2 --init-db output/map-first/map.db --mode g2 --all-graph 1
```

The second command copies and reopens the database in a new process. For matched comparisons, precompute
each session's odometry once with `--write-odom-cache 1` and use `--odom cache` in the comparison runs.
Use the same `--phase k/n` across conditions when varying the timestamp sampling phase between repeats.

| Condition | Replay executable and mode |
|---|---|
| V | `replay-stock/rtab_replay --mode off` |
| V-off | `replay-gated/rtab_replay --mode off` (logs decisions while admitting hypotheses) |
| G1 | Gated build with `--mode g1` (RSS rule) |
| G2 | Gated build with `--mode g2` (RSS and low-overlap rules) |
| Cascade | Gated build with `--mode casc` (G2 plus the learned fallback) |

`evaluate_runs.py <run-root> --reference-root <reference-root>` takes a directory of replay runs and
uses NumPy. Provide the eleven marker-aligned reference trajectories as
`<reference-root>/pseudo_gt_<tag>/{marker_positions.csv,pseudo_gt.tum}`, with the tag names in the script's
`SESS` map. It uses the global constraints for the main failure counts and scores proximity links separately.

### Cascade

This mode needs the [Doppelgangers++ implementation](https://github.com/doppelgangers25/doppelgangers-plusplus)
at `f58d86ab6de1ee177ebcabefd444fb86b02297f9`, its dependencies, a CUDA device, and the upstream
`checkpoint-dg+visym.pth` weights. With that environment active, run the scorer in a separate terminal.

```bash
python3 rtabmap/dpp_server.py --port 9101 --source /path/to/doppelgangers-plusplus \
  --checkpoint /path/to/checkpoint-dg+visym.pth output/inputs/first output/inputs/second
```

Then run the pair with `DPP_PORT=9101` and `--mode casc`, using a new output directory. The replay
queries the local scorer for above-threshold hypotheses when radio evidence is insufficient, and vetoes
scores below 0.8. Table 5.5 is a separate offline analysis over logged hypotheses.
