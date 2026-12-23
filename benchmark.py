"""Compare detection models on your own video.

  python benchmark.py road.mp4 yolo26n.pt yolo26n_openvino_model --imgsz 480
Prints speed (FPS) and how many people/vehicles each model finds.
Check the saved video too: more detections is not always more correct.
"""
import argparse, time
import cv2
from ultralytics import YOLO
from main import classify

ap = argparse.ArgumentParser()
ap.add_argument("video")
ap.add_argument("models", nargs="+")
ap.add_argument("--imgsz", type=int, default=480)
ap.add_argument("--frames", type=int, default=120)
ap.add_argument("--conf", type=float, default=0.25)
args = ap.parse_args()

cap, frames = cv2.VideoCapture(args.video), []
while len(frames) < args.frames:
    ok, f = cap.read()
    if not ok:
        break
    frames.append(f)
if not frames:
    raise SystemExit(f"Cannot read video: {args.video}")

print(f"{'model':32} {'ms/frame':>9} {'FPS':>7} {'objects/frame':>14} {'avg conf':>9}")
for name in args.models:
    model = YOLO(name, task="detect")
    person, vehicles, _ = classify(model.names)
    kw = dict(imgsz=args.imgsz, conf=args.conf, classes=sorted(person | vehicles),
              verbose=False)
    for f in frames[:5]:                       # warm-up, not timed
        model.predict(f, **kw)
    found, conf_sum, start = 0, 0.0, time.perf_counter()
    for f in frames:
        boxes = model.predict(f, **kw)[0].boxes
        found += len(boxes)
        conf_sum += float(boxes.conf.sum()) if len(boxes) else 0
    sec = time.perf_counter() - start
    print(f"{name[:32]:32} {1000 * sec / len(frames):9.1f} {len(frames) / sec:7.1f} "
          f"{found / len(frames):14.2f} {conf_sum / max(found, 1):9.2f}")
