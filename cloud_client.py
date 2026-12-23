"""Sends events and status from this computer to the online dashboard."""
import json, queue, threading, time
import requests


class CloudClient:
    def __init__(self, engine, url, key, site_id, interval=10.0):
        self.engine, self.url = engine, url.rstrip("/")
        self.site_id, self.interval = site_id, interval
        self.queue = queue.Queue(maxsize=200)
        self.session = requests.Session()
        self.session.headers["X-API-Key"] = key
        self.last_preview = 0
        self.last_level = 0
        engine.status["cloud"] = "starting"
        threading.Thread(target=self._loop, daemon=True).start()

    def push_event(self, event, snapshot_path):
        """Queue an event; if the internet is down it waits and retries."""
        try:
            self.queue.put_nowait((event, snapshot_path))
        except queue.Full:
            try:
                self.queue.get_nowait()          # drop the oldest
            except queue.Empty:
                pass
            self.queue.put_nowait((event, snapshot_path))

    # ---- network calls
    def _post(self, path, meta, files=None):
        resp = self.session.post(self.url + path, data={"meta": json.dumps(meta)},
                                 files=files, timeout=10)
        if resp.status_code in (401, 403):
            raise RuntimeError("wrong key")
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RuntimeError(f"server {resp.status_code}")
        return resp.status_code < 400

    def _send_event(self, event, path):
        meta = dict(site_id=self.site_id, uid=event["uid"], ts=event["ts"],
                    location=event["location"], level=event["level"],
                    objects=event["objects"], ttc=event["ttc"])
        files = None
        try:
            files = {"snapshot": ("s.jpg", open(path, "rb"), "image/jpeg")}
        except OSError:
            pass
        try:
            self._post("/api/ingest/event", meta, files)
        finally:
            if files:
                files["snapshot"][1].close()

    def _send_heartbeat(self):
        e = self.engine
        s = e.status
        meta = dict(site_id=self.site_id, name=e.cfg["location"], status={
            k: s[k] for k in ("running", "level", "fps", "peds", "vehicles",
                               "ttc", "high_count", "caution_count")})
        files = None
        if s["running"] and e.preview and e.preview_no != self.last_preview:
            files = {"frame": ("f.jpg", e.preview, "image/jpeg")}
            self.last_preview = e.preview_no
        self._post("/api/ingest/heartbeat", meta, files)
        self.last_level = s["level"]

    # ---- background loop
    def _loop(self):
        pending, last_beat, wait = None, 0.0, 2.0
        while True:
            try:
                if pending is None:
                    try:
                        pending = self.queue.get(timeout=0.5)
                    except queue.Empty:
                        pass
                if pending:
                    self._send_event(*pending)
                    pending = None
                else:
                    due = time.monotonic() - last_beat
                    changed = self.engine.status["level"] != self.last_level
                    if due >= self.interval or (changed and due >= 1):
                        self._send_heartbeat()
                        last_beat = time.monotonic()
                self.engine.status["cloud"] = "connected"
                wait = 2.0
            except Exception as exc:
                self.engine.status["cloud"] = f"error: {exc}"[:80]
                time.sleep(wait)
                wait = min(wait * 2, 30)
