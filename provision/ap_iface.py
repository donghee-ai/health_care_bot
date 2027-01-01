#!/usr/bin/env python3
"""로봇 AP 전용 무선 인터페이스(ap0)를 만든다. root로 한 번 실행한다. 이미 있으면 그대로 둔다.

wlan0은 다른 와이파이에 붙고 ap0은 AP를 계속 띄운다. iw를 설치하지 않으려고 nl80211을 직접 부른다.
"""
import pathlib
import socket
import struct
import sys
import time

PARENT, NAME = "wlan0", "ap0"
GET_FAMILY, NEW_INTERFACE = 3, 7
A_WIPHY, A_IFNAME, A_IFTYPE, A_MAC, IFTYPE_AP = 1, 4, 5, 6, 3


def attr(kind: int, data: bytes) -> bytes:
    size = 4 + len(data)
    return struct.pack("HH", size, kind) + data + b"\0" * (-size % 4)


def attrs(buf: bytes) -> dict:
    out, i = {}, 0
    while i + 4 <= len(buf):
        size, kind = struct.unpack_from("HH", buf, i)
        if size < 4:
            break
        out[kind & 0x3FFF] = buf[i + 4:i + size]
        i += (size + 3) & ~3
    return out


def call(sock, family: int, cmd: int, data: bytes, version: int = 0) -> dict:
    body = struct.pack("BBH", cmd, version, 0) + data
    sock.send(struct.pack("IHHII", 16 + len(body), family, 1 | 4, 1, 0) + body)
    got = {}
    while True:
        buf, i = sock.recv(65536), 0
        while i < len(buf):
            size, kind = struct.unpack_from("IH", buf, i)
            if kind == 2:                       # 오류 또는 완료 응답
                err = struct.unpack_from("i", buf, i + 16)[0]
                if err:
                    raise OSError(-err, "nl80211")
                return got
            got.update(attrs(buf[i + 20:i + size]))
            i += (size + 3) & ~3


def main() -> int:
    net = pathlib.Path("/sys/class/net")
    if (net / NAME).exists():
        return 0
    for _ in range(40):                         # 부팅 직후에는 무선 드라이버가 늦게 뜬다
        if (net / PARENT / "phy80211/index").exists():
            break
        time.sleep(0.5)
    wiphy = int((net / PARENT / "phy80211/index").read_text())
    mac = bytearray(bytes.fromhex((net / PARENT / "address").read_text().strip().replace(":", "")))
    mac[0] |= 2                                 # wlan0과 겹치지 않는 로컬 관리 주소. 부팅마다 같다
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 16) as sock:
        sock.bind((0, 0))
        sock.settimeout(5)
        family = struct.unpack("H", call(sock, 16, GET_FAMILY, attr(2, b"nl80211\0"), 1)[1])[0]
        call(sock, family, NEW_INTERFACE, attr(A_WIPHY, struct.pack("I", wiphy)) +
             attr(A_IFNAME, NAME.encode() + b"\0") + attr(A_IFTYPE, struct.pack("I", IFTYPE_AP)) +
             attr(A_MAC, bytes(mac)))
    print(f"{NAME}을 만들었습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
