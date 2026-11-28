"""Serve Doppelgangers++ scores to the RTAB-Map cascade on localhost."""

import argparse
import csv
import socketserver
import sys
import threading
from pathlib import Path


def load_scorer(source, checkpoint, frames, cache):
    import numpy as np
    import torch
    from scipy.special import softmax

    sys.path.insert(0, str(source.resolve()))
    import mast3r.utils.path_to_dust3r  # noqa: F401
    from dust3r.image_pairs import make_pairs
    from dust3r.utils.image import load_images
    from mast3r.inference import inference
    from mast3r.model import AsymmetricMASt3R

    torch.serialization.add_safe_globals([argparse.Namespace])
    model = AsymmetricMASt3R(
        pos_embed="RoPE100", patch_embed_cls="ManyAR_PatchEmbed", img_size=(512, 512),
        head_type="catmlp+dpt", head_type_dg="transformer", output_mode="pts3d+desc24",
        output_mode_dg="dg_score", depth_mode=("exp", -np.inf, np.inf),
        conf_mode=("exp", 1, np.inf), enc_embed_dim=1024, enc_depth=24, enc_num_heads=16,
        dec_embed_dim=768, dec_depth=12, dec_num_heads=12, two_confs=True,
        desc_conf_mode=("exp", 0, np.inf), add_dg_pred_head=True,
        freeze=["mask", "encoder", "decoder", "head"],
    ).from_pretrained(str(checkpoint.resolve())).cuda()
    lock = threading.Lock()

    def score(query, candidate):
        key = query, candidate
        if key in cache:
            return cache[key]
        if query not in frames or candidate not in frames:
            return -1.0
        with lock:
            images = load_images([frames[query], frames[candidate]], size=512, verbose=False)
            predictions = inference(make_pairs(images), model, "cuda", verbose=False)
            scores = []
            for key_name in ("pred1", "pred2"):
                pred = predictions[key_name]
                if isinstance(pred, list):
                    pred = torch.stack(pred, 0)
                scores.append(softmax(pred.detach().cpu().numpy(), axis=1))
            first, second = scores
            false_votes = (first[:, 0] > first[:, 1]).sum() + (second[:, 0] > second[:, 1]).sum()
            true_votes = (first[:, 1] > first[:, 0]).sum() + (second[:, 1] > second[:, 0]).sum()
            probabilities = (first[:, 1], second[:, 1])
            if true_votes > false_votes:
                result = np.max(probabilities)
            elif false_votes > true_votes:
                result = np.min(probabilities)
            else:
                result = np.mean(probabilities)
            cache[key] = float(result)
            return cache[key]

    return score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Doppelgangers++ source checkout")
    parser.add_argument("--checkpoint", type=Path, required=True, help="checkpoint-dg+visym.pth")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cached-scores", type=Path, action="append", default=[],
                        help="optional q,c,p_true CSV, repeatable")
    parser.add_argument("sessions", type=Path, nargs="+", help="prepared RTAB-Map session directories")
    args = parser.parse_args()

    frames = {}
    for session in args.sessions:
        with (session / "frames.txt").open(encoding="utf-8") as file:
            for line in file:
                timestamp, rgb, _ = line.split()
                frames[float(timestamp)] = rgb
    cache = {}
    for path in args.cached_scores:
        with path.open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                cache[float(row["q"]), float(row["c"])] = float(row["p_true"])
    score = load_scorer(args.source, args.checkpoint, frames, cache)

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            for line in self.rfile:
                query, candidate = map(float, line.split())
                self.wfile.write(f"{score(query, candidate):.5f}\n".encode("ascii"))

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server(("127.0.0.1", args.port), Handler) as server:
        print(f"READY on 127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
