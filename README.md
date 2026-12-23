# Pedestrian collision warning prototype

Camera -> YOLO26n detection -> ByteTrack IDs -> speed and path prediction
-> SAFE / CAUTION / HIGH RISK -> ESP32 lights and buzzer.

## Run (Python 3.10+)
    pip install -r requirements.txt
    python test_risk.py
    python main.py --source 0                    # webcam
    python main.py --source road.mp4 --save out.mp4

The model downloads on first run (internet needed once).

## ESP32
1. Upload esp32_warning.ino with the Arduino IDE.
2. Wiring: green LED GPIO25, yellow 26, red 27 (each with a 220 ohm resistor),
   small active buzzer GPIO14, all to GND.
3. Close the Serial Monitor, then: python main.py --source 0 --port COM5
   (Linux: /dev/ttyUSB0)

## Make it faster
- Smaller input: --imgsz 320 (small or far objects may be missed).
- Intel CPU:   yolo export model=yolo26n.pt format=openvino imgsz=480
               python main.py --model yolo26n_openvino_model
- Raspberry Pi: export with format=ncnn
- NVIDIA GPU / Jetson: export with format=engine
- --no-show skips drawing the window.

## Better accuracy (calibration)
Without it, distances are fractions of the picture width and ignore perspective.
1. Mark a rectangle on the road or model and measure it (for example 60 x 90 cm).
2. Copy calibration_example.json, put the 4 pixel positions of the corners in
   image_points (same order as world_points) at your camera resolution.
3. Set danger_dist, caution_dist (same unit) and min_speed (unit per second).
4. python main.py --source 0 --calib my_calibration.json
The camera must not move afterwards.

## Limits
- Pretrained on real-world objects: toy cars and figures may be missed.
- No auto-rickshaw class in the default model.
- Predicts straight-line motion, so sudden turns or stops are not foreseen.
- Events are saved to events.csv. No dashboard or extra sensors yet.
- A demonstration only, not safe for controlling real traffic.

## Dashboard app (browser)
    pip install -r requirements.txt
    python app.py
Open http://127.0.0.1:5000 in Chrome or Edge. Choose a source (webcam or upload
a video), press Start. Features: live analysed video, risk banner, simulated
roadside sign, counts and FPS, event log with photos, CSV download,
sensitivity sliders, ESP32 connect and test buttons.
Press Ctrl+C in the terminal to close the app.
Files: app.py (server), engine.py (AI loop), static/index.html (dashboard).
Use `python app.py --host 0.0.0.0` to open it from a phone on the same Wi-Fi.

## Faster and more accurate (real-time tuning)
1. Measure:      python benchmark.py road.mp4 yolo26n.pt --imgsz 480
2. Speed up:     python export_model.py yolo26n.pt --format openvino --imgsz 480
                 python benchmark.py road.mp4 yolo26n.pt yolo26n_openvino_model
                 python main.py --source 0 --model yolo26n_openvino_model
   (NVIDIA GPU: --format engine --half, then run with --half)
3. Spend the speed on accuracy: export again with --imgsz 640, or use yolo26s.pt.
4. Fewer false alarms: raise --conf (for example 0.3). More detections: lower it.
5. Best accuracy for toy models: extract_frames.py -> label pictures
   (Roboflow, CVAT or Label Studio, export "YOLO") -> train.py -> --model best.pt
Custom class names should contain words like person, car, bus, truck, motorcycle.

## Web application (one click)
Double-click start_app.bat (or run python app.py). The browser opens by itself.
Choose "This browser's camera", "Webcam", or a video file, then press Start.
"This browser's camera" works at http://127.0.0.1:5000 on the same computer.
Phones need https to share their camera, so use the IP Webcam app instead.
