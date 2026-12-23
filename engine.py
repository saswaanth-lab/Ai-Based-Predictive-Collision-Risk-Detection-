"""Background engine: runs detection, tracking and risk analysis for the app."""
import csv, os, queue, threading, time, uuid
import cv2
import numpy as np
from ultralytics import YOLO

from main import (LiveCamera, VideoFile, is_rider, near,
                  classify, NAMES, COLORS)
from risk import Track, Alarm, assess, SAFE, CAUTION, HIGH

DEFAULTS = dict(location="Junction 1", danger_dist=0.07, caution_dist=0.15,
                high_ttc=2.0, caution_ttc=4.0, reach=0.5, imgsz=480,
                min_speed=0.02)
LIMITS = dict(danger_dist=(0.01, 0.5), caution_dist=(0.02, 0.8),
              high_ttc=(0.5, 8), caution_ttc=(1, 15), reach=(0.1, 3),
              imgsz=(160, 960))


class BrowserSource:
    """Frames sent by the web page from the browser's own camera."""

    def __init__(self):
        self.q, self.alive = queue.Queue(maxsize=1), True

    def push(self, frame):
        try:
            self.q.get_nowait()                 # keep only the newest frame
        except queue.Empty:
            pass
        try:
            self.q.put_nowait((frame, time.monotonic()))
        except queue.Full:
            pass

    def frames(self):
        idle = 0
        while self.alive:
            try:
                yield self.q.get(timeout=0.5)
                idle = 0
            except queue.Empty:
                idle += 1
                if idle > 20:                   # 10 s without frames: stop
                    return

    def close(self):
        self.alive = False


class Engine:
    def __init__(self, model_name="yolo26n.pt"):
        self.model_name, self.model = model_name, None
        self.opts = dict(conf=0.1)          # conf, half, device
        self.ids = None
        self.model_lock = threading.Lock()
        self.cfg = dict(DEFAULTS)
        self.stop_flag = threading.Event()
        self.thread = None
        self.cond = threading.Condition()
        self.jpeg, self.frame_no = None, 0
        self.events, self.event_no = [], 0
        self.csv_lock = threading.Lock()
        self.link, self.link_lock = None, threading.Lock()
        self.test_until = 0.0
        self.cloud = None
        self.browser = None
        self.preview, self.preview_no = None, 0
        self.status = dict(running=False, loading=False, level=0, fps=0.0,
                           peds=0, vehicles=0, ttc=None, source="", error="",
                           high_count=0, caution_count=0, serial="", cloud="")
        os.makedirs("snapshots", exist_ok=True)

    # ---------- settings ----------
    def update_settings(self, data):
        for key, value in data.items():
            if key == "location":
                self.cfg[key] = str(value)[:40] or DEFAULTS[key]
            elif key in LIMITS:
                lo, hi = LIMITS[key]
                self.cfg[key] = min(max(float(value), lo), hi)
                if key == "imgsz":
                    self.cfg[key] = int(self.cfg[key] // 32 * 32)

    # ---------- model ----------
    def load_model(self):
        with self.model_lock:
            if self.model is None:
                self.status["loading"] = True
                try:
                    self.model = YOLO(self.model_name, task="detect")
                    self.ids = classify(self.model.names)
                finally:
                    self.status["loading"] = False

    # ---------- ESP32 ----------
    def connect_serial(self, port):
        import serial
        self.disconnect_serial()
        with self.link_lock:
            self.link = serial.Serial(port, 115200, timeout=0, write_timeout=0.2)
            self.status["serial"] = port

    def disconnect_serial(self):
        with self.link_lock:
            if self.link:
                try:
                    self.link.write(b"0")
                    self.link.close()
                except Exception:
                    pass
            self.link, self.status["serial"] = None, ""

    def _send(self, level):
        with self.link_lock:
            if self.link:
                try:
                    self.link.write(str(level).encode())
                except Exception:
                    self.link, self.status["serial"] = None, ""

    def test_serial(self, level):
        """Hold a test level on the ESP32 for 3 seconds."""
        self.test_until = time.monotonic() + 3

        def run():
            while time.monotonic() < self.test_until:
                self._send(level)
                time.sleep(0.3)
            self._send(0)
        threading.Thread(target=run, daemon=True).start()

    # ---------- start / stop ----------
    def start(self, source, loop=True):
        self.stop()
        source = str(source).strip()
        live = source.isdigit() or "://" in source or source == "browser"
        if not live and not os.path.isfile(source):
            self.status["error"] = f"File not found: {source}"
            return False
        self.stop_flag.clear()
        self.status.update(error="", source=source, running=True,
                           high_count=0, caution_count=0)
        self.thread = threading.Thread(target=self._run, args=(source, live, loop),
                                       daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.stop_flag.set()
        if self.browser:
            self.browser.close()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)
        self.status["running"] = False

    def _run(self, source, live, loop):
        st = self.status
        try:
            self.load_model()
            while not self.stop_flag.is_set():
                if source == "browser":
                    src = self.browser = BrowserSource()
                elif live:
                    src = LiveCamera(int(source) if source.isdigit() else source)
                else:
                    src = VideoFile(source)
                try:
                    self._process(src, live)
                finally:
                    src.close()
                if live or not loop:
                    break
        except (Exception, SystemExit) as exc:
            st["error"] = str(exc) or exc.__class__.__name__
        finally:
            self.browser = None
            st.update(running=False, level=0, fps=0.0, peds=0, vehicles=0, ttc=None)
            self._send(0)

    def push_browser_frame(self, jpeg):
        """Called by the web server for each picture from the browser camera."""
        source = self.browser
        if source is None:
            return False
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return False
        source.push(frame)
        return True

    # ---------- main loop ----------
    def _process(self, src, live):
        st, cfg = self.status, self.cfg
        tracks, alarm = {}, Alarm()
        shown, last_send, fps, persist = SAFE, 0.0, 0.0, False
        wall0 = time.monotonic()
        last_prev = 0.0

        for frame, t in src.frames():
            if self.stop_flag.is_set():
                return
            if not live:                        # play video files in real time
                wait = t - (time.monotonic() - wall0)
                if wait > 0 and self.stop_flag.wait(wait):
                    return
            start = time.perf_counter()

            person_ids, vehicle_ids, bike_ids = self.ids
            r = self.model.track(frame, persist=persist, tracker="bytetrack.yaml",
                                 classes=sorted(person_ids | vehicle_ids),
                                 imgsz=int(cfg["imgsz"]), verbose=False,
                                 **self.opts)[0]
            persist = True

            objects = []
            if r.boxes.id is not None:
                objects = list(zip(r.boxes.xyxy.cpu().numpy(),
                                   r.boxes.cls.int().tolist(),
                                   r.boxes.id.int().tolist()))
            bikes = [b for b, c, _ in objects if c in bike_ids]

            peds, vehicles = [], []
            for box, cls, tid in objects:
                if cls in person_ids and is_rider(box, bikes):
                    continue
                foot = np.float32([(box[0] + box[2]) / 2, box[3]])
                track = tracks.setdefault((cls in person_ids, tid), Track())
                track.add(t, foot / frame.shape[1])
                (peds if cls in person_ids else vehicles).append((box, tid, track, foot))

            levels, worst, info = {}, SAFE, None
            for _, pid, ped, pf in peds:
                for _, vid, veh, vf in vehicles:
                    level, ttc = assess(ped, veh, cfg)
                    if level == SAFE:
                        continue
                    for key in ((True, pid), (False, vid)):
                        levels[key] = max(level, levels.get(key, SAFE))
                    if level > worst:
                        worst, info = level, (f"PED {pid}", f"VEH {vid}", ttc)
                    cv2.line(frame, pf.astype(int), vf.astype(int), COLORS[level], 2)

            things = [(True, p) for p in peds] + [(False, v) for v in vehicles]
            for i, (a_ped, a) in enumerate(things):
                for b_ped, b in things[i + 1:]:
                    if (a_ped and b_ped) or not near(a[0], b[0], cfg["reach"]):
                        continue
                    for key in ((a_ped, a[1]), (b_ped, b[1])):
                        levels[key] = max(CAUTION, levels.get(key, SAFE))
                    if worst < CAUTION:
                        worst = CAUTION
                        info = (f"{'PED' if a_ped else 'VEH'} {a[1]}",
                                f"{'PED' if b_ped else 'VEH'} {b[1]}", None)

            state = alarm.update(worst, t)
            new_event = state > shown and info is not None
            if state != shown:
                shown, last_send = state, 0.0
            if time.monotonic() > self.test_until and time.monotonic() - last_send > 0.3:
                self._send(state)
                last_send = time.monotonic()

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
            if frame.shape[1] > 960:
                scale = 960 / frame.shape[1]
                frame = cv2.resize(frame, None, fx=scale, fy=scale)

            if self.cloud and time.monotonic() - last_prev > 3:
                last_prev = time.monotonic()
                small = frame if frame.shape[1] <= 480 else cv2.resize(
                    frame, (480, int(frame.shape[0] * 480 / frame.shape[1])))
                ok, pbuf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 55])
                if ok:
                    self.preview, self.preview_no = pbuf.tobytes(), self.preview_no + 1

            if new_event:
                self._log_event(state, info, frame)
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                with self.cond:
                    self.jpeg, self.frame_no = buf.tobytes(), self.frame_no + 1
                    self.cond.notify_all()
            st.update(level=state, fps=round(fps, 1), peds=len(peds),
                      vehicles=len(vehicles), ttc=info[2] if info else None)

    def _log_event(self, level, info, frame):
        self.event_no += 1
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        snap = f"{time.strftime('%Y%m%d_%H%M%S')}_{self.event_no}.jpg"
        snap_path = os.path.join("snapshots", snap)
        cv2.imwrite(snap_path, frame)
        ttc = None if info[2] is None else round(float(info[2]), 1)
        event = dict(uid=uuid.uuid4().hex, ts=time.time(), time=stamp, location=self.cfg["location"], level=NAMES[level],
                     objects=f"{info[0]} / {info[1]}", ttc=ttc, snapshot=snap)
        if self.cloud:
            self.cloud.push_event(event, snap_path)
        self.events.insert(0, event)
        del self.events[200:]
        self.status["high_count" if level == HIGH else "caution_count"] += 1
        with self.csv_lock:
            new = not os.path.exists("events.csv") or os.path.getsize("events.csv") == 0
            with open("events.csv", "a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "location", "level", "objects", "ttc_s", "snapshot"])
                w.writerow([stamp, event["location"], event["level"],
                            event["objects"], ttc, snap])
