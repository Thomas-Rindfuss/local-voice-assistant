"""Sends an alert to a phone's own push service (Web Push: RFC 8030, 8291 and 8292).

The text is encrypted here for that one phone. The push service passes it on and can't read it.
"""

import base64
import os
import time
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

CURVE = ec.SECP256R1()
ROOM = 3900  # a push service needs to take no more than 4096 bytes, and encrypting adds 103
CONTACT = "mailto:admin@example.com"  # the standard asks for a contact; nobody's real address is given


SERVICES = (".push.apple.com", "fcm.googleapis.com", ".push.services.mozilla.com")  # iPhones and Safari, Chrome and Android, Firefox


class Refused(Exception):
    pass


class Trouble(Exception):
    """It wasn't sent. gone: that phone doesn't take alerts any more. maybe: it may have been sent all the same. again: worth another try later."""

    def __init__(self, why="no connection", gone=False, maybe=False, again=True):
        super().__init__(why)
        self.gone, self.maybe, self.again = gone, maybe, again


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def point(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def new_key() -> str:
    return b64(ec.generate_private_key(CURVE).private_numbers().private_value.to_bytes(32, "big"))


def load_key(text: str):
    return ec.derive_private_key(int.from_bytes(raw(text), "big"), CURVE)


def checked(sub) -> dict:
    """A phone's push address, if it is a real one. Only the known services are allowed, so nobody can make this PC call another address."""
    try:
        address, keys = sub["endpoint"], sub["keys"]
        parts = urlsplit(address)
        host = parts.hostname or ""
        ok = (parts.scheme == "https" and parts.port in (None, 443) and not parts.username
              and any(host == name or name[0] == "." and host.endswith(name) for name in SERVICES) and len(address) < 1000)
        ec.EllipticCurvePublicKey.from_encoded_point(CURVE, raw(keys["p256dh"]))
        ok = ok and len(raw(keys["auth"])) == 16
    except (KeyError, TypeError, ValueError, AttributeError):
        ok = False
    if not ok:
        raise Refused("That isn't a phone's push address.")
    return {"endpoint": address, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}}


def encrypt(text: bytes, p256dh: str, auth: str, key=None, salt: bytes = b"") -> bytes:
    """key and salt are new for each message; only a test gives them."""
    if len(text) > ROOM:
        raise Refused("That alert is too long.")
    key, salt = key or ec.generate_private_key(CURVE), salt or os.urandom(16)
    theirs, ours = raw(p256dh), point(key)
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(CURVE, theirs))
    start = HKDF(hashes.SHA256(), 32, raw(auth), b"WebPush: info\0" + theirs + ours).derive(shared)
    code = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(start)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(start)
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours)]) + ours + AESGCM(code).encrypt(nonce, text + b"\2", None)


def headers(address: str, key, keep_s: int) -> dict:
    parts = urlsplit(address)
    token = jwt.encode({"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT},
                       key, algorithm="ES256")
    return {"Authorization": f"vapid t={token}, k={b64(point(key))}", "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream", "TTL": str(keep_s), "Urgency": "high"}


async def send(sub: dict, text: bytes, key, keep_s: int = 3600) -> None:
    """Returns once the push service took it. keep_s: how long the service keeps it for a phone that is off."""
    try:
        sub = checked(sub)
        body = encrypt(text, sub["keys"]["p256dh"], sub["keys"]["auth"])
    except Refused as e:
        raise Trouble(str(e), again=False) from None
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as web:
            got = await web.post(sub["endpoint"], content=body, headers=headers(sub["endpoint"], key, keep_s))
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        raise Trouble from None
    except httpx.HTTPError as e:
        raise Trouble(type(e).__name__, maybe=True) from None
    if got.status_code in (200, 201, 202):
        return
    raise Trouble(f"refused with {got.status_code}", gone=got.status_code in (404, 410), maybe=got.status_code >= 500, again=got.status_code == 429 or got.status_code >= 500)
