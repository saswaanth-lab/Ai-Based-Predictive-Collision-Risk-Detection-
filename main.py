"""Pedestrian-vehicle collision warning prototype.

  python main.py --source 0                  # webcam
  python main.py --source road.mp4           # video file
  python main.py --source 0 --port COM5      # with ESP32
  Press q to quit.
"""
import argparse, csv, json, re, threading, time
import cv2
import numpy as np
from ultralytics import YOLO

from risk import Track, Alarm, assess, SAFE, CAUTION

PERSON_WORDS = {"person", "people", "pedestrian", "human"}
BIKE_WORDS = {"bicycle", "bike", "motorcycle", "motorbike", "scooter", "cycle"}
VEHICLE_WORDS = {"car", "bus", "truck", "van", "vehicle", "taxi", "rickshaw",
                 "autorickshaw", "jeep", "lorry", "suv"}


def classify(names):
    """Sort a model's class names into people, vehicles and two-wheelers.
    Whole words only, so "carrot" is not a car. Works for custom models too."""
    person, vehicles, bikes = set(), set(), set()
    for i, name in names.items():
        words = {w.rstrip("s") if len(w) > 3 else w
                 for w in re.split(r"[^a-z]+", str(name).lower()) if w}
        if words & PERSON_WORDS:
            person.add(i)
        elif words & BIKE_WORDS:
            vehicles.add(i)
            bikes.add(i)
        elif words & VEHICLE_WORDS:
            vehicles.add(i)
    if not person or not vehicles:
        raise SystemExit(f"Model needs person and vehicle classes. It has: {list(names.values())}")
    return person, vehicles, bikes


NAMES = ["SAFE", "CAUTION", "HIGH RISK"]
COLORS = [(0, 200, 0), (0, 200, 255), (0, 0, 255)]


class LiveCamera:
    """Reads in a background thread and keeps only the newest frame."""

    def __init__(self, src):
        self.cap = cv2.VideoCapture(src)
        if not self.cap.isOpened():
            raise SystemExit(f"Cannot open source: {src}")
        self.frame, self.stamp, self.alive = None, 0.0, True
        self.new = threading.Condition()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while self.alive:
            ok, frame = self.cap.read()
            with self.new:
                if ok:
                    self.frame, self.stamp = frame, time.monotonic()
                else:
                    self.alive = False
                self.new.notify_all()

    def frames(self):
        last = 0.0
        while True:
            with self.new:
                self.new.wait_for(lambda: self.stamp > last or not self.alive, 2)
                if self.stamp <= last:
                    return
                frame, last = self.frame, self.stamp
            yield frame, last

    def close(self):
        self.alive = False
        self.thread.join(timeout=2)
        self.cap.release()


class VideoFile:
    """Processes every frame; time comes from the video, not the computer."""

    def __init__(self, path):
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise SystemExit(f"Cannot open video: {path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30

    def frames(self):
        i = 0
        while True:
            ok, frame = self.cap.read()
            if not ok:
                return
            yield frame, i / self.fps
            i += 1

    def close(self):
        self.cap.release()


def is_rider(person, bikes):
    """A person mostly overlapping a two-wheeler is a rider, not a pedestrian."""
    x1, y1, x2, y2 = person
    for bx1, by1, bx2, by2 in bikes:
        overlap_w = max(0, min(x2, bx2) - max(x1, bx1))
        overlap_h = max(0, min(y2, by2) - max(y1, by1))
        centred = bx1 <= (x1 + x2) / 2 <= bx2
        if centred and overlap_w * overlap_h > 0.2 * (x2 - x1) * (y2 - y1):
            return True
    return False


def near(a, b, reach=0.5):
    """Boxes are close side by side and at a similar depth in the picture."""
    gap = max(a[0] - b[2], b[0] - a[2], 0)
    size = min(a[3] - a[1], b[3] - b[1])
    return gap <= reach * size and abs(a[3] - b[3]) <= reach * size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="0")
    ap.add_argument("--model", default="yolo26n.pt")
    ap.add_argument("--imgsz", type=int, default=480)
    ap.add_argument("--conf", type=float, default=0.1,
                    help="lowest detection confidence (higher = fewer false alarms)")
    ap.add_argument("--half", action="store_true", help="16-bit maths on a GPU")
    ap.add_argument("--device", help="cpu, 0 (first GPU), intel:gpu ...")
    ap.add_argument("--port", help="ESP32 serial port, e.g. COM5")
    ap.add_argument("--calib", help="JSON file for real-world distances")
    ap.add_argument("--save", help="save annotated video (.mp4)")
    ap.add_argument("--no-show", action="store_true")
    args = ap.parse_args()

    # Without calibration, the unit is "one frame width"
    cfg = dict(danger_dist=0.07, caution_dist=0.15, min_speed=0.02,
               high_ttc=2.0, caution_ttc=4.0)
    H = None
    if args.calib:
        with open(args.calib) as f:
            c = json.load(f)
        H = cv2.getPerspectiveTransform(np.float32(c["image_points"]),
                                        np.float32(c["world_points"]))
        cfg.update({k: c[k] for k in cfg if k in c})

    link = None
    if args.port:
        import serial
        link = serial.Serial(args.port, 115200, timeout=0, write_timeout=0.1)

    model = YOLO(args.model, task="detect")
    PERSON_IDS, VEHICLE_IDS, BIKE_IDS = classify(model.names)
    run = dict(conf=args.conf, imgsz=args.imgsz, verbose=False,
               classes=sorted(PERSON_IDS | VEHICLE_IDS))
    if args.half:
        run["half"] = True
    if args.device:
        run["device"] = args.device
    live = args.source.isdigit() or "://" in args.source
    source = (LiveCamera(int(args.source) if args.source.isdigit() else args.source)
              if live else VideoFile(args.source))

    tracks, alarm = {}, Alarm()
    writer, shown_level, last_send, fps = None, SAFE, 0.0, 0.0
    log_file = open("events.csv", "a", newline="")
    log = csv.writer(log_file)

    try:
        for frame, t in source.frames():
            start = time.perf_counter()
            r = model.track(frame, persist=True, tracker="bytetrack.yaml",
                            **run)[0]

            objects = []
            if r.boxes.id is not None:
                objects = list(zip(r.boxes.xyxy.cpu().numpy(),
                                   r.boxes.cls.int().tolist(),
                                   r.boxes.id.int().tolist()))
            bikes = [b for b, c, _ in objects if c in BIKE_IDS]

            peds, vehicles = [], []
            for box, cls, tid in objects:
                if cls in PERSON_IDS and is_rider(box, bikes):
                    continue
                foot = np.float32([(box[0] + box[2]) / 2, box[3]])
                if H is None:
                    point = foot / frame.shape[1]
                else:
                    point = cv2.perspectiveTransform(foot.reshape(1, 1, 2), H)[0, 0]
                track = tracks.setdefault((cls in PERSON_IDS, tid), Track())
                track.add(t, point)
                (peds if cls in PERSON_IDS else vehicles).append((box, tid, track, foot))

            # Check every pedestrian against every vehicle
            levels, worst, info = {}, SAFE, None
            for _, pid, ped, pf in peds:
                for _, vid, veh, vf in vehicles:
                    level, ttc = assess(ped, veh, cfg)
                    if level == SAFE:
                        continue
                    for key in ((True, pid), (False, vid)):
                        levels[key] = max(level, levels.get(key, SAFE))
                    if level > worst:
                        worst, info = level, (pid, vid, ttc)
                    cv2.line(frame, pf.astype(int), vf.astype(int), COLORS[level], 2)

            # Close to a vehicle, moving or not: at least CAUTION
            things = [(True, p) for p in peds] + [(False, v) for v in vehicles]
            for i, (a_ped, a) in enumerate(things):
                for b_ped, b in things[i + 1:]:
                    if (a_ped and b_ped) or not near(a[0], b[0]):
                        continue
                    for key in ((a_ped, a[1]), (b_ped, b[1])):
                        levels[key] = max(CAUTION, levels.get(key, SAFE))
                    worst = max(worst, CAUTION)

            state = alarm.update(worst, t)
            if state != shown_level:
                if state > shown_level and info:
                    log.writerow([time.strftime("%F %T"), NAMES[state], *info[:2],
                                  f"{info[2]:.1f}"])
                    log_file.flush()
                shown_level = state
                last_send = 0.0                    # send the change at once
            if link and time.monotonic() - last_send > 0.3:
                link.write(str(state).encode())    # also acts as a heartbeat
                last_send = time.monotonic()

            # Forget objects not seen for 2 seconds
            tracks = {k: v for k, v in tracks.items() if t - v.history[-1][0] < 2}

            for group, is_ped in ((peds, True), (vehicles, False)):
                for box, tid, _, _ in group:
                    color = COLORS[levels.get((is_ped, tid), SAFE)]
                    x1, y1, x2, y2 = box.astype(int)
                    cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                    cv2.putText(frame, f"{'PED' if is_ped else 'VEH'} {tid}",
                                (x1, max(y1 - 5, 12)), 0, 0.5, color, 2)

            now_fps = 1 / max(time.perf_counter() - start, 1e-6)
            fps = now_fps if fps == 0 else 0.9 * fps + 0.1 * now_fps
            cv2.rectangle(frame, (0, 0), (frame.shape[1], 34), (0, 0, 0), -1)
            cv2.putText(frame, f"{NAMES[state]}   {fps:.0f} FPS", (10, 24),
                        0, 0.7, COLORS[state], 2)

            if args.save:
                if writer is None:
                    out_fps = 20 if live else source.fps
                    writer = cv2.VideoWriter(args.save,
                                             cv2.VideoWriter_fourcc(*"mp4v"),
                                             out_fps, frame.shape[1::-1])
                writer.write(frame)
            if not args.no_show:
                cv2.imshow("Pedestrian safety", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    finally:
        if link:
            link.write(b"0")
            link.close()
        source.close()
        log_file.close()
        if writer:
            writer.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
