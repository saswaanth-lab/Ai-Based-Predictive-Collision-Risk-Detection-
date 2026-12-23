"""Train the detector on your own labelled pictures.

  python train.py --data dataset/data.yaml --epochs 60
Result: runs/detect/train*/weights/best.pt
Use it:  python main.py --source 0 --model path\to\best.pt
Class names should contain words like: person, car, bus, truck, motorcycle.
"""
import argparse
from ultralytics import YOLO

ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--model", default="yolo26n.pt")
ap.add_argument("--epochs", type=int, default=60)
ap.add_argument("--imgsz", type=int, default=480)
ap.add_argument("--batch", type=int, default=8)
args = ap.parse_args()
result = YOLO(args.model).train(data=args.data, epochs=args.epochs, imgsz=args.imgsz,
                                batch=args.batch, patience=20)
print("Finished. Best model is in:", result.save_dir)
