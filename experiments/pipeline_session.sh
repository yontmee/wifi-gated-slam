#!/bin/bash
# Full server pipeline for one uploaded RGB-D + WiFi session (same steps as used for rgbd_20261030_161540_046_0aaa0588).
# Raw data and earlier outputs are never modified; every step writes a new folder.
#
# usage: bash pipeline_session.sh <session_name> <tag> <stage_dir> <manifest.json> <scene_annotated.json>
#   stage_dir: where parallel_upload.py put the session (it is verified, then moved to /root/autodl-tmp/raw)
set -euo pipefail
NAME=$1; TAG=$2; STAGE=$3; MANIFEST=$4; SCENE=$5
ROOT=/root/autodl-tmp/visual_baseline
RAW=/root/autodl-tmp/raw/$NAME
EXP=$ROOT/experiments/integrated_wifi_session
OUT=$ROOT/output/$TAG
V=$ROOT/output/${NAME}_V_RGBD_rectified_paced_run01
cd $ROOT/scripts

mkdir -p $OUT
cp -n $MANIFEST $OUT/$NAME.manifest.json
cp -n $SCENE $OUT/scene_annotated.json
if [ ! -d $RAW ]; then
  python3 make_upload_manifest.py verify $STAGE/$NAME $OUT/$NAME.manifest.json
  mv $STAGE/$NAME $RAW
fi
python3 make_upload_manifest.py verify $RAW $OUT/$NAME.manifest.json
echo "STEP raw verified"

# rectification needs pyrealsense2, which only the rectify venv has
[ -f $V/summary.json ] || $ROOT/output/rectify_venv/bin/python process_session.py $RAW --manifest $OUT/$NAME.manifest.json --output $V --setup RGBD \
  --rectify-inverse --baseline-m 0.095 --replay-rate 1 --drain-timeout 600 > $OUT/$NAME.console.log 2>&1
echo "STEP V baseline: $(cat $V/summary.json)"

mkdir -p $OUT/wifi_eval
python3 $ROOT/output/1030/wifi_eval/wifi_marker_eval.py $RAW $V $OUT/scene_annotated.json $OUT/wifi_eval > $OUT/wifi_eval/stdout.txt 2>&1
echo "STEP wifi eval done"

GATE=$ROOT/output/integrated_wifi_$TAG
mkdir -p $GATE
[ -f $GATE/wifi_data.json ] || python3 $EXP/prepare_data_session.py $RAW $V $GATE/wifi_data.json
python3 $EXP/run_trials_session.py $NAME $OUT/$NAME.manifest.json $GATE > $GATE/trials.log 2>&1
python3 $EXP/compare_trials.py $RAW $OUT/scene_annotated.json $GATE/trials $GATE/comparison_report.md > /dev/null
echo "STEP gate trials done"

mkdir -p $ROOT/output/method_a_$TAG
python3 $EXP/export_risk_features.py $RAW $V $OUT/scene_annotated.json $ROOT/output/method_a_$TAG/risk_features.csv
python3 make_upload_manifest.py verify $RAW $OUT/$NAME.manifest.json
echo "PIPELINE OK $NAME"
