"""Face ID or a fingerprint on the phone, as a signature over one exact thing (a passkey, WebAuthn level 2).

The assistant never has the secret key. It is on the phone, which may share it with the same person's other devices (iCloud, Google). The signature is over the fingerprint of what was on the screen
and a number that is used once. So it is good for that text only, and only once.
"""

import base64
import hashlib
import json
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key

GOOD_FOR_S = 300
PRESENT, CHECKED = 1, 4  # somebody was there, and it was them (Face ID, a fingerprint or the phone's code)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Refused(Exception):
    """Why it doesn't count, in plain words."""


def challenge(thing: dict, once: str) -> bytes:
    """What the phone signs."""
    return hashlib.sha256(json.dumps([once, thing], sort_keys=True, ensure_ascii=False).encode()).digest()


def _said(given: dict, kind: str, asked: bytes, origin: str) -> bytes:
    content = raw(given["client"])
    client = json.loads(content)
    if client.get("type") != kind or client.get("origin") != origin or client.get("crossOrigin"):
        raise Refused("It came from another page.")
    if not secrets.compare_digest(str(client.get("challenge", "")).rstrip("="), b64(asked)):
        raise Refused("The approval is for something else.")
    return content


def new_phone(given: dict, asked: bytes, origin: str) -> dict:
    """A phone's public key, to check its signatures with."""
    try:
        _said(given, "webauthn.create", asked, origin)
        key = load_der_public_key(raw(given["key"]))
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1) or not 1 <= len(raw(given["id"])) <= 1023:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Refused("That isn't a passkey.") from None
    return {"id": given["id"], "key": given["key"]}


def check(given: dict, phone: dict, asked: bytes, origin: str) -> None:
    """Returns if this phone's owner approved exactly this. Raises Refused if not."""
    try:
        client, about, signature = _said(given, "webauthn.get", asked, origin), raw(given["about"]), raw(given["signature"])
        if given["id"] != phone["id"]:
            raise Refused("It is from another phone.")
        if len(about) < 37 or about[:32] != hashlib.sha256(origin.removeprefix("https://").encode()).digest():
            raise Refused("It is for another address.")
        if about[32] & (PRESENT | CHECKED) != PRESENT | CHECKED:
            raise Refused("The phone didn't check who it was.")
        load_der_public_key(raw(phone["key"])).verify(signature, about + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise Refused("The signature is wrong.") from None
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Refused("That isn't an approval.") from None
