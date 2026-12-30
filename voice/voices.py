"""The voices it can speak with, by Kyutai. A voice is downloaded when it is first chosen. After that it works without the internet.

Each has a short recording in web/samples, so that you can hear it before you download it. Of Kyutai's English voices, two are left
out (cosette and jean), because their recordings are for non-commercial use only.
"""

import hashlib
from pathlib import Path
from typing import NamedTuple
from urllib.request import urlopen

USUAL = "alba"
FOLDER = Path(__file__).resolve().parent / "voices"
SOURCE = "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/a7056f505a4a8ca72d8b5fb1440071d6f1a35739/languages/english/embeddings/"


class Kind(NamedTuple):
    about: str  # only what is certain: listen to the sample for the rest
    gain: float  # some are recorded much quieter than others
    size: int
    sha256: str  # so that only exactly this file is ever used


VOICES = {
    "alba": Kind("Casual, mid-range voice", 1.0, 6244152, "5850f417028fb2bf6de31e5e395e56ee7a21ac0e52ef31aebd4a6a2847d72e9c"),
    "anna": Kind("Woman, English accent", 1.0, 7620408, "626a19a37e3cbf5cac1e6893748c3f0dd2081b26b1ce787ae0deb42cb1ddb7f6"),
    "vera": Kind("Woman, English accent", 1.1, 6686520, "fe136ebb9c88b65803e73ab8fc04fcc7faaa5aa790559bdab3d2382826eea44a"),
    "fantine": Kind("Woman", 1.2, 6440760, "2c3cde0d2324a9bf4d77dc28f9bfb9fe78e8e1f8c29a412f035fb4855b09fda3"),
    "eponine": Kind("Mid-range voice", 1.4, 6932280, "ea923ff050147966af1c7ebd0978fd16f099ead813dfcd1fd2f927d709307f50"),
    "azelma": Kind("Woman", 1.2, 7178040, "3073cbb90cd659fbfe15aa38449ddd4588c6d6c1a1de64fa36422bbb95f96b4e"),
    "mary": Kind("Woman", 1.2, 5949240, "fc75f7c7cefa8c0b1957ac564037dfaac053dd067ceeffff27982f87314b5a35"),
    "jane": Kind("Woman", 1.5, 7325496, "f802b7b0ce91578dc5448e1cdf4827695e64a34cc6b2f95989dc335082522887"),
    "eve": Kind("Woman", 1.4, 6145848, "4444e6c2671a068ce385bba95fa6dd079e6432e51979ad1bfccd48d618363412"),
    "caro_davy": Kind("Audiobook reader", 2.1, 5064504, "90309a130521328aa79f33b5ccc6008ba26163f621967455c0ed5c7b9e2854fd"),
    "charles": Kind("Man, deep voice", 1.5, 6195000, "007c66f069aa3a564139974e5d4e1e1902ae95d91e76963bee64f4309a75cf8f"),
    "paul": Kind("Man", 1.2, 6833976, "940ebd4c051aec0a9f7802f5ba36f3265be68029f5ae01c4b1322d50cfb4e03d"),
    "peter_yearsley": Kind("Audiobook reader", 4.0, 3639088, "f0eb3f23bb8e2ce5203a27ee4369ebeba07eda564cecebd84ccbdb4d9507cbca"),
    "stuart_bell": Kind("Audiobook reader", 4.0, 5064504, "5f1131db588c711127179a65f9eaaeb23b1ff0f5d460352e066c447858abdeb8"),
    "george": Kind("Man", 1.2, 5900088, "566330f66e20f95efd4fbea1e399e26dd84cf8e3ab1606e0114604e473dbc9fd"),
    "michael": Kind("Man", 1.2, 7128888, "9f6538650ed3b664ab847d05244f51f04db22ce7ea00e2b285f51d91d6308ce0"),
    "bill_boerst": Kind("Audiobook reader", 2.4, 6539064, "a4510681c5ca6ac978b9fee83fc8a0d6569f7627b380caab0c5d23c53e4c0607"),
    "marius": Kind("Donated voice", 1.6, 6244152, "05621a1fa88bfe110063dd6fd206d0262891e374a36a04edc309317e961f14c9"),
    "javert": Kind("Donated voice, deep", 2.6, 6145848, "2bfe465c053195e9650cbdee889de3c941971ced3f2c69f71ad3e91cde202948"),
}


def file_of(name: str) -> Path:
    return FOLDER / f"{name}.safetensors"


def here(name: str) -> bool:
    """Whether it can be used without a download. The usual one comes with the speech model."""
    try:
        return name == USUAL or file_of(name).stat().st_size == VOICES[name].size
    except OSError:
        return False


def title(name: str) -> str:
    return name.replace("_", " ").title()


def download(name: str) -> None:
    """Raises OSError if it can't be fetched, or isn't the file it should be."""
    kind, found = VOICES[name], b""
    with urlopen(SOURCE + name + ".safetensors", timeout=20) as answer:
        found = answer.read(kind.size + 1)
    if hashlib.sha256(found).hexdigest() != kind.sha256:
        raise OSError("the file that came back isn't the right one")
    FOLDER.mkdir(exist_ok=True)
    temporary = file_of(name).with_suffix(".part")
    temporary.write_bytes(found)
    temporary.replace(file_of(name))
