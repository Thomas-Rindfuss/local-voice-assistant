"""A made-up Hue bridge, Kasa switches and a ceiling fan, so tests never touch the real ones."""

import copy

import fans
import hue
import kasa

LIGHTS = {
    "1": {"name": "Ceiling 1", "type": "Extended color light", "state": {"on": False, "bri": 100, "reachable": True}},
    "2": {"name": "Ceiling 2", "type": "Extended color light", "state": {"on": False, "bri": 100, "reachable": True}},
    "3": {"name": "Desk Lamp", "type": "Color temperature light", "state": {"on": True, "bri": 254, "reachable": True}},
    "4": {"name": "Fish tank", "type": "On/Off plug-in unit", "state": {"on": True, "reachable": True}},
    "5": {"name": "Porch", "type": "Dimmable light", "state": {"on": False, "bri": 1, "reachable": False}},
}
GROUPS = {
    "1": {"name": "Kitchen", "type": "Room", "lights": ["1", "2"]},
    "2": {"name": "Office", "type": "Room", "lights": ["3", "4"]},
    "3": {"name": "TV area", "type": "Entertainment", "lights": ["1"]},
}
SCENES = {"a": {"name": "Relax", "group": "1"}, "b": {"name": "Relax", "group": "2"}, "c": {"name": "Bright", "group": "1"}}


class FakeHue:
    def __init__(self):
        self.lights, self.sent = copy.deepcopy(LIGHTS), []

    def __call__(self, method, path, body=None):
        if method == "GET":
            return {"lights": self.lights, "groups": GROUPS, "scenes": SCENES}[path]
        self.sent.append((path, body))
        kind, which, _ = path.split("/")
        ids = [which] if kind == "lights" else list(self.lights) if which == "0" else GROUPS[which]["lights"]
        for i in ids:
            self.lights[i]["state"].update({k: v for k, v in body.items() if k in ("on", "bri")})
        return [{"success": {}}]


class FakeKasa:
    def __init__(self):
        self.sent = []
        self.found = {"k1": {"address": "k1", "id": "k1", "name": "Patio lights", "on": False, "brightness": 30},
                      "k2": {"address": "k2", "id": "k2", "name": "Fountain pump", "on": True, "brightness": None}}

    def devices(self, search=False):
        return copy.deepcopy(list(self.found.values()))

    def send(self, address, request):
        self.sent.append((address, request))
        (service, work), = request.items()
        (command, given), = work.items()
        if command == "get_sysinfo":
            d = self.found[address]
            return {service: {command: {"alias": d["name"], "relay_state": int(d["on"]), "deviceId": d["id"],
                                        **({} if d["brightness"] is None else {"brightness": d["brightness"]})}}}
        self.found[address].update({"on": bool(given["state"])} if "state" in given else given)
        return {service: {command: {"err_code": 0}}}


FAN = {"id": "f1", "name": "Bedroom Fan", "key": "made-up", "controls": {
    "1": {"code": "switch", "type": "Boolean", "values": {}},
    "3": {"code": "fan_speed", "type": "Integer", "values": {"min": 1, "max": 10}},
    "4": {"code": "fan_direction", "type": "Enum", "values": {"range": ["forward", "reverse"]}},
    "9": {"code": "light", "type": "Boolean", "values": {}}}}


class FakeFan:
    def __init__(self):
        self.now, self.sent, self.listens = {"1": False, "3": 2, "4": "forward", "9": False}, [], True

    def status(self):
        return {"dps": dict(self.now)}

    def set_multiple_values(self, wanted):
        self.sent.append(wanted)
        if self.listens:
            self.now.update(wanted)

    def close(self):
        pass


def install():
    fake = hue._call = FakeHue()
    hue.paired = lambda: True
    hue.ONE_ROOM = ""  # most tests use several made-up rooms
    fake.kasa, fake.fan = FakeKasa(), FakeFan()
    kasa.devices, kasa._send = fake.kasa.devices, fake.kasa.send
    fans.load = lambda: [FAN]
    fans.connect = lambda fan: (fake.fan, dict(fake.fan.now))
    return fake
