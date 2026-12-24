#!/usr/bin/env python3
"""YOLO26 on images or video: detect / segment / pose / text-prompt detection, optional tracking. JSONL out.

usage: /nfs/envs/det-yolo/bin/python yolo_run.py SRC... [--model yolo26x] [--text "health bar,enemy"] [--track]
                                     [--out a.jsonl] [--save DIR] [--conf 0.25] [--imgsz 640] [--classes person,car]
One JSON line per detection: src frame [t] cls conf box[x1,y1,x2,y2 in px] [id] [kpts]. Last stderr line: YOLO_DONE.
"""
import argparse, json, os, sys, time
from collections import Counter
from pathlib import Path

W = Path(os.environ.get("YOLO_MODELS", "/home/share/models/YOLO26"))
VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", nargs="+")
    ap.add_argument("--model", help="name in the weight dir or a path; default yolo26x, or yoloe-26l-seg with --text")
    ap.add_argument("--text", help="comma-separated English phrases; open-vocabulary detection")
    ap.add_argument("--classes", help="keep only these class names, comma-separated")
    ap.add_argument("--track", action="store_true", help="assign ids across video frames")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--device", default="0", help="GPU index after CUDA_VISIBLE_DEVICES, or cpu")
    ap.add_argument("--out", help="JSONL path; default stdout")
    ap.add_argument("--save", help="directory for annotated images / videos")
    a = ap.parse_args()

    import cv2
    from ultralytics import YOLO

    name = a.model or ("yoloe-26l-seg" if a.text else "yolo26x")
    path = Path(name) if Path(name).exists() else W / (name if name.endswith(".pt") else name + ".pt")
    if not path.exists():
        sys.exit(f"no weights: {path}")
    missing = [s for s in a.src if not Path(s).is_file()]
    if missing:
        sys.exit(f"no such file: {missing}")
    model = YOLO(str(path))
    if a.text:
        if not path.name.startswith("yoloe"):
            sys.exit("--text needs a yoloe-* model")
        model.set_classes([t.strip() for t in a.text.split(",") if t.strip()])
    keep = None
    if a.classes:
        want = {c.strip() for c in a.classes.split(",")}
        keep = [i for i, n in model.names.items() if n in want]
        if unknown := want - set(model.names.values()):
            sys.exit(f"unknown classes {sorted(unknown)}; the model knows {sorted(model.names.values())}")

    out = open(a.out, "w") if a.out else sys.stdout
    kw = dict(conf=a.conf, imgsz=a.imgsz, device=a.device, classes=keep, stream=True, verbose=False)
    frames, n, seen, ids, ms, t0 = 0, 0, Counter(), set(), 0.0, time.time()
    for src in a.src:
        video = Path(src).suffix.lower() in VIDEO
        fps = (cv2.VideoCapture(src).get(cv2.CAP_PROP_FPS) or 0) if video else 0
        model.predictor = None  # fresh tracker state per source
        writer, k = None, -1
        for k, r in enumerate(model.track(src, **kw) if a.track and video else model.predict(src, **kw)):
            frames += 1
            ms += sum(v or 0 for v in r.speed.values())
            kp = r.keypoints.data.tolist() if r.keypoints is not None else None
            for i, b in enumerate(r.boxes):
                d = {"src": src, "frame": k, "cls": r.names[int(b.cls)], "conf": round(float(b.conf), 3),
                     "box": [round(v, 1) for v in b.xyxy[0].tolist()]}
                if fps:
                    d["t"] = round(k / fps, 3)
                if b.id is not None:
                    d["id"] = int(b.id)
                    ids.add((src, d["id"]))
                if kp:
                    d["kpts"] = [[round(v, 2) for v in p] for p in kp[i]]
                out.write(json.dumps(d, ensure_ascii=False) + "\n")
                n += 1
                seen[d["cls"]] += 1
            if a.save:
                os.makedirs(a.save, exist_ok=True)
                img, dst = r.plot(), os.path.join(a.save, Path(src).stem)
                if video:
                    if writer is None:
                        writer = cv2.VideoWriter(dst + ".mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps or 25, img.shape[1::-1])
                    writer.write(img)
                else:
                    cv2.imwrite(dst + ".jpg", img)
        if writer:
            writer.release()
        if k < 0:
            sys.exit(f"no frames decoded: {src}")
    if a.out:
        out.close()
    print(f"YOLO_DONE model={path.stem} frames={frames} detections={n} tracks={len(ids)} "
          f"model_ms_per_frame={ms / max(frames, 1):.1f} wall_s={time.time() - t0:.1f} classes={dict(seen.most_common(12))}", file=sys.stderr)


if __name__ == "__main__":
    main()
