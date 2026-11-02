"""Timing-instrumented copy of the isolated WiFi-gate build (output/integrated_wifi).

Adds wall-clock and per-thread CPU timing around loop_detector->detect_loop_candidates() and
->validate_candidates() in global_optimization_module.cc. Decision logic is not changed: the same calls
run in the same order; the only additions are clock reads and a CSV line written when
STELLA_LOOP_TIMING is set (no-op otherwise). Baseline and the previous isolated build are hash-checked
before and after and must stay unchanged.

usage: python3 build_timing.py
"""
import difflib
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path('/root/autodl-tmp/visual_baseline')
SRC_BUILD = ROOT / 'output/integrated_wifi'
EXP = ROOT / 'output/integrated_wifi_timing'
BASE = ROOT / 'output/toolchain/install'

HEADER = r'''#pragma once
// Timing only (no effect on decisions). Writes one CSV line per loop-detection call when
// STELLA_LOOP_TIMING is set.
#include <time.h>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <mutex>
#include <string>
namespace stella_vslam { namespace loop_timing {
struct stamp { int64_t wall_ns; int64_t cpu_ns; };
inline stamp now() {
    timespec w{}, c{};
    clock_gettime(CLOCK_MONOTONIC, &w);
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &c);
    return {int64_t(w.tv_sec) * 1000000000 + w.tv_nsec, int64_t(c.tv_sec) * 1000000000 + c.tv_nsec};
}
inline std::ofstream* sink() {
    static std::ofstream* f = [] {
        const char* p = std::getenv("STELLA_LOOP_TIMING");
        if (!p || !*p) return static_cast<std::ofstream*>(nullptr);
        auto* s = new std::ofstream(p, std::ios::out | std::ios::trunc);
        *s << "kf_id,detect_wall_us,detect_cpu_us,detected,validate_wall_us,validate_cpu_us,validated\n";
        return s;
    }();
    return f;
}
inline void log(unsigned kf, stamp d0, stamp d1, bool detected, stamp v0, stamp v1, bool validated) {
    static std::mutex m;
    auto* f = sink();
    if (!f) return;
    std::lock_guard<std::mutex> lock(m);
    *f << kf << ',' << (d1.wall_ns - d0.wall_ns) / 1e3 << ',' << (d1.cpu_ns - d0.cpu_ns) / 1e3 << ',' << detected << ',';
    if (detected) *f << (v1.wall_ns - v0.wall_ns) / 1e3 << ',' << (v1.cpu_ns - v0.cpu_ns) / 1e3 << ',' << validated;
    else *f << ",,";
    *f << '\n';
    f->flush();
}
}}
'''

OLD = '''            // detect some loop candidate with BoW
            if (!loop_detector_->detect_loop_candidates()) {
                // could not find
                // allow the removal of the current keyframe
                cur_keyfrm_->set_to_be_erased();
                continue;
            }

            // validate candidates and select ONE candidate from them
            if (!loop_detector_->validate_candidates()) {
                // could not find
                // allow the removal of the current keyframe
                cur_keyfrm_->set_to_be_erased();
                continue;
            }'''
NEW = '''            // detect some loop candidate with BoW
            const auto timing_d0 = loop_timing::now();
            const bool timing_detected = loop_detector_->detect_loop_candidates();
            const auto timing_d1 = loop_timing::now();
            if (!timing_detected) {
                loop_timing::log(cur_keyfrm_->id_, timing_d0, timing_d1, false, timing_d1, timing_d1, false);
                // could not find
                // allow the removal of the current keyframe
                cur_keyfrm_->set_to_be_erased();
                continue;
            }

            // validate candidates and select ONE candidate from them
            const auto timing_v0 = loop_timing::now();
            const bool timing_validated = loop_detector_->validate_candidates();
            const auto timing_v1 = loop_timing::now();
            loop_timing::log(cur_keyfrm_->id_, timing_d0, timing_d1, true, timing_v0, timing_v1, timing_validated);
            if (!timing_validated) {
                // could not find
                // allow the removal of the current keyframe
                cur_keyfrm_->set_to_be_erased();
                continue;
            }'''


def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def run(cmd):
    print('COMMAND', ' '.join(map(str, cmd)), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def main():
    protected = [BASE / 'lib/libstella_vslam.so', BASE / 'bin/run_session',
                 SRC_BUILD / 'install/lib/libstella_vslam.so', SRC_BUILD / 'runner-build/run_session',
                 ROOT / 'vendor/stella_vslam/src/stella_vslam/global_optimization_module.cc']
    before = {str(p): sha(p) for p in protected}
    EXP.mkdir(exist_ok=False)
    (EXP / 'protected_before.json').write_text(json.dumps(before, indent=2))
    source = EXP / 'source/stella_vslam'
    shutil.copytree(SRC_BUILD / 'source/stella_vslam', source)
    target = source / 'src/stella_vslam/global_optimization_module.cc'
    old = target.read_text()
    if old.count(OLD) != 1:
        raise RuntimeError('Insertion anchor not found exactly once')
    inc = '#include "stella_vslam/baseline_trace.h"'
    if old.count(inc) != 1:
        raise RuntimeError('Include anchor not found exactly once')
    changed = old.replace(OLD, NEW).replace(inc, inc + '\n#include "stella_vslam/experimental_loop_timing.h"')
    target.write_text(changed)
    (source / 'src/stella_vslam/experimental_loop_timing.h').write_text(HEADER)
    diff = ''.join(difflib.unified_diff(old.splitlines(True), changed.splitlines(True),
                                        'a/src/stella_vslam/global_optimization_module.cc',
                                        'b/src/stella_vslam/global_optimization_module.cc'))
    diff += ''.join(difflib.unified_diff([], HEADER.splitlines(True), '/dev/null',
                                         'b/src/stella_vslam/experimental_loop_timing.h'))
    (EXP / 'timing.patch').write_text(diff)
    run(['cmake', '-S', source, '-B', EXP / 'build', '-DCMAKE_BUILD_TYPE=Release', f'-DCMAKE_INSTALL_PREFIX={EXP / "install"}',
         f'-DCMAKE_PREFIX_PATH={BASE}', '-DBOW_FRAMEWORK=FBoW', '-DBUILD_TESTS=OFF', '-DUSE_ARUCO=OFF', '-DUSE_GTSAM=OFF',
         '-DUSE_CUDA_EFFICIENT_DESCRIPTORS=OFF', '-DBUILD_WITH_MARCH_NATIVE=OFF', '-DUSE_OPENMP=OFF'])
    run(['cmake', '--build', EXP / 'build', '-j', '32'])
    run(['cmake', '--install', EXP / 'build'])
    run(['cmake', '-S', ROOT / 'experiments/integrated_wifi', '-B', EXP / 'runner-build', '-DCMAKE_BUILD_TYPE=Release',
         f'-DCMAKE_PREFIX_PATH={EXP / "install"};{BASE}'])
    run(['cmake', '--build', EXP / 'runner-build', '-j', '8'])
    after = {str(p): sha(p) for p in protected}
    if after != before:
        raise RuntimeError('Protected baseline/previous build changed')
    (EXP / 'build_success.json').write_text(json.dumps(dict(
        status='success', protected_unchanged=True, library_sha256=sha(EXP / 'install/lib/libstella_vslam.so'),
        runner_sha256=sha(EXP / 'runner-build/run_session'), timing_patch_sha256=sha(EXP / 'timing.patch')), indent=2))
    print('TIMING BUILD OK', flush=True)


if __name__ == '__main__':
    main()
