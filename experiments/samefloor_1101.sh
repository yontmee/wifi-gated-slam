#!/bin/bash
# Same-floor relocalization check for v3: does the WiFi veto on relocalization candidates block CORRECT relocalization?
# Map of a floor loaded, live session of the SAME floor (other lighting). Gate off vs v3. New folders only.
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; K5=rgbd_20261030_201239_399_7384e31c
L6=rgbd_20261031_173215_821_e98a3019; K6=rgbd_20261031_174430_404_9a4207ee
step() { echo "STEP $(date +%H:%M) $*"; }
python3 merge_wifi_data.py $O/integrated_wifi_1030light/wifi_data.json $O/integrated_wifi_1030dark/wifi_data.json $O/exp2/wifi_5Flight_5Fdark.json
python3 merge_wifi_data.py $O/integrated_wifi_1031_6f_light/wifi_data.json $O/integrated_wifi_1031_6f_dark/wifi_data.json $O/exp2/wifi_6Flight_6Fdark.json
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $K5 $O/1030dark/$K5.manifest.json $O/exp2/wifi_5Flight_5Fdark.json $O/exp2/same_5Flight_to_5Fdark > $O/exp2/same_5Flight_to_5Fdark.log 2>&1
step "same-floor 5F exit $?"
python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L6}_V_RGBD_rectified_paced_run01/map.msg \
  $K6 $O/1031_6f_dark/$K6.manifest.json $O/exp2/wifi_6Flight_6Fdark.json $O/exp2/same_6Flight_to_6Fdark > $O/exp2/same_6Flight_to_6Fdark.log 2>&1
step "same-floor 6F exit $?"
python3 exp2_analyze.py $O/exp2/samefloor_report.md $O/exp2/same_5Flight_to_5Fdark $O/exp2/same_6Flight_to_6Fdark > /dev/null 2>&1
step "SAMEFLOOR DONE"
