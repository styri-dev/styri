from styri_bridge.mapping import from_env
from styri_bridge.monitor import NO_ROBOT_GRACE, Monitor


class Log:
    def __init__(self):
        self.events = []
        self.levels = {}  # msg -> level ("fault", "warn" or None)

    def add(self, kind, msg, source, level=None):
        self.events.append((kind, msg, source))
        self.levels[msg] = level

    def msgs(self):
        return [m for _, m, _ in self.events]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def battery_msg(pct, volts=24.5):
    return {"percentage": pct / 100, "voltage": volts}


def diag(*entries):
    """(name, level, message, {key: value}) per DiagnosticStatus."""
    return {"status": [{"name": n, "level": lvl, "message": msg, "values": [{"key": k, "value": v}
                                                                            for k, v in vals.items()]}
                       for n, lvl, msg, vals in entries]}


def make(env=None):
    log, clock = Log(), Clock()
    m = Monitor(log, from_env(env or {}), clock=clock)
    m.discovered([("/battery_state", "sensor_msgs/msg/BatteryState"),
                  ("/diagnostics", "diagnostic_msgs/msg/DiagnosticArray"),
                  ("/odom", "nav_msgs/msg/Odometry"), ("/rosout", "rcl_interfaces/msg/Log")], lambda t: True)
    return m, log, clock


def feed(m, clock, battery=76.0, cpu=58.0, seconds=1, hz=10):
    for _ in range(int(seconds * hz)):
        clock.t += 1 / hz
        m.message("/odom", b"x")
        m.message("/battery_state", b"x")
        m.mapped("/battery_state", battery_msg(battery))
        m.mapped("/diagnostics", diag(("cpu_monitor", 0, "OK", {"temperature": str(cpu)})))


def test_ok_snapshot_and_rates():
    m, log, clock = make()
    feed(m, clock, seconds=3)
    snap = m.evaluate()
    assert snap["health"] == {"level": "ok", "line": "All systems normal."}
    assert snap["battery"]["value"] == 76.0 and snap["cpu_temp"]["source"] == "/diagnostics"
    odom = next(t for t in snap["topics"] if t["name"] == "/odom")
    assert 9.0 <= odom["hz"] <= 11.0
    assert snap["last_message"]["topic"] in ("/odom", "/battery_state")
    assert snap["robot_found"]
    assert "Bridge sees the robot · 4 topics" in log.msgs()


def test_battery_warn_fault_and_hysteresis():
    m, log, clock = make()
    feed(m, clock, battery=30)
    m.evaluate()
    feed(m, clock, battery=20)
    snap = m.evaluate()
    assert snap["health"]["level"] == "warn"
    assert snap["health"]["line"] == "Battery low — 20 %. Send to dock soon."
    assert ("warning", "Battery below 25 %", "/battery_state") in log.events
    assert "Robot status changed OK → WARNING" in log.msgs()
    # 26 % is inside the hysteresis band: still a warning, no flapping.
    feed(m, clock, battery=26)
    assert m.evaluate()["health"]["level"] == "warn"
    feed(m, clock, battery=8)
    snap = m.evaluate()
    assert snap["health"]["level"] == "fault" and "Battery below 10 %" in log.msgs()
    feed(m, clock, battery=60)
    assert m.evaluate()["health"]["level"] == "ok"
    assert log.msgs().count("Battery below 25 %") == 1


def test_cpu_temperature_and_no_silent_host_fallback():
    m, log, clock = make()
    feed(m, clock, cpu=78)
    snap = m.evaluate()
    assert snap["health"]["line"] == "CPU temperature high — 78.0 °C."
    assert ("warning", "CPU temperature above 75 °C", "/diagnostics") in log.events
    assert snap["cpu_temp"]["label"] == "CPU temp"
    # Without /diagnostics updates the tile goes stale; the host's sensor is not swapped in.
    m.host_vitals(50.0)
    clock.t += 10
    snap = m.evaluate()
    assert snap["cpu_temp"]["source"] == "/diagnostics" and snap["cpu_temp"]["stale"]


def test_host_fallback_is_opt_in_and_labelled():
    m, log, clock = make({"STYRI_CPU_HOST_FALLBACK": "true"})
    feed(m, clock)
    m.host_vitals(50.0)
    clock.t += 10
    m.host_vitals(50.0)
    snap = m.evaluate()
    assert snap["cpu_temp"]["source"] == "host" and snap["cpu_temp"]["value"] == 50.0
    assert snap["cpu_temp"]["label"] == "Styri host CPU" and not snap["cpu_temp"]["stale"]


def test_diagnostics_error_is_a_fault():
    m, log, clock = make()
    feed(m, clock)
    m.mapped("/diagnostics", diag(("motor_right", 2, "Overcurrent", {})))
    snap = m.evaluate()
    assert snap["health"] == {"level": "fault", "line": "motor_right reports Overcurrent."}
    assert ("warning", "motor_right: Overcurrent", "/diagnostics") in log.events
    assert log.levels["motor_right: Overcurrent"] == "fault"  # Activity shows it red ◆ Fault
    m.mapped("/diagnostics", diag(("motor_right", 0, "OK", {})))
    assert m.evaluate()["health"]["level"] == "ok"
    assert "motor_right back to OK" in log.msgs()


def test_stale_topic_and_no_data():
    m, log, clock = make()
    feed(m, clock, seconds=2)
    m.evaluate()
    clock.t += 6  # robot goes quiet
    snap = m.evaluate()
    assert snap["battery"]["stale"] and snap["health"]["level"] == "unknown"
    assert snap["health"]["line"].startswith("No data from the robot for ")
    assert "/battery_state stopped publishing" in log.msgs()
    assert "/odom stopped publishing" not in log.msgs()  # not mapped: its quiet may be normal
    feed(m, clock, seconds=1)
    snap = m.evaluate()
    assert snap["health"]["level"] == "ok"
    assert any(msg.startswith("/battery_state recovered after ") for msg in log.msgs())


def test_no_robot_topics():
    log, clock = Log(), Clock()
    m = Monitor(log, from_env({}), clock=clock)
    m.discovered([("/rosout", "rcl_interfaces/msg/Log")], lambda t: True)
    snap = m.evaluate()
    assert not snap["robot_found"] and snap["seen"] == ["/rosout"]
    clock.t += NO_ROBOT_GRACE + 1
    m.evaluate()
    m.evaluate()
    assert log.msgs().count("No expected robot topics after 30 s") == 1


def test_hot_cpu_is_reported_once():
    m, log, clock = make()
    feed(m, clock, cpu=78)
    m.mapped("/diagnostics", diag(("cpu_monitor", 1, "High temperature", {"temperature": "78"})))
    snap = m.evaluate()
    assert snap["health"]["line"] == "CPU temperature high — 78.0 °C."
    assert not any("cpu_monitor" in msg for msg in log.msgs())


def make_with_min_voltage(min_voltage):
    log, clock = Log(), Clock()
    env = {} if min_voltage is None else {"STYRI_MIN_VOLTAGE": str(min_voltage)}
    m = Monitor(log, from_env(env), clock=clock)
    m.discovered([("/battery_state", "sensor_msgs/msg/BatteryState")], lambda t: True)
    return m, log, clock


def feed_voltage(m, clock, volts, battery=90.0, seconds=1):
    for _ in range(seconds * 10):
        clock.t += 0.1
        m.message("/battery_state", b"x")
        m.mapped("/battery_state", {"percentage": battery / 100, "voltage": volts})
        m.host_vitals(50.0)


def test_voltage_drop_is_shown_but_not_judged_without_a_threshold():
    m, log, clock = make_with_min_voltage(None)
    feed_voltage(m, clock, 24.9)
    m.evaluate()
    feed_voltage(m, clock, 22.4)  # battery_sag: voltage falls, charge doesn't
    snap = m.evaluate()
    assert snap["voltage"]["value"] == 22.4
    assert snap["voltage"]["level"] == "ok" and snap["battery"]["level"] == "ok"
    assert snap["health"] == {"level": "ok", "line": "All systems normal."}
    assert not any("Voltage" in msg for msg in log.msgs())


def test_below_min_voltage_warns_until_clearly_recovered():
    m, log, clock = make_with_min_voltage(23.0)
    feed_voltage(m, clock, 24.9)
    assert m.evaluate()["health"]["level"] == "ok"
    feed_voltage(m, clock, 22.4)
    snap = m.evaluate()
    assert snap["voltage"]["level"] == "warn" and snap["battery"]["level"] == "ok"
    assert snap["health"] == {"level": "warn", "line": "Battery voltage low — 22.40 V, below 23.0 V."}
    assert ("warning", "Voltage below 23.0 V", "/battery_state") in log.events
    # 23.1 V is inside the 0.2 V hysteresis band: still a warning, no flapping.
    feed_voltage(m, clock, 23.1)
    assert m.evaluate()["voltage"]["level"] == "warn"
    feed_voltage(m, clock, 24.9)
    assert m.evaluate()["health"]["level"] == "ok"
    assert log.msgs().count("Voltage below 23.0 V") == 1


def test_min_voltage_from_env(monkeypatch):
    from styri_bridge.config import Config
    monkeypatch.delenv("STYRI_CONFIG", raising=False)
    monkeypatch.delenv("STYRI_MIN_VOLTAGE", raising=False)
    assert Config.from_env().min_voltage is None
    monkeypatch.setenv("STYRI_MIN_VOLTAGE", "")
    assert Config.from_env().min_voltage is None
    monkeypatch.setenv("STYRI_MIN_VOLTAGE", "23.5")
    assert Config.from_env().min_voltage == 23.5


def test_a_topic_mapped_as_never_stale_stays_out_of_the_log():
    from styri_bridge.mapping import RobotMap, Value
    log = Log()
    robot = RobotMap("r", values=(Value("status", "Status", "/goal", "data", kind="text", stale_after=None),),
                     diagnostics_topic=None)
    clock = Clock()
    m = Monitor(log, robot, clock=clock)
    m.discovered([("/goal", "std_msgs/msg/String")], lambda _t: True)
    for _ in range(5):
        m.message("/goal", b"x")
        m.mapped("/goal", {"data": "ok"})
        clock.t += 0.1
    m.evaluate()
    clock.t += 60
    m.evaluate()
    assert not any("stopped publishing" in msg for msg in log.msgs())


def test_until_the_first_reading_it_says_waiting_not_ok():
    """After Styri starts, a robot it hasn't heard from yet isn't OK: nothing is known."""
    m, log, clock = make()
    assert m.evaluate()["health"] == {"level": "waiting", "line": "Waiting for first message."}
    m.message("/odom", b"x")  # other topics don't say how it is
    assert m.evaluate()["health"]["level"] == "waiting"
    feed(m, clock, seconds=1)
    assert m.evaluate()["health"] == {"level": "ok", "line": "All systems normal."}
    assert not any("WAITING" in msg for msg in log.msgs())  # its first message isn't a status change worth logging
