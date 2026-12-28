"""Gets the keys of the ceiling fans in your Smart Life account, once. Run it with "Connect Fans.cmd".

It signs in with a QR code, saves only the fans' keys (encrypted), and signs out.
"""

import json
import logging
import re
import sys
import time

import fans
import home_settings
import qr

CLIENT, SCHEMA = home_settings.TUYA_CLIENT_ID, home_settings.TUYA_SCHEMA  # your own, from Tuya
FAN_KINDS = {"fs", "fsd", "fskg"}  # fan, fan with light, fan switch


def values(text) -> dict:
    try:
        return json.loads(text) if isinstance(text, str) else dict(text or {})
    except ValueError:
        return {}


def controls(device) -> dict:
    """What each of the fan's numbered values means."""
    listed = {**getattr(device, "status_range", {}), **getattr(device, "function", {})}
    result = {}
    for number, item in (getattr(device, "local_strategy", None) or {}).items():
        code, config = item["status_code"], item["config_item"]
        same = listed.get(code)
        result[str(number)] = {"code": code, "type": getattr(same, "type", None) or config["valueType"],
                               "values": values(getattr(same, "values", None)) or values(config["valueDesc"])}
    return result


def sign_in():
    from tuya_sharing import LoginControl, Manager

    print("In the Smart Life app: Me > the gear > Account and Security > User Code.\n")
    code = input("Type your User Code here (capitals matter): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", code):
        sys.exit("That doesn't look like a User Code. Close this window and try again.")
    control = LoginControl()
    answer = control.qr_code(CLIENT, SCHEMA, code)
    token = (answer.get("result") or {}).get("qrcode") if answer.get("success") else ""
    if not token:
        sys.exit(f"Tuya didn't accept that code: {answer.get('msg', 'no reason given')}")
    print("\n" + qr.draw(f"tuyaSmart--qrLogin?token={token}"))
    print("\nIn Smart Life, tap + (top right) > Scan, scan this, then approve.\nIf it's cut off, make this window bigger. Waiting...")
    end = time.monotonic() + 180
    while time.monotonic() < end:
        time.sleep(2)
        done, info = control.login_result(token, CLIENT, code)
        if done:
            session = {k: info[k] for k in ("t", "uid", "expire_time", "access_token", "refresh_token")}
            return Manager(CLIENT, code, info["terminal_id"], info["endpoint"], session)
    sys.exit("It wasn't approved in time, so nothing was saved. Close this window and try again.")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not CLIENT or not SCHEMA:
        sys.exit("This needs your own Tuya client ID and schema in settings.json. See the README.")
    logging.disable(logging.CRITICAL)  # its log lines can hold keys
    manager = sign_in()
    try:
        print("\nSigned in. Reading your devices...")
        manager.update_device_cache()
        devices = list(manager.device_map.values())
    finally:
        try:
            manager.user_repository.unload(manager.terminal_id)
            print("Signed out of Smart Life again.")
        except Exception:
            print("Couldn't sign out by itself. The sign-in wasn't saved, and it runs out on its own.")
    if not devices:
        sys.exit("There are no devices in that Smart Life account. Add the fan in Smart Life first.")
    chosen = [d for d in devices if d.category in FAN_KINDS]
    if chosen:
        print("Fans found: " + ", ".join(d.name for d in chosen))
    if others := [d for d in devices if d not in chosen]:
        print("\nAlso in your account, but not listed as fans:")
        for i, d in enumerate(others, 1):
            print(f"  {i}. {d.name} ({getattr(d, 'product_name', '')}, type {d.category})")
        picked = input("If any of these is a ceiling fan, type its number (such as 1 or 1 3). Otherwise press Enter: ")
        chosen += [others[int(n) - 1] for n in re.findall(r"\d+", picked) if 0 < int(n) <= len(others)]
    if not chosen:
        sys.exit("Nothing was saved.")
    new = {d.id: {"id": d.id, "name": d.name, "key": d.local_key, "controls": controls(d)} for d in chosen}
    fans.save([f for f in fans.load() if f["id"] not in new] + list(new.values()))
    print(f"Saved: {', '.join(f['name'] for f in new.values())}.\nChecking that this PC can reach them...")
    for fan in new.values():
        if not fan["controls"]:
            print(f"  {fan['name']}: Tuya didn't say how to control this one locally.")
            continue
        try:
            device, now = fans.connect(fan)
            device.close()
            print("  " + fans.describe(fan, now))
        except fans.FanError as e:
            print(f"  {e}")
    print("\nDone. Don't pair these fans again in the app, because that changes their keys.")


if __name__ == "__main__":
    main()
