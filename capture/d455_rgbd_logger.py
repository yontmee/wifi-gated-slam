# -*- coding: utf-8 -*-
"""D455 RGB-D logger: color PNG + depth aligned to color (16-bit PNG) + frames.csv on the host UTC clock.

Usage:
  python d455_rgbd_logger.py --output-dir <session>/camera --stop-file <session>/STOP_REQUESTED
                             [--fps 30] [--max-seconds 2400] [--serial 327622300512] [--no-depth]

Depth is aligned to the color camera (rs.align), so color and depth share the color intrinsics and
pixel grid - the format RTAB-Map / stella_vslam RGB-D / TUM RGB-D tools expect. Depth PNG values are the
raw z16 units; meters = value * depth_scale (depth_scale is stored in camera_meta.json, usually 0.001,
i.e. depth factor 1000). 0 = no depth.

Stops when the stop file appears (normal), at --max-seconds (safety timeout), on low disk space or on a
camera error; queued frames are always written before exit. camera/status.json is refreshed about once
per second (heartbeat for the stop console).

frames.csv columns (paths relative to the camera folder):
  capture_index, frame_filename, frame_number          legacy names (color)
  frame_index, file, rs_frame_number                   same values, original names
  rs_timestamp_ms, rs_timestamp_domain                 color RealSense timestamp (global time -> host clock)
  depth_filename, depth_frame_number, depth_rs_timestamp_ms   aligned depth of the same frameset
  host_utc_ns, host_monotonic_ns                       host arrival time of the frameset
A frameset is listed only if both images were queued; dropped framesets go to dropped_frames.csv
(reason write_queue_full, or duplicate_color_frame when the syncer re-delivers the previous color frame
with a new depth frame - each color frame is kept once, paired with the first depth frame it arrived with).
Exit code: 0 = clean shutdown, 1 = startup failure, 3 = camera error during capture.
"""
import argparse
import csv
import json
import os
import queue
import shutil
import threading
import time

import numpy as np
import pyrealsense2 as rs
from PIL import Image


def writer(q, out_dir, level, stats, lock):
    while True:
        item = q.get()
        if item is None:
            q.task_done()
            return
        rel, arr = item
        try:
            # uint16 (depth) -> 16-bit grayscale PNG, uint8 HxWx3 (color) -> RGB PNG
            Image.fromarray(arr).save(os.path.join(out_dir, rel), 'PNG', compress_level=level)
            with lock:
                stats['written_images'] += 1
        except Exception as ex:
            with lock:
                stats['write_errors'] += 1
                stats['write_error_examples'] = (stats.get('write_error_examples', []) + [f'{rel}: {ex}'])[:10]
        q.task_done()


def write_status(path, d):
    """Heartbeat for the stop console. Must never stop the recording: all errors are swallowed."""
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(d, f)
        try:
            os.replace(tmp, path)
        except OSError:                      # some file systems refuse the atomic replace
            with open(path, 'w') as f:
                json.dump(d, f)
            os.remove(tmp)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output-dir', required=True)
    ap.add_argument('--max-seconds', type=float, default=2400, help='safety timeout; normal stop is --stop-file')
    ap.add_argument('--stop-file', default='')
    ap.add_argument('--serial', default='')
    ap.add_argument('--width', type=int, default=640)
    ap.add_argument('--height', type=int, default=480)
    ap.add_argument('--fps', type=int, default=30)
    ap.add_argument('--no-depth', action='store_true', help='record color only')
    ap.add_argument('--queue-size', type=int, default=512, help='images (color + depth count separately)')
    ap.add_argument('--writers', type=int, default=6)
    ap.add_argument('--png-level', type=int, default=1)
    ap.add_argument('--min-free-gb', type=float, default=2.0)
    args = ap.parse_args()
    use_depth = not args.no_depth

    if os.path.exists(args.output_dir) and os.listdir(args.output_dir):
        raise SystemExit(f'output dir not empty, refusing to overwrite: {args.output_dir}')
    os.makedirs(os.path.join(args.output_dir, 'rgb'), exist_ok=True)
    if use_depth:
        os.makedirs(os.path.join(args.output_dir, 'depth'), exist_ok=True)

    cfg = rs.config()
    if args.serial:
        cfg.enable_device(args.serial)
    cfg.enable_stream(rs.stream.color, args.width, args.height, rs.format.rgb8, args.fps)
    if use_depth:
        cfg.enable_stream(rs.stream.depth, args.width, args.height, rs.format.z16, args.fps)
    pipe = rs.pipeline()
    try:
        prof = pipe.start(cfg)
    except Exception as ex:
        print('CAMERA START FAILED:', ex, flush=True)
        raise SystemExit(1)
    dev = prof.get_device()
    for s in dev.query_sensors():
        if s.supports(rs.option.global_time_enabled):
            s.set_option(rs.option.global_time_enabled, 1)
    align = rs.align(rs.stream.color) if use_depth else None
    ci = prof.get_stream(rs.stream.color).as_video_stream_profile().get_intrinsics()
    meta = {
        'camera': dev.get_info(rs.camera_info.name),
        'serial': dev.get_info(rs.camera_info.serial_number),
        'firmware': dev.get_info(rs.camera_info.firmware_version),
        'usb_type': dev.get_info(rs.camera_info.usb_type_descriptor)
        if dev.supports(rs.camera_info.usb_type_descriptor) else '',
        'librealsense': rs.__version__,
        'stream': {'type': 'color+aligned_depth' if use_depth else 'color', 'format': 'rgb8 / z16',
                   'width': args.width, 'height': args.height, 'fps': args.fps,
                   'file_format': f'PNG (lossless, zlib level {args.png_level}); depth 16-bit'},
        'intrinsics': {'fx': ci.fx, 'fy': ci.fy, 'ppx': ci.ppx, 'ppy': ci.ppy,
                       'model': str(ci.model), 'coeffs': list(ci.coeffs)},
        'paths_relative_to': 'camera folder (frames.csv location)',
        'settings': vars(args),
        'start_host_utc_ns': time.time_ns(),
    }
    if use_depth:
        dsen = dev.first_depth_sensor()
        di = prof.get_stream(rs.stream.depth).as_video_stream_profile().get_intrinsics()
        ext = prof.get_stream(rs.stream.depth).get_extrinsics_to(prof.get_stream(rs.stream.color))
        meta['depth'] = {
            'aligned_to': 'color', 'depth_scale_m_per_unit': dsen.get_depth_scale(),
            'depth_factor_units_per_m': round(1.0 / dsen.get_depth_scale(), 3),
            'aligned_depth_intrinsics': 'same as color intrinsics',
            'raw_depth_intrinsics': {'fx': di.fx, 'fy': di.fy, 'ppx': di.ppx, 'ppy': di.ppy,
                                     'model': str(di.model), 'coeffs': list(di.coeffs)},
            'depth_to_color_extrinsics': {'rotation': list(ext.rotation), 'translation_m': list(ext.translation)},
            'zero_means': 'no depth measurement',
        }
    print('D455 started:', meta['camera'], meta['serial'], 'USB', meta['usb_type'],
          'depth on' if use_depth else 'depth off', flush=True)

    stats = {'framesets_received': 0, 'framesets_queued': 0, 'written_images': 0, 'dropped_queue_full': 0,
             'write_errors': 0, 'max_queue_depth': 0, 'missing_depth': 0, 'duplicate_color_skipped': 0}
    last_color_fn = None
    lock = threading.Lock()
    q = queue.Queue(maxsize=args.queue_size)
    pool = [threading.Thread(target=writer, args=(q, args.output_dir, args.png_level, stats, lock), daemon=True)
            for _ in range(args.writers)]
    for t in pool:
        t.start()

    status_path = os.path.join(args.output_dir, 'status.json')
    t_end = time.time() + args.max_seconds
    stop_reason, exit_code, last_status = 'max_seconds_timeout', 0, 0.0
    with open(os.path.join(args.output_dir, 'frames.csv'), 'w', newline='') as f, \
            open(os.path.join(args.output_dir, 'dropped_frames.csv'), 'w', newline='') as fd:
        w = csv.writer(f)
        w.writerow(['capture_index', 'frame_filename', 'frame_number', 'frame_index', 'file', 'rs_frame_number',
                    'rs_timestamp_ms', 'rs_timestamp_domain', 'depth_filename', 'depth_frame_number',
                    'depth_rs_timestamp_ms', 'host_utc_ns', 'host_monotonic_ns'])
        wd = csv.writer(fd)
        wd.writerow(['rs_frame_number', 'rs_timestamp_ms', 'host_utc_ns', 'reason'])
        idx = 0
        try:
            while time.time() < t_end:
                if args.stop_file and stats['framesets_received'] % 10 == 0 and os.path.exists(args.stop_file):
                    stop_reason = 'stop_file'
                    break
                frames = pipe.wait_for_frames(5000)
                host, mono = time.time_ns(), time.perf_counter_ns()
                if align is not None:
                    frames = align.process(frames)
                c = frames.get_color_frame()
                if not c:
                    continue
                d = frames.get_depth_frame() if use_depth else None
                stats['framesets_received'] += 1
                # The syncer sometimes re-delivers the previous color frame together with a new depth frame
                # (same color frame number and timestamp, identical image). Keep each color frame once.
                if c.get_frame_number() == last_color_fn:
                    stats['duplicate_color_skipped'] += 1
                    wd.writerow([c.get_frame_number(), '%.3f' % c.get_timestamp(), host, 'duplicate_color_frame'])
                    fd.flush()
                    continue
                last_color_fn = c.get_frame_number()
                if use_depth and not d:
                    stats['missing_depth'] += 1
                need = 2 if d else 1
                if args.queue_size - q.qsize() < need:
                    stats['dropped_queue_full'] += 1
                    wd.writerow([c.get_frame_number(), '%.3f' % c.get_timestamp(), host, 'write_queue_full'])
                    fd.flush()
                    continue
                crel = f'rgb/{idx:06d}.png'
                q.put((crel, np.asanyarray(c.get_data()).copy()))
                drel, dfn, dts = '', '', ''
                if d:
                    drel = f'depth/{idx:06d}.png'
                    q.put((drel, np.asanyarray(d.get_data()).copy()))
                    dfn, dts = d.get_frame_number(), '%.3f' % d.get_timestamp()
                stats['framesets_queued'] += 1
                stats['max_queue_depth'] = max(stats['max_queue_depth'], q.qsize())
                fn = c.get_frame_number()
                w.writerow([idx, crel, fn, idx, crel, fn, '%.3f' % c.get_timestamp(),
                            str(c.get_frame_timestamp_domain()), drel, dfn, dts, host, mono])
                idx += 1
                if idx % args.fps == 0:            # about once per second
                    f.flush()
                    now = time.time()
                    if now - last_status >= 1.0:
                        last_status = now
                        write_status(status_path, {'host_utc_ns': time.time_ns(), 'framesets': idx,
                                                   'queue': q.qsize(), **stats})
                    if idx % (args.fps * 10) == 0 and shutil.disk_usage(args.output_dir).free < args.min_free_gb * 2**30:
                        stop_reason = 'disk_low'
                        break
        except KeyboardInterrupt:
            stop_reason = 'ctrl_c'
        except Exception as ex:
            stop_reason, exit_code = f'camera_error: {ex}', 3
        finally:
            try:
                pipe.stop()
            except Exception:
                pass
    print(f'stopping ({stop_reason}); writing {q.qsize()} queued images...', flush=True)
    q.join()
    for _ in pool:
        q.put(None)
    for t in pool:
        t.join(timeout=10)
    meta.update(stop_host_utc_ns=time.time_ns(), stop_reason=stop_reason, exit_code=exit_code, **stats)
    write_status(status_path, {'host_utc_ns': time.time_ns(), 'framesets': stats['framesets_queued'],
                               'finished': True, 'stop_reason': stop_reason, **stats})
    with open(os.path.join(args.output_dir, 'camera_meta.json'), 'w') as fm:
        json.dump(meta, fm, indent=2)
    print(f'D455 done: reason={stop_reason} framesets={stats["framesets_queued"]} images={stats["written_images"]} '
          f'dropped={stats["dropped_queue_full"]} write_errors={stats["write_errors"]}', flush=True)
    raise SystemExit(exit_code)


if __name__ == '__main__':
    main()
