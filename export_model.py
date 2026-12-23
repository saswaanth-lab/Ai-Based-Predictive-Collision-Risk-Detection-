"""Convert a model to a faster format for your hardware.

  python export_model.py yolo26n.pt --format openvino --imgsz 480   (Intel CPU/GPU)
  python export_model.py yolo26n.pt --format engine --half          (NVIDIA GPU)
  python export_model.py yolo26n.pt --format ncnn                   (Raspberry Pi)
Then run:  python main.py --source 0 --model yolo26n_openvino_model --imgsz 480
Use the SAME --imgsz when running as when exporting.
"""
import argparse
from ultralytics import YOLO

ap = argparse.ArgumentParser()
ap.add_argument("model")
ap.add_argument("--format", default="openvino",
                choices=["openvino", "onnx", "engine", "ncnn"])
ap.add_argument("--imgsz", type=int, default=480)
ap.add_argument("--half", action="store_true")
args = ap.parse_args()
out = YOLO(args.model).export(format=args.format, imgsz=args.imgsz, half=args.half)
print("\nCreated:", out)
print(f"Run with: python main.py --source 0 --model {out} --imgsz {args.imgsz}")
