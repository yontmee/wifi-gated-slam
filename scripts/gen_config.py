#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path
from common import read_meta, outside, exclusive_json

def generate(session, dest, rectified=False, setup='monocular', baseline_m=None):
    m = read_meta(session)
    coeffs = m['coeffs']
    if rectified:
        if m['model'] != 'inverse_brown_conrady' or not any(coeffs):
            raise ValueError('Rectification mode requires nonzero inverse_brown_conrady input')
        coeffs = [0.] * 5
    elif m['model'] == 'inverse_brown_conrady' and any(coeffs):
        raise ValueError('Nonzero inverse_brown_conrady cannot be copied to OpenCV perspective. '
                         'Use process_session.py --rectify-inverse; no approximate coefficient conversion is applied.')
    elif m['model'] not in ('brown_conrady', 'inverse_brown_conrady', 'none'):
        raise ValueError(f'Unsupported distortion model: {m["model"]}')
    elif m['model'] == 'none' and any(coeffs):
        raise ValueError('Model none has nonzero coefficients')
    dest = outside(dest, session)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if setup not in ('monocular', 'RGBD'): raise ValueError('Unsupported setup')
    depth_factor = None
    if setup == 'RGBD':
        import math
        depth = m['source_meta'].get('depth', {})
        if depth.get('aligned_to') != 'color': raise ValueError('RGBD requires depth aligned to color')
        scale = float(depth['depth_scale_m_per_unit'])
        if not math.isfinite(scale) or scale <= 0: raise ValueError('Invalid depth scale')
        if baseline_m is None or not math.isfinite(baseline_m) or baseline_m <= 0:
            raise ValueError('RGBD requires explicit positive --baseline-m; do not confuse depth-to-color translation with stereo baseline')
        depth_factor = 1. / scale
    camera = dict(name='D455_color_rectified' if rectified else 'D455_color', setup=setup,
                  model='perspective', color_order='RGB', **{k: m[k] for k in ('fx','fy','cx','cy','fps','cols','rows')})
    camera.update(zip(('k1','k2','p1','p2','k3'), coeffs))
    if setup == 'RGBD': camera.update(focal_x_baseline=m['fx'] * baseline_m, depth_threshold=40.0)
    lines = ['# stella_vslam e445b545; input pixels are RGB at feed_*_frame.', 'Camera:']
    lines += [f'  {k}: {json.dumps(v)}' for k, v in camera.items()]
    lines += ['Feature:', '  name: ORB_baseline', '  scale_factor: 1.2', '  num_levels: 8',
              '  ini_fast_threshold: 20', '  min_fast_threshold: 7',
              'Preprocessing:', '  descriptor_type: ORB', '  min_size: 800']
    if depth_factor is not None: lines += [f'  depthmap_factor: {depth_factor!r}']
    lines += ['System:', '  map_format: msgpack']
    with dest.open('x', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    exclusive_json(dest.with_suffix('.provenance.json'), dict(
        input_model=m['model'], input_coeffs=m['coeffs'], rectified=rectified,
        setup=setup, baseline_m=baseline_m, depthmap_factor=depth_factor,
        dimensions_source='PNG IHDR, checked against metadata when provided',
        feature_note='No fixed nfeatures parameter in this commit. Official min_size=800 controls spatial density.',
        camera_meta=m['source_meta']))
    return m

def main():
    p = argparse.ArgumentParser()
    p.add_argument('session', type=Path); p.add_argument('output_yaml', type=Path)
    p.add_argument('--rectified', action='store_true', help='Only for images produced by rectify_inverse.py')
    p.add_argument('--setup', choices=['monocular','RGBD'], default='monocular')
    p.add_argument('--baseline-m', type=float)
    a = p.parse_args(); generate(a.session, a.output_yaml, a.rectified, a.setup, a.baseline_m)
    print(a.output_yaml)

if __name__ == '__main__':
    try: main()
    except Exception as e: print(f'ERROR: {e}', file=sys.stderr); sys.exit(1)
