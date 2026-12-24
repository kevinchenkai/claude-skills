# YOLO detection and tracking

YOLO26 (Ultralytics) for objects, people, masks, poses and video tracking, plus YOLOE-26 for detection by English phrase. Deployed and tested on `ssh vscode` (H20, driver 615) on 2026-12-24 with pretrained weights only; nothing is fine-tuned.

**On game footage the pretrained weights find characters, not UI.** Read the next section before promising anything else.

## What works on game frames

Checked by eye on a few frames, not scored against labels.

| Target | Result | Use |
| --- | --- | --- |
| Game characters (3D MMO, cinematic CG) | Usable. In two MMO frames `yolo26x` found 3 of about 5 and all 5 characters; `--text person` found more, with more false hits | `yolo26x`, or `--text person` |
| Poses and masks of characters | Usable on one CG frame | `yolo26m-pose`, `yolo26m-seg` |
| Tracking | Works; ids restart at every cut. A 22 s clip with cuts gave 45 ids | `--track`, one shot per file |
| Buttons, skill icons, health bars, minimap, playing cards | **Not usable.** Skill icons came back as "playing card", a Continue button as "health bar" | Fine-tune on labelled frames; ask a local VLM meanwhile |
| Pixel-art and first-person views | Unreliable: a hand holding a gun was "person" at 0.70 | Fine-tune |
| Full-screen screenshots | Expect stray `tv` / `cell phone` boxes around the whole UI | `--classes person` |

## Environment and weights

| Item | Value |
| --- | --- |
| Python | `/nfs/envs/det-yolo/bin/python`, called directly. ultralytics 8.4.254, torch 2.16.0+cu132, so the driver must support CUDA 13. CephFS `/nfs` only |
| Rebuild | `/nfs/envs/.build/det/build-det-yolo.sh`, frozen versions beside it |
| Weights | `/home/share/models/YOLO26/`: `yolo26{s,m,x}.pt`, `yolo26m-seg.pt`, `yolo26m-pose.pt`, `yoloe-26l-seg.pt`, `mobileclip2_b.ts` (text encoder for `--text`). Check with `sha256sum -c SHA256SUMS` |
| Classes | The 80 COCO classes, except YOLOE, which takes any phrase |
| License | AGPL-3.0 for code and weights. The user cleared it on 2026-12-24 for internal use, not for external products. RF-DETR (N to L) and D-FINE are Apache-2.0 alternatives |

**No outbound traffic by default.** Ultralytics normally sends usage analytics, downloads missing weights and pip-installs packages by itself. This env's `sitecustomize.py` sets `YOLO_OFFLINE=true` and `YOLO_AUTOINSTALL=false`, and its settings have `sync` off. A missing weight therefore fails instead of downloading. Other envs with ultralytics do not have this protection.

## Run

Pipe the script over stdin; nothing needs deploying. Pick a free card first (GPU0–1 on `vscode` usually hold a vLLM).

```bash
S=<skill dir>/scripts
Y='CUDA_VISIBLE_DEVICES=2 OMP_NUM_THREADS=8 /nfs/envs/det-yolo/bin/python -'
ssh vscode "$Y /path/a.jpg /path/b.png --imgsz 1280 --save /tmp/ck-yolo --out /tmp/ck-yolo.jsonl" < $S/yolo_run.py
ssh vscode "$Y /path/a.mp4 --track --classes person --save /tmp/ck-yolo --out /tmp/ck-yolo.jsonl" < $S/yolo_run.py
ssh vscode "$Y /path/a.jpg --text 'person,horse' --conf 0.3" < $S/yolo_run.py
ssh vscode "$Y /path/a.jpg --model yolo26m-pose" < $S/yolo_run.py
```

- Output is one JSON object per detection: `src frame t cls conf box id kpts`, box in pixels as x1,y1,x2,y2. Masks are only drawn with `--save`, not written to JSON.
- The last stderr line is `YOLO_DONE` with counts. Zero detections still exits 0. Missing files, weights or class names exit 1.
- Use `--imgsz 1280` for full-screen game frames; the default 640 shrinks small characters.
- Look at the `--save` images before trusting counts.

## Speed

One H20, 1080p input, `imgsz=640`, decode excluded, pre- and post-processing included:

| Model | ms per image, batch 1 | ms per image, batch 16 |
| --- | ---: | ---: |
| `yolo26s` | 8.6 | 1.7 |
| `yolo26m` | 8.1 | 2.6 |
| `yolo26x` | 12.4 | 5.0 |
| `yolo26m-seg` | 11.3 | 3.5 |
| `yolo26m-pose` | 9.0 | 2.8 |
| `yoloe-26l-seg` | 14.2 | 3.7 |

VRAM stayed under 3 GB. `yolo_run.py` runs batch 1; at 1280 with tracking it took about 20 ms per frame. For large jobs call the Python API with a list of images.

## ComfyUI

ComfyUI does not replace this env. Core 0.45.0 has no YOLO node: it has `RTDETR_detect` (weights missing from the team store) and SAM 3.1 nodes (`SAM3_Detect`, `SAM3_VideoTrack`; weights present, not tested here). YOLO appears there only as `ultralytics/bbox/face_yolov8m.pt`, used by the FaceRefine plugin. That plugin imports `ultralytics`, which the old `/nfs/envs/comfyui` has (8.4.146) but `comfyui-cu134` and the offline packages do not (checked 2026-12-24), so confirm the import before using FaceRefine on a fresh cu134 lane.

## Not tested

Fine-tuning, accuracy on labelled game data, CUDA 12 hosts, TensorRT/ONNX export, live streams, and detection as a service.
