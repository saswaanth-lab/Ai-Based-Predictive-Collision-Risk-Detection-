"""Motion estimation and collision-risk logic (no AI libraries needed)."""
from collections import deque
import numpy as np

SAFE, CAUTION, HIGH = 0, 1, 2


class Track:
    """Recent ground positions of one object, with a smoothed velocity."""

    def __init__(self, window=0.8):
        self.window = window          # seconds of history used
        self.history = deque()        # (time, x, y)

    def add(self, t, point):
        # A long gap means old positions are no longer trustworthy
        if self.history and t - self.history[-1][0] > self.window:
            self.history.clear()
        self.history.append((t, float(point[0]), float(point[1])))
        while t - self.history[0][0] > self.window:
            self.history.popleft()

    @property
    def position(self):
        return np.array(self.history[-1][1:])

    def velocity(self, min_speed):
        """Least-squares line fit: much less jittery than frame-to-frame."""
        if len(self.history) < 4:
            return None
        data = np.array(self.history)
        t = data[:, 0] - data[:, 0].mean()
        if t @ t < 1e-6:
            return None
        v = t @ (data[:, 1:] - data[:, 1:].mean(axis=0)) / (t @ t)
        return v if np.linalg.norm(v) >= min_speed else np.zeros(2)


def assess(ped, veh, cfg):
    """Return (level, seconds_to_closest_approach) for one pair."""
    vp = ped.velocity(cfg["min_speed"])
    vv = veh.velocity(cfg["min_speed"])
    if vp is None or vv is None or not vv.any():
        return SAFE, None             # unknown motion or parked vehicle

    p = ped.position - veh.position   # pedestrian relative to vehicle
    v = vp - vv                       # relative velocity
    speed2 = v @ v
    if speed2 < 1e-9 or p @ v >= 0:
        return SAFE, None             # not getting closer

    t = -(p @ v) / speed2             # time of closest approach
    miss = np.linalg.norm(p + v * t)  # distance at that time

    if miss <= cfg["danger_dist"] and t <= cfg["high_ttc"]:
        return HIGH, t
    if miss <= cfg["caution_dist"] and t <= cfg["caution_ttc"]:
        return CAUTION, t
    return SAFE, t


class Alarm:
    """Stops the warning from flickering on and off."""

    def __init__(self, confirm=3, hold=1.5):
        self.confirm, self.hold = confirm, hold
        self.counts = [0, 0, 0]
        self.until = [0.0, 0.0, 0.0]

    def update(self, level, t):
        for lv in (CAUTION, HIGH):
            self.counts[lv] = self.counts[lv] + 1 if level >= lv else 0
            if self.counts[lv] >= self.confirm:
                self.until[lv] = t + self.hold
        if t < self.until[HIGH]:
            return HIGH
        return CAUTION if t < self.until[CAUTION] else SAFE
