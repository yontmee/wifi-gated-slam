#!/usr/bin/env bash
set -euo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
build_dir="${1:-$here/../output/rtabmap}"
mkdir -p -- "$build_dir"
build_dir="$(cd -- "$build_dir" && pwd)"

archive="${RTABMAP_SOURCE_ARCHIVE:-$build_dir/rtabmap-0.24.2.tar.gz}"
temporary=""
trap 'if [[ -n "$temporary" ]]; then rm -rf -- "$temporary"; fi' EXIT
if [[ ! -f "$archive" && -z "${RTABMAP_SOURCE_ARCHIVE:-}" ]]; then
    temporary="$(mktemp -d "$build_dir/download.XXXXXXXX")"
    curl --fail --location --output "$temporary/source.tar.gz" \
        https://codeload.github.com/introlab/rtabmap/tar.gz/refs/tags/0.24.2
    printf '%s  %s\n' 96cca356c37d50609d7e1bc6379ce0ff3f66ecbd153583669bd0ba23b91ba969 "$temporary/source.tar.gz" |
        sha256sum --check
    mv -- "$temporary/source.tar.gz" "$archive"
    rmdir -- "$temporary"
    temporary=""
else
    printf '%s  %s\n' 96cca356c37d50609d7e1bc6379ce0ff3f66ecbd153583669bd0ba23b91ba969 "$archive" |
        sha256sum --check
fi

options=(
    -DCMAKE_BUILD_TYPE=Release
    -DBUILD_APP=OFF -DBUILD_TOOLS=OFF -DBUILD_EXAMPLES=OFF
    -DWITH_QT=OFF -DWITH_PDAL=OFF -DWITH_MRPT=OFF -DWITH_OCTOMAP=OFF
    -DWITH_REALSENSE2=OFF -DWITH_REALSENSE=OFF -DWITH_FREENECT=OFF
    -DWITH_FREENECT2=OFF -DWITH_OPENNI=OFF -DWITH_OPENNI2=OFF
    -DWITH_POINTMATCHER=OFF -DWITH_ORB_OCTREE=ON
)

for variant in stock gated; do
    source="$build_dir/source-$variant"
    prefix="$build_dir/install-$variant"
    if [[ "$variant" == gated ]]; then
        gate=ON
        flags=-DRTABMAP_WIFI_GATE
    else
        gate=OFF
        flags=""
    fi
    if [[ ! -d "$source" ]]; then
        temporary="$(mktemp -d "$build_dir/source.XXXXXXXX")"
        tar -xzf "$archive" --strip-components=1 -C "$temporary"
        if [[ "$gate" == ON ]]; then
            patch --binary --fuzz=0 -d "$temporary" -p1 < "$here/rtabmap-0.24.2.patch"
        fi
        mv -T -- "$temporary" "$source"
        temporary=""
    fi
    cmake -S "$source" -B "$build_dir/library-$variant" "${options[@]}" \
        -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_CXX_FLAGS="$flags"
    cmake --build "$build_dir/library-$variant" --parallel "${JOBS:-2}"
    cmake --install "$build_dir/library-$variant"
    cmake -S "$here" -B "$build_dir/replay-$variant" -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_PREFIX_PATH="$prefix" -DRTABMAP_WIFI_GATE="$gate"
    cmake --build "$build_dir/replay-$variant" --parallel "${JOBS:-2}"
done
