"""How each device was just before the current request changed it, so that the change can be undone.

The light and fan code writes here before it changes anything. quick.py empties it when a request begins, and keeps a copy
when the request is done. Requests are handled one at a time.
"""

import threading

_lock = threading.Lock()
_before = {}


def begin() -> None:
    with _lock:
        _before.clear()


def was(device: str, state: dict) -> None:
    """Only the first state in a request counts."""
    with _lock:
        _before.setdefault(device, state)


def saved() -> dict:
    with _lock:
        return dict(_before)
