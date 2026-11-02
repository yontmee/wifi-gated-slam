#!/bin/bash
# Part 2, after overnight_1101.sh (PID given as $1) and the v3 build: Exp 2 repeats, gate off vs v3 (relocalization
# also gated). The pilot showed 6F light frames relocalizing into the loaded 5F light map (ungated cross-floor error).
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; L6=rgbd_20261031_173215_821_e98a3019
step() { echo "STEP $(date +%H:%M) $*"; }
while kill -0 $1 2>/dev/null; do sleep 60; done
step "overnight part 1 finished"
[ -f $O/integrated_wifi_v3/build_success.json ] || { step "v3 build missing, stop"; exit 1; }

# 5F light map -> 6F light live
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $L6 $O/1031_6f_light/$L6.manifest.json $O/exp2/wifi_5Flight_6Flight.json $O/exp2/rep_5Flight_to_6Flight > $O/exp2/rep_5Flight_to_6Flight.log 2>&1
step "exp2 5F->6F repeats exit $?"
# reverse: 6F light map -> 5F light live
python3 merge_wifi_data.py $O/integrated_wifi_1031_6f_light/wifi_data.json $O/integrated_wifi_1030light/wifi_data.json $O/exp2/wifi_6Flight_5Flight.json
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L6}_V_RGBD_rectified_paced_run01/map.msg \
  $L5 $O/1030light/$L5.manifest.json $O/exp2/wifi_6Flight_5Flight.json $O/exp2/rep_6Flight_to_5Flight > $O/exp2/rep_6Flight_to_5Flight.log 2>&1
step "exp2 6F->5F repeats exit $?"
python3 exp2_analyze.py $O/exp2/repeats_report.md $O/exp2/rep_5Flight_to_6Flight $O/exp2/rep_6Flight_to_5Flight > /dev/null 2>&1
step "PART2 DONE"
