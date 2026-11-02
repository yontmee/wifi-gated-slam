"""Exp. 1 with learned visual place recognition (read-only on all inputs).

Stage 1 (describe): a global descriptor for every keyframe of every session in the Exp. 1 config, from the same
rectified RGB images cross_floor_exp1.py used, with off-the-shelf VPR models (CosPlace, EigenPlaces; ResNet50, 2048-D, official release weights).
Saved as <out>/desc_<model>.npz (labels, kf ids, L2-normalised descriptors).

Stage 2 (score): for each pairs.csv, on the geometrically verified pairs (>= 20 PnP inliers, cross_floor or
same_marker, as exp1_baselines.py), the descriptor cosine of the two keyframes is a rule 'reject if sim < t'.
Reports AUROC and the cross-floor pairs rejected at the thresholds that lose 0 / 1% / 5% of same-place pairs.
Also a retrieval test: each keyframe queries all keyframes of the other sessions; how often is the top-1 on
another floor.

usage: python vpr_exp1.py describe <config.json> <out_dir> <model> [...]
       python vpr_exp1.py score <config.json> <out_dir> <pairs.csv> <tag>
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np

OUT_ROOT = Path('/root/autodl-tmp/visual_baseline/output')


def keyframes(c):
    V = OUT_ROOT / f"{c['name']}_V_RGBD_rectified_paced_run01"
    fn = {}
    with open(V / 'frames.csv') as f:
        for r in csv.DictReader(f):
            fn[round(float(r['timestamp_s']), 4)] = r['frame_filename']
    with open(V / 'keyframes_final.csv') as f:
        kfs = [(int(r['kf_id']), float(r['timestamp_s'])) for r in csv.DictReader(f)]
    return [k for k, _ in kfs], [V / 'rectified_camera' / fn[round(t, 4)] for _, t in kfs]


WEIGHTS = Path('/root/autodl-tmp/models_vpr')     # official release files, loaded as tensors only (weights_only)


def load_model(name):
    """CosPlace / EigenPlaces GeoLocalizationNet rebuilt from torchvision: ResNet50 up to layer4, then
    L2 norm, GeM, flatten, linear 2048 -> 2048, L2 norm (state-dict keys backbone.* / aggregation.*)."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    import torchvision

    class L2(nn.Module):
        def forward(self, x):
            return F.normalize(x, p=2, dim=1)

    class GeM(nn.Module):
        def __init__(self):
            super().__init__()
            self.p = nn.Parameter(torch.ones(1) * 3)

        def forward(self, x):
            return F.avg_pool2d(x.clamp(min=1e-6).pow(self.p), x.shape[-2:]).pow(1. / self.p)

    files = {'cosplace': 'ResNet50_2048_cosplace.pth', 'eigenplaces': 'ResNet50_2048_eigenplaces.pth'}
    m = nn.Module()
    m.backbone = nn.Sequential(*list(torchvision.models.resnet50(weights=None).children())[:-2])
    m.aggregation = nn.Sequential(L2(), GeM(), nn.Flatten(), nn.Linear(2048, 2048), L2())
    m.load_state_dict(torch.load(WEIGHTS / files[name], map_location='cpu', weights_only=True), strict=True)
    m.forward = lambda x: m.aggregation(m.backbone(x))
    return m.eval().cuda(), None


def describe(cfg, out, models):
    import torch
    from PIL import Image
    import torchvision.transforms as T
    sessions = [(c['label'], *keyframes(c)) for c in cfg['sessions']]
    for name in models:
        model, size = load_model(name)
        tf = [T.ToTensor(), T.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])]
        if size:
            tf.insert(0, T.Resize(size, antialias=True))
        tf = T.Compose(tf)
        labels, kfs, D = [], [], []
        with torch.no_grad():
            for lab, ids, files in sessions:
                for i in range(0, len(files), 32):
                    x = torch.stack([tf(Image.open(p).convert('RGB')) for p in files[i:i + 32]]).cuda()
                    d = torch.nn.functional.normalize(model(x).float(), dim=1)
                    D.append(d.cpu().numpy())
                labels += [lab] * len(ids)
                kfs += ids
                print(f'{name}: {lab} {len(ids)} keyframes', flush=True)
        np.savez(out / f'desc_{name}.npz', labels=np.array(labels), kf=np.array(kfs), desc=np.concatenate(D))
        del model
        torch.cuda.empty_cache()


def auroc(pos, neg):
    pos, neg = np.asarray(pos), np.asarray(neg)
    allv = np.concatenate([pos, neg])
    r = allv.argsort().argsort().astype(float) + 1        # ties are rare for float cosines
    return (r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def score(cfg, out, pairs_csv, tag):
    floor = {c['label']: c['floor'] for c in cfg['sessions']}
    P = []
    with open(pairs_csv) as f:
        for r in csv.DictReader(f):
            if r['label'] in ('cross_floor', 'same_marker') and int(r['inliers'] or 0) >= 20:
                P.append((r['query'], int(r['q_kf']), r['cand'], int(r['c_kf']), r['label'] == 'cross_floor'))
    labs_in = {p[0] for p in P} | {p[2] for p in P}
    L = [f'# Exp. 1, learned VPR as a rule: {tag}', '',
         f'{pairs_csv}: {sum(p[4] for p in P)} cross-floor / {sum(not p[4] for p in P)} same-place pairs with >= 20 '
         f'PnP inliers. Rule: reject if descriptor cosine < t. Thresholds are oracle (chosen on these labels).', '',
         '| model | AUROC | cross rejected, 0 same lost | cross rejected, <=1% same lost | cross rejected, <=5% same lost '
         '| retrieval top-1 on wrong floor |', '|---|---|---|---|---|---|']
    res = {}
    for npz in sorted(out.glob('desc_*.npz')):
        name = npz.stem[5:]
        z = np.load(npz)
        idx = {(l, int(k)): i for i, (l, k) in enumerate(zip(z['labels'], z['kf']))}
        D = z['desc']
        s = np.array([D[idx[q, a]] @ D[idx[c, b]] for q, a, c, b, _ in P])
        fal = np.array([p[4] for p in P])
        pos, neg = s[~fal], s[fal]
        nF = len(neg)
        cells = []
        for loss in (0.0, 0.01, 0.05):
            k = int(np.floor(loss * len(pos)))          # same-place pairs allowed below t
            t = np.sort(pos)[k]                          # reject s < t loses exactly k same-place pairs
            cells.append(f'{int((neg < t).sum())}/{nF} (t={t:.3f}, lost {int((pos < t).sum())})')
        # retrieval among the sessions of this pairs file
        sel = np.array([l in labs_in for l in z['labels']])
        Ls, Ds = z['labels'][sel], D[sel]
        Fl = np.array([floor[l] for l in Ls])
        S = Ds @ Ds.T
        S[Ls[:, None] == Ls[None, :]] = -2               # other sessions only
        top = S.argmax(1)
        wrong = (Fl[top] != Fl).mean()
        a = auroc(pos, neg)
        res[name] = dict(auroc=a, cells=cells, wrong=wrong)
        L.append(f'| {name} | {a:.3f} | ' + ' | '.join(cells) + f' | {100 * wrong:.1f}% of {len(Ls)} |')
        np.savetxt(out / f'sim_{tag}_{name}.csv', np.c_[s, fal], delimiter=',', header='sim,cross_floor',
                   comments='', fmt=['%.5f', '%d'])
    (out / f'vpr_{tag}.md').write_text('\n'.join(L) + '\n')
    print('\n'.join(L))


if __name__ == '__main__':
    mode, cfgp, outp = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    cfg = json.loads(Path(cfgp).read_text())
    if mode == 'describe':
        outp.mkdir(parents=True, exist_ok=True)
        describe(cfg, outp, sys.argv[4:])
    else:
        score(cfg, outp, sys.argv[4], sys.argv[5])
