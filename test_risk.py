"""Run: python test_risk.py  (checks the risk logic without a camera)"""
from risk import Track, Alarm, assess, SAFE, CAUTION, HIGH

CFG = dict(danger_dist=1.5, caution_dist=3.5, min_speed=0.3,
           high_ttc=2.0, caution_ttc=4.0)


def moving(x, y, vx, vy):
    track = Track()
    for i in range(10):
        t = i * 0.05
        track.add(t, (x + vx * t, y + vy * t))
    return track


def level(ped, veh):
    return assess(ped, veh, CFG)[0]


assert level(moving(10, -1.5, 0, 1.4), moving(0, 0, 8, 0)) == HIGH     # crossing
assert level(moving(10, -1.5, 0, 1.4), moving(0, 0, -8, 0)) == SAFE    # moving away
assert level(moving(10, -1.5, 0, 1.4), moving(0, 0, 0, 0)) == SAFE     # parked
assert level(moving(20, -4, 0, 1.4), moving(0, 0, 7, 0)) == CAUTION    # a bit later
assert level(moving(10, 8, 0, 0), moving(0, 0, 8, 0)) == SAFE          # on footpath

alarm = Alarm(confirm=3, hold=1.0)
assert [alarm.update(HIGH, t) for t in (0, .1, .2)] == [SAFE, SAFE, HIGH]
assert alarm.update(SAFE, 0.5) == HIGH
assert alarm.update(SAFE, 2.0) == SAFE
print("All risk tests passed")
