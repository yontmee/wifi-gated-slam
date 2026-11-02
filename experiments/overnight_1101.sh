#!/bin/bash
# Overnight queue 10-31 -> 11-01. Every step writes new folders only; a failed step is logged and the queue moves on.
# Progress markers (STEP ...) go to output/overnight_1101.log.
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; D5=rgbd_20261030_161540_046_0aaa0588
L6=rgbd_20261031_173215_821_e98a3019; K6=rgbd_20261031_174430_404_9a4207ee
step() { echo "STEP $(date +%H:%M) $*"; }

# 0. wait for the v1/v2 check repeats (by PID, passed as arguments)
for p in "$@"; do while kill -0 $p 2>/dev/null; do sleep 30; done; done
step "v2check finished"
python3 eval_vs_pgt.py $O/pseudo_gt_1030light/pseudo_gt.tum $O/pgt_eval/v2check_1030light.md $O/v2check_1030light > /dev/null 2>&1; step "v2check 5F eval exit $?"
python3 eval_vs_pgt.py $O/pseudo_gt_1031_6f_light/pseudo_gt.tum $O/pgt_eval/v2check_1031_6f_light.md $O/v2check_1031_6f_light > /dev/null 2>&1; step "v2check 6F eval exit $?"

# 1. Exp 2 pilot: 5F map loaded, then a 6F session (gate off: shows whether stella relocalises into the other floor)
python3 merge_wifi_data.py $O/integrated_wifi_1030light/wifi_data.json $O/integrated_wifi_1031_6f_light/wifi_data.json $O/exp2/wifi_5Flight_6Flight.json
python3 merge_wifi_data.py $O/integrated_wifi_1030/wifi_data.json $O/integrated_wifi_1031_6f_dark/wifi_data.json $O/exp2/wifi_5Fday_6Fdark.json
python3 repeat_runner.py --repeats 1 --parallel 3 --conditions off,filter,filter_v2 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $L6 $O/1031_6f_light/$L6.manifest.json $O/exp2/wifi_5Flight_6Flight.json $O/exp2/pilot_5Flight_to_6Flight > $O/exp2/pilot_5Flight_to_6Flight.log 2>&1 &
P1=$!
python3 repeat_runner.py --repeats 1 --parallel 3 --conditions off,filter,filter_v2 --load-map $O/${D5}_V_RGBD_rectified_paced_run01/map.msg \
  $K6 $O/1031_6f_dark/$K6.manifest.json $O/exp2/wifi_5Fday_6Fdark.json $O/exp2/pilot_5Fday_to_6Fdark > $O/exp2/pilot_5Fday_to_6Fdark.log 2>&1 &
P2=$!
wait $P1; a=$?; wait $P2; b=$?
python3 exp2_analyze.py $O/exp2/pilot_report.md $O/exp2/pilot_5Flight_to_6Flight $O/exp2/pilot_5Fday_to_6Fdark > /dev/null 2>&1
step "EXP2 PILOT DONE exit $a $b"

# 2. 6F light repeats, four conditions interleaved (false-loop rate and ATE on 6F)
python3 repeat_runner.py --repeats 15 --parallel 15 --conditions original,off,filter,filter_v2 \
  $L6 $O/1031_6f_light/$L6.manifest.json $O/integrated_wifi_1031_6f_light/wifi_data.json $O/repeats15_1031_6f_light > $O/repeats15_1031_6f_light.log 2>&1
step "6F light repeats exit $?"
python3 eval_vs_pgt.py $O/pseudo_gt_1031_6f_light/pseudo_gt.tum $O/pgt_eval/repeats15_1031_6f_light.md $O/repeats15_1031_6f_light > /dev/null 2>&1
step "6F light eval exit $?"

# 3. 6F dark repeats
python3 repeat_runner.py --repeats 10 --parallel 15 --conditions original,off,filter,filter_v2 \
  $K6 $O/1031_6f_dark/$K6.manifest.json $O/integrated_wifi_1031_6f_dark/wifi_data.json $O/repeats10_1031_6f_dark > $O/repeats10_1031_6f_dark.log 2>&1
step "6F dark repeats exit $?"
python3 eval_vs_pgt.py $O/pseudo_gt_1031_6f_dark/pseudo_gt.tum $O/pgt_eval/repeats10_1031_6f_dark.md $O/repeats10_1031_6f_dark > /dev/null 2>&1
step "6F dark eval exit $?"
step "OVERNIGHT DONE"
