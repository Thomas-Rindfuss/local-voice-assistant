"""Finds devices on the network named by "device_network" in settings.json, such as "192.168.1."."""

import os
import socket
from concurrent.futures import ThreadPoolExecutor

import home_settings

NETWORK = os.environ.get("MUSE_IOT_NETWORK", home_settings.DEVICE_NETWORK).rstrip(".")


def answering(port: int) -> list[str]:
    """Addresses on that network that accept connections on a port. Takes about three seconds."""
    if NETWORK.count(".") != 2:  # not filled in, so nothing is scanned
        if NETWORK:
            print(f"device_network should look like 192.168.1. and not {NETWORK}, so no devices are looked for.", flush=True)
        return []

    def tries(address):
        try:
            socket.create_connection((address, port), 0.8).close()
            return address
        except OSError:
            return ""

    with ThreadPoolExecutor(64) as pool:
        return [a for a in pool.map(tries, [f"{NETWORK}.{i}" for i in range(2, 255)]) if a]
