#!/usr/bin/env python3
"""Rectify derived copies with the pinned RealSense SDK's deprojection mapping.

No Brown coefficient approximation. Invert the SDK pixel->ray function numerically.
The full output-to-input map is checked against that same function at <=0.02 px.
"""
import csv
import importlib.metadata
from pathlib import Path
from common import read_meta, read_frames, read_depth_frames, outside, exclusive_json

SDK_VERSION = '2.59.1.11053'

def compute_inverse_remap(m):
    import cv2
    import numpy as np
    import pyrealsense2 as rs
    version = importlib.metadata.version('pyrealsense2')
    if version != SDK_VERSION:
        raise ValueError(f'Required pyrealsense2=={SDK_VERSION}, got {version}')
    capture_sdk = str(m['source_meta'].get('librealsense', ''))
    if capture_sdk and capture_sdk != '.'.join(SDK_VERSION.split('.')[:3]):
        raise ValueError(f'Capture SDK {capture_sdk} differs from rectifier SDK {SDK_VERSION}; verify model implementation first')
    if m['model'] != 'inverse_brown_conrady' or not any(m['coeffs']):
        raise ValueError('This rectifier requires nonzero inverse_brown_conrady coefficients')
    intr = rs.intrinsics()
    intr.width, intr.height = m['cols'], m['rows']
    intr.fx, intr.fy, intr.ppx, intr.ppy = m['fx'], m['fy'], m['cx'], m['cy']
    intr.coeffs, intr.model = m['coeffs'], rs.distortion.inverse_brown_conrady
    h, w = m['rows'], m['cols']
    y, x = np.mgrid[:h, :w].astype(np.float32)

    def deproject_pixels(px, py):
        # SDK implementation is authoritative. depth=1 constructs a unit ray for
        # this pixel mapping; it is not a depth measurement and never enters SLAM.
        points = np.asarray([rs.rs2_deproject_pixel_to_point(intr, [float(a), float(b)], 1.)
                             for a, b in zip(px.flat, py.flat)], dtype=np.float64).reshape(h, w, 3)
        return points[..., 0] * intr.fx + intr.ppx, points[..., 1] * intr.fy + intr.ppy

    # Numerical Newton inverse, with SDK finite-difference Jacobian at each iteration.
    mx, my = x.astype(np.float64), y.astype(np.float64)
    eps = 0.25
    converged = False
    for iteration in range(20):
        ux, uy = deproject_pixels(mx, my)
        rx, ry = ux - x, uy - y
        err = np.hypot(rx, ry)
        if not np.all(np.isfinite(err)):
            raise ValueError('Non-finite inverse distortion mapping')
        if float(err.max()) <= .01:
            converged = True; break
        uxx, uyx = deproject_pixels(mx + eps, my)
        uxy, uyy = deproject_pixels(mx, my + eps)
        a, b = (uxx - ux) / eps, (uxy - ux) / eps
        c, d = (uyx - uy) / eps, (uyy - uy) / eps
        det = a * d - b * c
        if np.any(np.abs(det) < 1e-8):
            raise ValueError('Singular distortion Jacobian; calibration needs verification')
        mx -= (d * rx - b * ry) / det
        my -= (-c * rx + a * ry) / det
    if not converged:
        raise ValueError('Inverse mapping did not converge; no approximate result is accepted')
    mx, my = mx.astype(np.float32), my.astype(np.float32)
    ux, uy = deproject_pixels(mx, my)
    residual = np.hypot(ux - x, uy - y)
    if float(residual.max()) > .02:
        raise ValueError(f'Map round-trip residual exceeds 0.02 px: {residual.max()}')
    valid = ((mx >= 0) & (mx < w - 1) & (my >= 0) & (my < h - 1)).astype(np.uint8) * 255
    # Exclude an ORB-patch radius around remap borders to avoid artificial border features.
    valid = cv2.erode(valid, np.ones((39, 39), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    if np.count_nonzero(valid) < w * h * .5:
        raise ValueError('Less than half the image remains valid; verify calibration')
    report = dict(sdk_version=version, input_meta=m['source_meta'],
        method='Numerical inversion of rs2_deproject_pixel_to_point, finite-difference Newton',
        max_roundtrip_error_px=float(residual.max()), iterations=iteration + 1,
        valid_pixels=int(np.count_nonzero(valid)), output_intrinsics={k: m[k] for k in ('fx','fy','cx','cy','cols','rows')},
        output_distortion=[0.] * 5, timestamp_policy='Original frames.csv read directly; no timestamp edits')
    return mx, my, valid, report

def rectify(session, dest, rgbd=False):
    import cv2
    import numpy as np
    m = read_meta(session)
    mx, my, valid, report = compute_inverse_remap(m)
    h, w = m['rows'], m['cols']
    dest = outside(dest, session)
    dest.mkdir(parents=True, exist_ok=False)
    if not cv2.imwrite(str(dest / 'mask.png'), valid):
        raise OSError('Failed writing rectification mask')
    np.savez_compressed(dest / 'remap.npz', map_x=mx, map_y=my)
    frames = read_frames(session)
    depths = read_depth_frames(session) if rgbd else None
    report['depth_remap'] = 'Same pixel map, nearest neighbor, uint16 unchanged, zero invalid; no temporal interpolation' if rgbd else 'not used'
    for i, row in enumerate(frames, 1):
        image = cv2.imread(str(row['path']), cv2.IMREAD_UNCHANGED)
        if image is None or image.shape != (h, w, 3) or image.dtype != np.uint8:
            raise ValueError(f'Invalid PNG: {row["path"]}')
        result = cv2.remap(image, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        target = dest / row['relative']
        target.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(target), result):
            raise OSError(f'Failed writing derived image {target}')
        if depths is not None:
            row_depth = depths[row['host_utc_ns']]
            depth = cv2.imread(str(row_depth['path']), cv2.IMREAD_UNCHANGED)
            if depth is None or depth.shape != (h, w) or depth.dtype != np.uint16:
                raise ValueError(f'Invalid aligned uint16 depth PNG: {row_depth["path"]}')
            remapped = cv2.remap(depth, mx, my, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            target_depth = dest / row_depth['relative']
            target_depth.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(target_depth), remapped): raise OSError('Failed writing derived depth')
        if i % 250 == 0 or i == len(frames):
            print(f'Rectified {i}/{len(frames)} frames', flush=True)
    exclusive_json(dest / 'rectification.json', report)
    return dest
