"""Save pictures from a video, to label them for training.

  python extract_frames.py road.mp4 --every 10 --out dataset/images
Use videos of YOUR scene: same camera, light and toy cars/people.
"""
import argparse, os
import cv2

ap = argparse.ArgumentParser()
ap.add_argument("video")
ap.add_argument("--every", type=int, default=10, help="keep one frame in N")
ap.add_argument("--max", type=int, default=400)
ap.add_argument("--out", default="dataset/images")
args = ap.parse_args()

os.makedirs(args.out, exist_ok=True)
cap, i, saved = cv2.VideoCapture(args.video), 0, 0
stem = os.path.splitext(os.path.basename(args.video))[0]
while saved < args.max:
    ok, frame = cap.read()
    if not ok:
        break
    if i % args.every == 0:
        cv2.imwrite(os.path.join(args.out, f"{stem}_{i:05d}.jpg"), frame)
        saved += 1
    i += 1
print(f"Saved {saved} pictures to {args.out}")
