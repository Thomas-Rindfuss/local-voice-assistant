"""TP-Link Kasa dimmers and plugs, over the home network only."""

import json
import socket
import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import iot
import journal

FILE = Path(__file__).resolve().parent / "data" / "kasa.json"  # last known addresses
PORT = 9999
_lock = threading.Lock()


def _send(address: str, request: dict) -> dict:
    key, body = 171, bytearray()
    for byte in json.dumps(request).encode():
        key ^= byte
        body.append(key)

    def read(count):
        data = b""
        while len(data) < count:
            more = connection.recv(count - len(data))
            if not more:
                raise OSError("The device hung up")
            data += more
        return data

    with socket.create_connection((address, PORT), 3) as connection:
        connection.settimeout(3)
        connection.sendall(struct.pack(">I", len(body)) + body)
        reply = read(min(struct.unpack(">I", read(4))[0], 100_000))
    key, plain = 171, bytearray()
    for byte in reply:
        plain.append(key ^ byte)
        key = byte
    return json.loads(plain)


def read(address: str) -> dict | None:
    try:
        info = _send(address, {"system": {"get_sysinfo": {}}})["system"]["get_sysinfo"]
        return {"address": address, "name": info["alias"], "on": bool(info["relay_state"]),
                "brightness": info.get("brightness"), "id": info.get("deviceId", address)}
    except (OSError, ValueError, KeyError):
        return None


def devices(search: bool = False) -> list[dict]:
    """Every device with its state now. Looks for new ones when asked, or when none are known."""
    with _lock:
        try:
            known = json.loads(FILE.read_text())
        except (OSError, ValueError):
            known = []
        with ThreadPoolExecutor(16) as pool:
            found = [] if search else [d for d in pool.map(read, known) if d]
            if search or not known:
                found = [d for d in pool.map(read, iot.answering(PORT)) if d]
                if addresses := sorted({d["address"] for d in found} | set(known)):
                    FILE.parent.mkdir(exist_ok=True)
                    FILE.write_text(json.dumps(addresses))
    return list({d["id"]: d for d in found}.values())


class NotDimmable(Exception):
    pass


def is_plug(device: dict) -> bool:
    return device["brightness"] is None


def change(device: dict, on: bool | None, brightness: int | None, brightness_change: int | None) -> str:
    """Returns what happened, in words, or raises OSError, or NotDimmable for a plug: what is plugged in may be a heater."""
    if is_plug(device) and (brightness_change or brightness and on is None):
        raise NotDimmable(f"{device['name']} is a plug, so it can only be on or off")
    level = brightness
    if brightness_change and level is None and not is_plug(device):
        now = device["brightness"] if device["on"] else 0
        level = max(1, min(100, now + brightness_change))
        if brightness_change < 0 and not device["on"]:
            return f"{device['name']} is already off"
    turn_on = not (on is False or (level is not None and level <= 0))
    journal.was(device["id"], {"on": device["on"], "level": device["brightness"]})
    try:
        if turn_on and level is not None and not is_plug(device):
            level = min(level, 100)
            answer = _send(device["address"], {"smartlife.iot.dimmer": {"set_brightness": {"brightness": level}}})
            if answer["smartlife.iot.dimmer"]["set_brightness"]["err_code"]:
                raise OSError("The dimmer refused")
        answer = _send(device["address"], {"system": {"set_relay_state": {"state": int(turn_on)}}})
        if answer["system"]["set_relay_state"]["err_code"]:
            raise OSError("The switch refused")
    except (KeyError, ValueError) as e:
        raise OSError("Unexpected answer") from e
    if not turn_on:
        return f"{device['name']} set to off"
    return f"{device['name']} set to " + (f"{level} percent" if level is not None and not is_plug(device) else "on")
