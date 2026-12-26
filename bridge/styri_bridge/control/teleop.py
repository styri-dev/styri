"""Hold-to-drive: one driver per robot, the ramp, and the watchdog.

The bridge holds the watchdog, not the browser. It runs in its own thread, so a
busy event loop can't delay it. A closed connection stops the robot at once; a
silent one stops it when TELEOP messages have been missing for GAP seconds.

The browser says what the stick asks for; the bridge drives toward it. Speeding up
is ramped (ACCEL), slowing down is quick (DECEL), letting go is zero at once. A
robot's cap (control/guard.py: obstacles in its lidar) can lower the speed any time,
and that takes effect at once, not on the ramp.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger("styri_bridge")

GAP = 0.3     # seconds without a TELEOP message before the robot is stopped (limit: 0.5)
PERIOD = 0.02  # how often the watchdog looks
SEND_EVERY = 0.05  # 20 Hz to the robot while driven
ACCEL = (0.6, 2.0)  # m/s², rad/s²: speeding up
DECEL = (1.5, 4.0)  # slowing down, or turning the other way

Cap = Callable[[float, float], float]  # (linear asked, now) -> linear allowed


def _ramp(current: float, target: float, dt: float, accel: float, decel: float) -> float:
    rate = accel if abs(target) > abs(current) and target * current >= 0 else decel
    return current + max(-rate * dt, min(rate * dt, target - current))


@dataclass
class Drive:
    session: object
    last: float                                 # the last TELEOP message
    send: Callable[[float, float], None]
    on_end: Callable[[str], None]
    cap: Cap | None = None
    target: tuple[float, float] = (0.0, 0.0)    # what the stick asks for
    now: tuple[float, float] = (0.0, 0.0)       # what was last sent
    stepped: float = 0.0                        # when it was sent

    def step(self, t: float) -> tuple[float, float]:
        dt = max(0.0, t - self.stepped)
        lin = _ramp(self.now[0], self.target[0], dt, ACCEL[0], DECEL[0])
        ang = _ramp(self.now[1], self.target[1], dt, ACCEL[1], DECEL[1])
        if self.cap is not None:
            allowed = self.cap(lin, t)
            lin = allowed if abs(allowed) < abs(lin) else lin
        self.now, self.stepped = (lin, ang), t
        self.send(lin, ang)
        return self.now


class Teleop:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._drives: dict[int, Drive] = {}  # robot index -> who's driving
        self._running = False

    def driver(self, robot: int) -> object | None:
        with self._lock:
            drive = self._drives.get(robot)
            return drive.session if drive else None

    def drive(self, robot: int, session: object, linear: float, angular: float,
              send: Callable[[float, float], None], on_end: Callable[[str], None], cap: Cap | None = None) -> bool:
        """Take one held command. False when someone else is driving; the first one starts the drive."""
        with self._lock:
            drive = self._drives.get(robot)
            if drive is not None and drive.session is not session:
                return False
            now = self.clock()
            if drive is None:
                drive = self._drives[robot] = Drive(session, now, send, on_end, cap, stepped=now)
            drive.last, drive.target = now, (linear, angular)
            if now - drive.stepped >= SEND_EVERY or drive.now == (0.0, 0.0):
                drive.step(now)  # the first one goes out at once
        return True

    def sent(self, robot: int) -> tuple[float, float] | None:
        """What the robot was last told, while it's driven."""
        with self._lock:
            drive = self._drives.get(robot)
            return drive.now if drive else None

    def release(self, robot: int, reason: str, session: object | None = None) -> bool:
        """Zero velocity now, and free the lock. With a session, only if it's the driver."""
        with self._lock:
            drive = self._drives.get(robot)
            if drive is None or (session is not None and drive.session is not session):
                return False
            del self._drives[robot]
            drive.send(0.0, 0.0)
        drive.on_end(reason)
        return True

    def disconnected(self, session: object) -> None:
        with self._lock:
            robots = [r for r, d in self._drives.items() if d.session is session]
        for robot in robots:
            self.release(robot, "connection_closed", session)

    def check(self) -> None:
        """One watchdog pass: stop the silent ones, step the ramp for the rest."""
        now = self.clock()
        with self._lock:
            late = [r for r, d in self._drives.items() if now - d.last > GAP]
            for r, d in self._drives.items():
                if r not in late and now - d.stepped >= SEND_EVERY:
                    d.step(now)
        for robot in late:
            self.release(robot, "watchdog")

    def start(self) -> None:
        self._running = True
        threading.Thread(target=self._watch, name="teleop-watchdog", daemon=True).start()

    def stop_all(self, reason: str) -> None:
        with self._lock:
            robots = list(self._drives)
        for robot in robots:
            self.release(robot, reason)

    def stop(self) -> None:
        self._running = False
        self.stop_all("shutdown")

    def _watch(self) -> None:
        while self._running:
            time.sleep(PERIOD)
            try:
                self.check()
            except Exception:  # the watchdog must outlive anything a sink does
                logger.exception("teleop watchdog")
