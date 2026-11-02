#!/bin/bash
# Reviewer baselines (11-01). New folders only.
# 1. G3 sanity: load a session's own map and replay the same session -> relocalization must still succeed with G3.
# 2. Visual-only baseline with a stricter loop threshold (strict70.yaml), 5F-on and 6F-off.
O=/root/autodl-tmp/visual_baseline/output
E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
cd $E
L5=rgbd_20261030_200516_291_a6335d80; K6=rgbd_20261031_174430_404_9a4207ee
step() { echo "STEP $(date +%H:%M) $*"; }

python3 repeat_runner.py --repeats 4 --parallel 8 --conditions off,filter_v3 --load-map $O/${L5}_V_RGBD_rectified_paced_run01/map.msg \
  $L5 $O/1030light/$L5.manifest.json $O/integrated_wifi_1030light/wifi_data.json $O/exp2/self_5Flight > $O/exp2/self_5Flight.log 2>&1
step "self-map reloc exit $?"
python3 exp2_analyze.py $O/exp2/self_5Flight_report.md $O/exp2/self_5Flight > /dev/null 2>&1

python3 repeat_runner.py --repeats 30 --parallel 15 --conditions original --loop-config strict70.yaml \
  $L5 $O/1030light/$L5.manifest.json $O/integrated_wifi_1030light/wifi_data.json $O/repeats30_strict70_1030light > $O/repeats30_strict70_1030light.log 2>&1
step "strict70 5F exit $?"
python3 eval_vs_pgt.py $O/pseudo_gt_1030light/pseudo_gt.tum $O/pgt_eval/strict70_1030light.md $O/repeats30_strict70_1030light > /dev/null 2>&1
step "strict70 5F eval exit $?"

python3 repeat_runner.py --repeats 10 --parallel 10 --conditions original --loop-config strict70.yaml \
  $K6 $O/1031_6f_dark/$K6.manifest.json $O/integrated_wifi_1031_6f_dark/wifi_data.json $O/repeats10_strict70_1031_6f_dark > $O/repeats10_strict70_1031_6f_dark.log 2>&1
step "strict70 6F dark exit $?"
python3 eval_vs_pgt.py $O/pseudo_gt_1031_6f_dark/pseudo_gt.tum $O/pgt_eval/strict70_1031_6f_dark.md $O/repeats10_strict70_1031_6f_dark > /dev/null 2>&1
step "strict70 6F dark eval exit $?"
step "BASELINES DONE"
