#!/bin/bash
# Exp 2 extension (11-01 evening): 8 more runs per condition of 5F light map -> 6F light live, same command as
# overnight_1101_part2.sh, into a new folder. The report combines both batches (16 vs 16).
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; L6=rgbd_20261031_173215_821_e98a3019
step() { echo "STEP $(date +%H:%M) $*"; }

python3 repeat_runner.py --repeats 8 --parallel 16 --conditions off,filter_v3 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $L6 $O/1031_6f_light/$L6.manifest.json $O/exp2/wifi_5Flight_6Flight.json $O/exp2/rep2_5Flight_to_6Flight > $O/exp2/rep2_5Flight_to_6Flight.log 2>&1
step "exp2 5F->6F second batch exit $?"
python3 exp2_analyze.py $O/exp2/rep16_5Flight_to_6Flight_report.md $O/exp2/rep_5Flight_to_6Flight $O/exp2/rep2_5Flight_to_6Flight > /dev/null 2>&1
step "analyze exit $?"
step "EXP2 MORE DONE"
