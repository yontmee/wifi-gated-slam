#!/bin/bash
# Same-floor relocalization, closer lighting: 5F day map -> 5F light live, and 5F light map -> 5F day live. Gate off vs v3.
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; D5=rgbd_20261030_161540_046_0aaa0588
step() { echo "STEP $(date +%H:%M) $*"; }
python3 merge_wifi_data.py $O/integrated_wifi_1030/wifi_data.json $O/integrated_wifi_1030light/wifi_data.json $O/exp2/wifi_5Fday_5Flight.json
python3 merge_wifi_data.py $O/integrated_wifi_1030light/wifi_data.json $O/integrated_wifi_1030/wifi_data.json $O/exp2/wifi_5Flight_5Fday.json
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${D5}_V_RGBD_rectified_paced_run01/map.msg \
  $L5 $O/1030light/$L5.manifest.json $O/exp2/wifi_5Fday_5Flight.json $O/exp2/same_5Fday_to_5Flight > $O/exp2/same_5Fday_to_5Flight.log 2>&1
step "5F day->light exit $?"
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $D5 $O/1030/$D5.manifest.json $O/exp2/wifi_5Flight_5Fday.json $O/exp2/same_5Flight_to_5Fday > $O/exp2/same_5Flight_to_5Fday.log 2>&1
step "5F light->day exit $?"
python3 exp2_analyze.py $O/exp2/samefloor2_report.md $O/exp2/same_5Fday_to_5Flight $O/exp2/same_5Flight_to_5Fday > /dev/null 2>&1
python3 reloc_gate_distance.py $O/pseudo_gt_1030day $O/pseudo_gt_1030light $O/exp2/same_5Fday_to_5Flight/filter_v3_run01/wifi_gate.csv $O/exp2/reloc_distance_5Fday_light.md > /dev/null 2>&1
python3 reloc_gate_distance.py $O/pseudo_gt_1030light $O/pseudo_gt_1030day $O/exp2/same_5Flight_to_5Fday/filter_v3_run01/wifi_gate.csv $O/exp2/reloc_distance_5Flight_day.md > /dev/null 2>&1
step "SAMEFLOOR2 DONE"
