#!/usr/bin/env python3
"""시험용 가짜 nmcli. FAKE_NM 폴더의 world.json에 프로필과 연결 상태를 저장한다."""
import fcntl
import json
import os
import pathlib
import re
import sys
import time
import uuid

ROOT = pathlib.Path(os.environ["FAKE_NM"])
ARGS = [os.fsencode(a) for a in sys.argv[1:]]
TEXT = [a.decode("utf-8", "replace") for a in ARGS]


def fail(code, message):
    print("Error: " + message, file=sys.stderr)
    sys.exit(code)


class World:
    def __enter__(self):
        self.lock = open(ROOT / "lock", "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.data = json.loads((ROOT / "world.json").read_text())
        return self.data

    def __exit__(self, *exc):
        tmp = ROOT / "world.tmp"
        tmp.write_text(json.dumps(self.data))
        tmp.replace(ROOT / "world.json")
        self.lock.close()


def find(world, key, value):
    for p in world["profiles"]:
        if p["name" if key == "id" else "uuid"] == value:
            return p
    fail(10, f"unknown connection '{value}'.")


def pairs(items):
    out = dict(zip(items[::2], items[1::2]))
    if "802-11-wireless.ssid" in out:
        raw = ARGS[len(ARGS) - len(items) + items.index("802-11-wireless.ssid") + 1]
        out["802-11-wireless.ssid"] = raw.hex().upper()
    return out


def read_secret():
    if "passwd-file" not in TEXT:
        return ""
    line = open(TEXT[TEXT.index("passwd-file") + 1]).read().rstrip("\n")
    value = line.split(":", 1)[1].strip(" ")
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


with open(ROOT / "argv.log", "a") as f:
    f.write(json.dumps(TEXT, ensure_ascii=False) + "\n")

rest = list(TEXT)
fields = ""
while rest and rest[0].startswith("-"):
    opt = rest.pop(0)
    if opt in ("-w", "-e", "-g", "-f"):
        value = rest.pop(0)
        fields = value if opt in ("-g", "-f") else fields

if rest[:2] == ["general", "permissions"]:
    with World() as w:
        for name in ("network-control", "wifi.scan", "wifi.share.protected", "settings.modify.system"):
            print(f"org.freedesktop.NetworkManager.{name}:{w['permission']}")
elif rest[:2] == ["device", "show"]:
    with World() as w:
        on = w.get("active_ap", "") if rest[2:3] == ["ap0"] else w["active"]
        p = next((p for p in w["profiles"] if p["uuid"] == on), None)
        if fields.startswith("IP4"):
            print("192.168.7.23/24")
        elif fields == "GENERAL.REASON":
            print(w.get("reason") or "0 (No reason given)")
        elif w.get("stuck") and rest[2:3] != ["ap0"]:        # 접속이 끝나지 않고 어느 단계에 멈춘 상태
            print("\n".join([w["stuck"], p["name"] if p else "", p["uuid"] if p else ""]))
        else:
            print("\n".join(["100 (connected)", p["name"], p["uuid"]] if p else ["30 (disconnected)", "", ""]))
elif rest[:2] == ["device", "set"]:
    pass
elif rest[:3] == ["device", "wifi", "list"]:
    with World() as w:
        for n in w["networks"]:
            print(f"{n['hex']}:{n['signal']}:{n['security']}")
elif rest[:2] == ["connection", "show"]:
    with World() as w:
        if len(rest) == 2:
            for p in w["profiles"]:
                print(f"{p['uuid']}:{p['name']}")
        else:
            p = find(w, *rest[2:4])
            for f in fields.split(","):
                v = p["props"].get(f, "")
                print(bytes.fromhex(v).decode("utf-8", "replace") if f == "802-11-wireless.ssid" else v)
elif rest[:2] == ["connection", "add"]:
    props = pairs(rest[2:])
    with World() as w:
        w["profiles"].append({"uuid": str(uuid.uuid4()), "name": props["con-name"], "props": props,
                              "disk": props.get("save") != "no", "psk": ""})
elif rest[:2] == ["connection", "delete"]:
    with World() as w:
        p = find(w, *rest[2:4])
        w["profiles"].remove(p)
        w["stuck"] = ""
        if w["active"] == p["uuid"]:
            w["active"] = ""
        if w.get("active_ap") == p["uuid"]:
            w["active_ap"] = ""
elif rest[:2] == ["connection", "modify"]:
    with World() as w:
        p = find(w, *rest[2:4])
        p["props"].update(pairs(rest[4:]))
        p["name"], p["disk"] = p["props"].get("connection.id", p["name"]), True
elif rest[:2] == ["connection", "up"]:
    secret = read_secret()
    with World() as w:
        p = find(w, *rest[2:4])
        p["psk"] = secret or p["psk"]
        is_ap = p["props"].get("802-11-wireless.mode") == "ap"
        net = next((n for n in w["networks"] if n["hex"] == p["props"].get("802-11-wireless.ssid")), None)
        if is_ap and p["props"].get("ifname") == "ap0":
            w["active_ap"] = p["uuid"]
            sys.exit(0)
        if is_ap or (net and net.get("password", "") == p["psk"] and not net.get("mode")):
            w["active"] = p["uuid"]
            sys.exit(0)
        w["active"] = ""
        if not net:
            fail(4, "Connection activation failed: The Wi-Fi network could not be found")
        mode = net.get("mode")
        w["stuck"], w["reason"] = net.get("stuck", ""), net.get("reason", "")
    if mode == "hang":
        (ROOT / "hanging").touch()
        time.sleep(60)
    if mode == "timeout":
        fail(3, "Timeout expired (45 seconds)")
    fail(4, f"Connection activation failed: Secrets were required, but not provided. {secret}")
else:
    fail(2, "unexpected arguments")
