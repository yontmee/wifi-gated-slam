"""Finish what repeat_runner.py skipped after its wait4 crash: postprocess unrecorded runs, then integrity checks."""
import hashlib, json, sys, os
from pathlib import Path
ROOT = Path('/root/autodl-tmp/visual_baseline')
sys.path.insert(0, str(ROOT / 'scripts'))
from process_session import postprocess
from make_upload_manifest import verify

def sha(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(4 << 20), b''):
            h.update(b)
    return h.hexdigest()

session, manifest, out, log = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
raw = Path('/root/autodl-tmp/raw') / session
base = ROOT / 'output' / (session + '_V_RGBD_rectified_paced_run01')
done = {l.split()[1] for l in log.read_text().splitlines() if l.startswith('DONE') and ' exit 0 ' in l}
t0 = (out / 'plan.json').stat().st_mtime
for d in sorted(p for p in out.iterdir() if p.is_dir()):
    tail = (d / 'run.log').read_text().rstrip().splitlines()[-1]
    if not ('clear map database' in tail and (d / 'map.msg').exists()):
        print('INCOMPLETE (left for the runner to redo)', d.name)
        continue
    if d.name not in done:
        postprocess(d)
        print('postprocessed', d.name)
    # mark as finished so a resumed repeat_runner.py skips it instead of deleting and re-running it
    if not (d / 'repeat_done.json').exists():
        cond = json.loads((d / 'run.json').read_text()).get('condition')
        (d / 'repeat_done.json').write_text(json.dumps(dict(run=d.name, condition=cond, finished_by='finish_repeats.py'), indent=2))
verify(raw, manifest)
print('raw manifest OK')
G, T = ROOT / 'output/integrated_wifi', ROOT / 'output/toolchain/install'
b = json.loads((G / 'build_success.json').read_text())
assert sha(G / 'runner-build/run_session') == b['runner_sha256'] and sha(G / 'install/lib/libstella_vslam.so') == b['library_sha256']
assert sha(T / 'bin/run_session') == json.loads((base / 'run.json').read_text())['runner_sha256']
print('builds OK')
newer = [str(p) for p in base.rglob('*') if p.is_file() and p.stat().st_mtime > t0]
print('baseline files modified after start:', newer or 'none')
