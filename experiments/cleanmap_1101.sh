#!/bin/bash
# Rerun every experiment that loaded the 5F-on map, on a clean 5F-on map (11-01 evening).
# The earlier map (<L5>_V_RGBD_rectified_paced_run01/map.msg) was built by a V run that accepted the known false loop
# (KF87 -> KF36, 50 Sim(3) inliers; 14 accepted loops, map folded). Clean map: repeats30_1030light/original_run01,
# the same unmodified build, 1 true loop, ATE 0.043 m. Same commands as before otherwise; new folders only.
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; K5=rgbd_20261030_201239_399_7384e31c; D5=rgbd_20261030_161540_046_0aaa0588
L6=rgbd_20261031_173215_821_e98a3019
MAP=$O/repeats30_1030light/original_run01/map.msg
C=$O/exp2c
mkdir -p $C
step() { echo "STEP $(date +%H:%M) $*"; }

# Exp. 2: 5F-on map -> 6F-on live, 16 runs per condition
python3 repeat_runner.py --repeats 16 --parallel 16 --conditions off,filter_v3 --load-map $MAP \
  $L6 $O/1031_6f_light/$L6.manifest.json $O/exp2/wifi_5Flight_6Flight.json $C/rep_5Flight_to_6Flight > $C/rep_5Flight_to_6Flight.log 2>&1
step "exp2 5F->6F exit $?"
python3 exp2_analyze.py $C/rep_5Flight_to_6Flight_report.md $C/rep_5Flight_to_6Flight > /dev/null 2>&1

# self-map check: 5F-on map, replay 5F-on
python3 repeat_runner.py --repeats 4 --parallel 8 --conditions off,filter_v3 --load-map $MAP \
  $L5 $O/1030light/$L5.manifest.json $O/integrated_wifi_1030light/wifi_data.json $C/self_5Flight > $C/self_5Flight.log 2>&1
step "self-map exit $?"
python3 exp2_analyze.py $C/self_5Flight_report.md $C/self_5Flight > /dev/null 2>&1

# Exp. 3 directions that loaded the 5F-on map
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $MAP \
  $K5 $O/1030dark/$K5.manifest.json $O/exp2/wifi_5Flight_5Fdark.json $C/same_5Flight_to_5Fdark > $C/same_5Flight_to_5Fdark.log 2>&1
step "5F on->off exit $?"
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $MAP \
  $D5 $O/1030/$D5.manifest.json $O/exp2/wifi_5Flight_5Fday.json $C/same_5Flight_to_5Fday > $C/same_5Flight_to_5Fday.log 2>&1
step "5F on->day exit $?"
python3 exp2_analyze.py $C/samefloor_report.md $C/same_5Flight_to_5Fdark $C/same_5Flight_to_5Fday > /dev/null 2>&1
python3 reloc_gate_distance.py $O/pseudo_gt_1030light $O/pseudo_gt_1030dark $C/same_5Flight_to_5Fdark/filter_v3_run01/wifi_gate.csv $C/reloc_distance_5F.md $C/rows_5Flight_5Fdark.csv > /dev/null 2>&1
python3 reloc_gate_distance.py $O/pseudo_gt_1030light $O/pseudo_gt_1030day $C/same_5Flight_to_5Fday/filter_v3_run01/wifi_gate.csv $C/reloc_distance_5Flight_day.md $C/rows_5Flight_5Fday.csv > /dev/null 2>&1
step "CLEANMAP DONE"
