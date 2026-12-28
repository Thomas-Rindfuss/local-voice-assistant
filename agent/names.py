"""Finds which room, light or fan was meant by a spoken name."""

import difflib
import re

ALL = ("all", "everything", "every", "whole house", "house", "home", "everywhere")


def plain(name: str) -> str:
    words = re.sub(r"[^\w\s]", " ", name.lower().replace("'s", "s")).split()
    return " ".join(w for w in words if w not in ("the", "my", "light", "lights", "in", "room's")) or " ".join(words)


def same(wanted: str, names: dict[str, str]) -> list[str]:
    """Ids with exactly this name, however it is spaced."""
    want = plain(wanted).replace(" ", "")
    return [i for i, n in names.items() if plain(n).replace(" ", "") == want]


def match(wanted: str, names: dict[str, str]) -> list[str]:
    """Ids whose name is the same, or else contains all the words. Never one that only sounds alike: see close()."""
    words = set(plain(wanted).split())
    return same(wanted, names) or [i for i, n in names.items() if words and words <= set(plain(n).split())]


def close(wanted: str, names) -> str:
    """A question to add when nothing matched but a name is nearly the same, as "dining room" is to "living room"."""
    known = {plain(n): n for n in names}
    found = difflib.get_close_matches(plain(wanted), known, 1, 0.75)
    return f" Did you mean {known[found[0]]}? Ask before changing it." if found else ""
