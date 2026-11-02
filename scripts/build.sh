#!/usr/bin/env bash
set -Eeuo pipefail
bash -n "${BASH_SOURCE[0]}"
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
OUT="$ROOT/output/toolchain"
PREFIX="$OUT/install"
JOBS=${JOBS:-2}
mkdir -p "$OUT"
exec > >(tee -a "$OUT/build.log") 2>&1
trap 'echo "BUILD FAILED at line $LINENO" >&2' ERR
if [[ ${SKIP_APT:-0} != 1 ]]; then
  if [[ $EUID == 0 ]]; then SUDO=(); else SUDO=(sudo); fi
  "${SUDO[@]}" apt-get update
  "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    build-essential cmake git ca-certificates curl pkg-config \
    libeigen3-dev libopencv-dev libyaml-cpp-dev libspdlog-dev \
    libsuitesparse-dev libatlas-base-dev libsqlite3-dev libgl1-mesa-dev \
    python3 python3-numpy python3-opencv python3-yaml rsync
fi
export CMAKE_PREFIX_PATH="$PREFIX${CMAKE_PREFIX_PATH:+:$CMAKE_PREFIX_PATH}"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
STELLA_REV=e445b5452535e781fdf6777ec33a06f5f8f5e416
if [[ ! -d "$ROOT/vendor/stella_vslam/.git" ]]; then
  git clone --no-checkout https://github.com/stella-cv/stella_vslam.git "$ROOT/vendor/stella_vslam"
  git -C "$ROOT/vendor/stella_vslam" checkout --detach "$STELLA_REV"
fi
test "$(git -C "$ROOT/vendor/stella_vslam" rev-parse HEAD)" = "$STELLA_REV"
git -C "$ROOT/vendor/stella_vslam" submodule update --init --recursive
if git -C "$ROOT/vendor/stella_vslam" apply --reverse --check "$ROOT/patches/0001-observation-only-loop-trace.patch" 2>/dev/null; then
  echo 'Observation patch already applied'
else
  git -C "$ROOT/vendor/stella_vslam" diff --quiet || { echo 'Unexpected source modifications' >&2; exit 1; }
  git -C "$ROOT/vendor/stella_vslam" apply --check "$ROOT/patches/0001-observation-only-loop-trace.patch"
  git -C "$ROOT/vendor/stella_vslam" apply "$ROOT/patches/0001-observation-only-loop-trace.patch"
fi
G2O_REV=e8df2004e07ea8f5b8e6a8b9f2dc067b45b45036 # official tag 20230223_git
if [[ ! -f "$OUT/g2o/CMakeLists.txt" ]]; then
  curl --fail --location --retry 3 --connect-timeout 20 --max-time 300 \
    "https://codeload.github.com/RainerKuemmerle/g2o/tar.gz/$G2O_REV" -o "$OUT/g2o.tar.gz"
  mkdir -p "$OUT/g2o"
  tar -xf "$OUT/g2o.tar.gz" --strip-components=1 -C "$OUT/g2o"
  printf '%s\n' "$G2O_REV" > "$OUT/g2o/source.commit"
fi
test "$(cat "$OUT/g2o/source.commit")" = "$G2O_REV"
cmake -S "$OUT/g2o" -B "$OUT/g2o-build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" \
  -DBUILD_SHARED_LIBS=ON -DBUILD_UNITTESTS=OFF -DG2O_USE_CHOLMOD=OFF -DG2O_USE_CSPARSE=ON \
  -DG2O_USE_OPENGL=OFF -DG2O_USE_OPENMP=OFF -DG2O_BUILD_APPS=OFF \
  -DG2O_BUILD_EXAMPLES=OFF -DG2O_BUILD_LINKED_APPS=OFF
cmake --build "$OUT/g2o-build" -j "$JOBS"
cmake --install "$OUT/g2o-build"
cmake -S "$ROOT/vendor/stella_vslam/3rd/FBoW" -B "$OUT/fbow-build" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" -DBUILD_UTILS=OFF -DBUILD_TESTS=OFF
cmake --build "$OUT/fbow-build" -j "$JOBS"
cmake --install "$OUT/fbow-build"
cmake -S "$ROOT/vendor/stella_vslam" -B "$OUT/stella-build" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX" -DBOW_FRAMEWORK=FBoW \
  -DBUILD_TESTS=OFF -DUSE_ARUCO=OFF -DUSE_GTSAM=OFF -DUSE_CUDA_EFFICIENT_DESCRIPTORS=OFF \
  -DBUILD_WITH_MARCH_NATIVE=OFF -DUSE_OPENMP=OFF
cmake --build "$OUT/stella-build" -j "$JOBS"
cmake --install "$OUT/stella-build"
cmake -S "$ROOT" -B "$OUT/runner-build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PREFIX"
cmake --build "$OUT/runner-build" -j "$JOBS"
cmake --install "$OUT/runner-build"
mkdir -p "$OUT/vocab"
if [[ ! -s "$OUT/vocab/orb_vocab.fbow" ]]; then
  curl --fail --location --retry 3 --connect-timeout 20 --max-time 300 \
    https://raw.githubusercontent.com/stella-cv/FBoW_orb_vocab/708407ae4cd59219b996eda7ed1f4562c7ae106a/orb_vocab.fbow \
    -o "$OUT/vocab/orb_vocab.fbow.part"
  mv "$OUT/vocab/orb_vocab.fbow.part" "$OUT/vocab/orb_vocab.fbow"
fi
printf '%s  %s\n' 310cdf3581b5dd5becfabd75823606e315b1f049f70e51fa23be05021dc4b107 \
  "$OUT/vocab/orb_vocab.fbow" | sha256sum --check -
{
  printf 'stella_vslam '; git -C "$ROOT/vendor/stella_vslam" rev-parse HEAD
  printf 'FBoW '; git -C "$ROOT/vendor/stella_vslam/3rd/FBoW" rev-parse HEAD
  printf 'g2o '; cat "$OUT/g2o/source.commit"
  printf 'vocabulary_commit 708407ae4cd59219b996eda7ed1f4562c7ae106a\n'
  sha256sum "$ROOT/patches/0001-observation-only-loop-trace.patch" "$OUT/vocab/orb_vocab.fbow"
  dpkg-query -W libopencv-dev libeigen3-dev libyaml-cpp-dev libspdlog-dev libsuitesparse-dev
  c++ --version | head -1
} > "$OUT/versions.lock"
echo "BUILD OK: $PREFIX/bin/run_session"
