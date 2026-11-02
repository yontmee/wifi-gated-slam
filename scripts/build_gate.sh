#!/usr/bin/env bash
# Build the WiFi-gated stella_vslam next to the baseline: copies vendor/stella_vslam (upstream + patch 0001, as left
# by scripts/build.sh), applies patch 0002 to the copy, and installs it to output/wifi_gate/install together with
# run_session and test_wifi_gate. The baseline tree and its install are not touched.
# Same CMake options as the builds used in the paper. Run scripts/build.sh first.
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
VENDOR=${VENDOR:-$ROOT/vendor/stella_vslam}
BASE=${TOOLCHAIN:-$ROOT/output/toolchain/install}      # g2o, FBoW and the baseline stella_vslam from build.sh
OUT=${GATE_OUT:-$ROOT/output/wifi_gate}
JOBS=${JOBS:-2}
test ! -e "$OUT" || { echo "$OUT exists; remove it or set GATE_OUT" >&2; exit 1; }
mkdir -p "$OUT/source"
cp -a "$VENDOR" "$OUT/source/stella_vslam"
git -C "$OUT/source/stella_vslam" apply --check "$ROOT/patches/0002-wifi-gate.patch"
git -C "$OUT/source/stella_vslam" apply "$ROOT/patches/0002-wifi-gate.patch"
cmake -S "$OUT/source/stella_vslam" -B "$OUT/build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$OUT/install" -DCMAKE_PREFIX_PATH="$BASE" \
  -DBOW_FRAMEWORK=FBoW -DBUILD_TESTS=OFF -DUSE_ARUCO=OFF -DUSE_GTSAM=OFF \
  -DUSE_CUDA_EFFICIENT_DESCRIPTORS=OFF -DBUILD_WITH_MARCH_NATIVE=OFF -DUSE_OPENMP=OFF
cmake --build "$OUT/build" -j "$JOBS"
cmake --install "$OUT/build"
cmake -S "$ROOT/gate" -B "$OUT/runner-build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$OUT/install;$BASE"
cmake --build "$OUT/runner-build" -j "$JOBS"
echo "built: $OUT/runner-build/run_session and $OUT/runner-build/test_wifi_gate"
