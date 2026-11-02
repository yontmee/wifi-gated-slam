#!/bin/bash
# waits for the 6F dark pipeline, then: loop-off odometry -> pseudo-GT, and the full Exp 1 (5 sessions)
O=/root/autodl-tmp/visual_baseline/output; E=/root/autodl-tmp/visual_baseline/experiments/integrated_wifi_session
N=rgbd_20261031_174430_404_9a4207ee
until grep -q "PIPELINE OK" /root/autodl-tmp/visual_baseline/pipeline_1031_6f_dark.log; do
  pgrep -f "pipeline_session.sh $N" > /dev/null || { echo "dark pipeline stopped without OK"; exit 1; }
  sleep 30
done
echo "dark pipeline OK"
cd $E
python3 cross_floor_exp1.py exp1_full.json $O/cross_floor_exp1_full > $O/cross_floor_exp1_full.log 2>&1 &
python3 repeat_runner.py --repeats 1 --parallel 1 --conditions off --loop-config no_loop.yaml $N $O/1031_6f_dark/$N.manifest.json $O/integrated_wifi_1031_6f_dark/wifi_data.json $O/odometry_noloop_1031_6f_dark > $O/odometry_noloop_1031_6f_dark.log 2>&1
python3 pgt_build.py /root/autodl-tmp/raw/$N $O/odometry_noloop_1031_6f_dark/off_run01 $O/${N}_V_RGBD_rectified_paced_run01/rectified_camera $O/1031_6f_dark/scene_annotated.json $O/pseudo_gt_1031_6f_dark > $O/pseudo_gt_1031_6f_dark.log 2>&1
echo "dark pgt exit $?"
wait
echo "exp1 full exit $?"
echo AFTER_DARK_DONE
