"""Web dashboard.   python app.py   then open http://127.0.0.1:5000"""
import argparse, json, os, re, threading, webbrowser
from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

from engine import Engine
from cloud_client import CloudClient

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024
engine = Engine()
os.makedirs("uploads", exist_ok=True)


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/api/status")
def status():
    return jsonify(engine.status | {"cfg": engine.cfg})


@app.get("/api/events")
def events():
    return jsonify(engine.events)


@app.post("/api/start")
def start():
    data = request.get_json(force=True)
    ok = engine.start(data.get("source", "0"), data.get("loop", True))
    return jsonify(ok=ok, error=engine.status["error"])


@app.post("/api/stop")
def stop():
    engine.stop()
    return jsonify(ok=True)


@app.post("/api/settings")
def settings():
    try:
        engine.update_settings(request.get_json(force=True))
    except (TypeError, ValueError) as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, cfg=engine.cfg)


@app.post("/api/upload")
def upload():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify(ok=False, error="No file received"), 400
    path = os.path.join("uploads", secure_filename(file.filename))
    file.save(path)
    return jsonify(ok=True, path=os.path.abspath(path))


@app.post("/api/browser_frame")
def browser_frame():
    data = request.get_data()
    if not data or len(data) > 2_000_000:
        return jsonify(ok=False), 400
    return jsonify(ok=engine.push_browser_frame(data), running=engine.status["running"])


@app.get("/api/ports")
def ports():
    try:
        from serial.tools import list_ports
        return jsonify([f"{p.device}" for p in list_ports.comports()])
    except Exception:
        return jsonify([])


@app.post("/api/serial")
def serial_connect():
    data = request.get_json(force=True)
    try:
        if data.get("disconnect"):
            engine.disconnect_serial()
        else:
            engine.connect_serial(data["port"])
    except Exception as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True)


@app.post("/api/serial/test")
def serial_test():
    engine.test_serial(int(request.get_json(force=True).get("level", 0)))
    return jsonify(ok=True)


@app.get("/snapshots/<path:name>")
def snapshot(name):
    return send_from_directory("snapshots", name)


@app.get("/events.csv")
def events_csv():
    if not os.path.exists("events.csv"):
        return Response("time,location,level,objects,ttc_s,snapshot\n",
                        mimetype="text/csv")
    return send_from_directory(".", "events.csv", as_attachment=True)


@app.get("/video")
def video():
    def stream():
        last = -1
        while True:
            with engine.cond:
                engine.cond.wait_for(lambda: engine.frame_no != last, timeout=2)
                jpeg, last = engine.jpeg, engine.frame_no
            if jpeg:
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
    return Response(stream(), mimetype="multipart/x-mixed-replace; boundary=frame")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--model", default="yolo26n.pt")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--conf", type=float, default=0.1)
    ap.add_argument("--half", action="store_true")
    ap.add_argument("--device")
    ap.add_argument("--cloud-url", default=os.environ.get("CLOUD_URL"))
    ap.add_argument("--cloud-key", default=os.environ.get("CLOUD_KEY"))
    ap.add_argument("--site-id", default=os.environ.get("SITE_ID"))
    ap.add_argument("--cloud-interval", type=float, default=10)
    args = ap.parse_args()

    saved = {}
    if os.path.exists("cloud.json"):
        with open("cloud.json") as f:
            saved = json.load(f)
    url = args.cloud_url or saved.get("url")
    key = args.cloud_key or saved.get("key")
    site = args.site_id or saved.get("site_id") or "junction-1"
    if url and key:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", site):
            raise SystemExit("site_id may only use letters, numbers, - and _")
        if url.startswith("http://") and "127.0.0.1" not in url and "localhost" not in url:
            print("WARNING: use an https:// address, or your key is sent unprotected.")
        engine.cloud = CloudClient(engine, url, key, site, args.cloud_interval)
        print(f"Cloud sync on: {url} (site '{site}')")
    engine.model_name = args.model
    engine.opts = dict(conf=args.conf)
    if args.half:
        engine.opts["half"] = True
    if args.device:
        engine.opts["device"] = args.device
    threading.Thread(target=engine.load_model, daemon=True).start()
    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
    print(f"\nOpen {url}  (Ctrl+C to stop)\n")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, threaded=True)
