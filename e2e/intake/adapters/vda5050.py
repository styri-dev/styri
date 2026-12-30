"""VDA 5050 over MQTT, on whichever make of broker the run is for."""

import rig

from . import Adapter, Robot


class VdaRobot(Robot):
    def __init__(self, adapter, name):
        super().__init__(adapter, name)
        self.vehicle = adapter.make(rig.Vehicle(adapter.broker.port, name.upper(), listen=True))
        self.now: dict = {}
        self.quiet = False

    def _say(self, **state) -> None:
        self.now, self.quiet = state, False
        self.vehicle.every(0.5, lambda _n: self.quiet or self.vehicle.say(**self.now))

    def fine(self, battery=77.0):
        self._say(batteryState={"batteryCharge": battery, "charging": False})

    def work(self):
        self._say(orderId="o-1", driving=True, nodeStates=[{"nodeId": "n9", "sequenceId": 2, "released": True}])

    def fault(self, text):
        self._say(orderId="o-1", driving=False, nodeStates=[{"nodeId": "n9", "sequenceId": 2, "released": True}],
                  errors=[{"errorType": "fault", "errorLevel": "FATAL", "errorDescription": text}])

    def silent(self):
        self.vehicle.vanish()  # its socket closes, and the broker sends its last will

    def back(self):
        self.vehicle.mqtt.reconnect()
        self.vehicle.mqtt.loop_start()
        self._say(**self.now)

    def nonsense(self):
        self.vehicle.raw("state", b'{"driving": "perhaps", "errors": 7')

    def received(self):
        return [topic for topic, _ in self.vehicle.got]


class Vda5050(Adapter):
    name = "vda5050"
    quiet_after = 10.0  # the last will arrives at once, and Styri waits a moment for the robot to come straight back

    def start(self):
        self.broker = self.make(rig.Broker())
        self.tap = self.make(rig.Tap(self.broker.port))

    def robot(self, name):
        return VdaRobot(self, name)

    def config(self, *names, control=False):
        return rig.site(self.tap.port, *(rig.robot(n, n.upper()) for n in names), control=control)

    def sent_by_styri(self):
        assert self.tap.types()["SUBSCRIBE"], "the tap saw nothing: this proves nothing"
        return self.tap.published() + (["last will"] if self.tap.has_will() else [])
