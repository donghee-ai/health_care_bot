"""QR 코드 생성기(표준 라이브러리만). web/app/index.html의 qrSvg()를 파이썬으로 옮긴 것.

보드에는 node도 qrcode 모듈도 없어 JS 함수를 그대로 부를 수 없다. 범위는 원본과 같다:
버전 1~4, ECC M, 마스크 0. 원본과 다른 점 세 가지:
- 버전 4는 규격대로 데이터를 두 블록으로 나눈다(원본은 한 블록이라 43바이트부터 안 읽힌다).
- 두 번째 포맷 정보의 비트 순서를 바로잡았다(원본은 거꾸로라 일부 해독기가 못 읽는다).
- 62바이트를 넘으면 잘라내지 않고 오류를 낸다.
"""
from __future__ import annotations

# (전체 코드워드, 데이터 코드워드, 한 변, 정렬 패턴 중심)
VERSIONS = [(26, 16, 21, None), (44, 28, 25, 18), (70, 44, 29, 22), (100, 64, 33, 26)]
MAX_BYTES = 62

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i], _LOG[_x] = _x, _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def _ecc(data: list, count: int) -> list:
    gen = [1]
    for i in range(count):
        nxt = [0] * (len(gen) + 1)
        for a, g in enumerate(gen):
            nxt[a] ^= g
            nxt[a + 1] ^= _mul(g, _EXP[i])
        gen = nxt
    buf = data + [0] * count
    for i in range(len(data)):
        coef = buf[i]
        if coef:
            for j, g in enumerate(gen):
                buf[i + j] ^= _mul(g, coef)
    return buf[len(data):]


def matrix(text: str) -> list:
    raw = text.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError(f"QR 내용이 {len(raw)}바이트입니다. {MAX_BYTES}바이트까지 만들 수 있습니다.")
    idx = next(i for i, v in enumerate(VERSIONS) if len(raw) * 8 <= v[1] * 8 - 12)
    total, ndata, n, align = VERSIONS[idx]

    bits = []

    def push(val, length):
        bits.extend((val >> i) & 1 for i in range(length - 1, -1, -1))

    push(0b0100, 4)
    push(len(raw), 8)
    for b in raw:
        push(b, 8)
    push(0, min(4, ndata * 8 - len(bits)))
    push(0, -len(bits) % 8)
    pad = 0
    while len(bits) < ndata * 8:
        push((0xEC, 0x11)[pad % 2], 8)
        pad += 1
    data = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    blocks = [data] if idx < 3 else [data[:32], data[32:]]
    eccs = [_ecc(b, (total - ndata) // len(blocks)) for b in blocks]
    words = [w for group in (blocks, eccs) for col in zip(*group) for w in col]
    stream = [(w >> i) & 1 for w in words for i in range(7, -1, -1)]

    mat = [[0] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    def put(r, c, dark):
        func[r][c] = True
        mat[r][c] = int(dark)

    for row, col in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= row + r < n and 0 <= col + c < n:
                    ring = max(abs(r - 3), abs(c - 3))
                    put(row + r, col + c, ring in (0, 1, 3))
    for i in range(8, n - 8):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    if align:
        for r in range(-2, 3):
            for c in range(-2, 3):
                put(align + r, align + c, max(abs(r), abs(c)) != 1)
    for i in range(9):
        func[8][i] = True
    for i in range(8):
        func[i][8] = func[8][n - 1 - i] = True
    for i in range(7):
        func[n - 1 - i][8] = True
    put(4 * (idx + 1) + 9, 8, True)

    pos, up, col = 0, True, n - 1
    while col > 0:
        if col == 6:
            col -= 1
        for k in range(n):
            r = n - 1 - k if up else k
            for c in (col, col - 1):
                if not func[r][c]:
                    bit = stream[pos] if pos < len(stream) else 0
                    pos += 1
                    mat[r][c] = bit ^ ((r + c) % 2 == 0)   # 마스크 0
        up, col = not up, col - 2

    fmt = 0x5412   # ECC M(00) + 마스크 0(000)의 포맷 정보
    bit = lambda i: (fmt >> i) & 1  # noqa: E731
    for k in range(6):
        mat[8][k] = bit(14 - k)
        mat[k][8] = bit(k)
    mat[8][7], mat[8][8], mat[7][8] = bit(8), bit(7), bit(6)
    for k in range(7):
        mat[n - 1 - k][8] = bit(14 - k)
    for k in range(8):
        mat[8][n - 8 + k] = bit(7 - k)
    return [[int(v) for v in row] for row in mat]


def svg(text: str, quiet: int = 4) -> str:
    """인쇄용 SVG. 인식에 필요한 흰 여백 4칸을 포함한다."""
    mat = matrix(text)
    size = len(mat) + quiet * 2
    path = "".join(f"M{c + quiet} {r + quiet}h1v1h-1z"
                   for r, row in enumerate(mat) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'shape-rendering="crispEdges"><path fill="#fff" d="M0 0h{size}v{size}H0z"/>'
            f'<path fill="#000" d="{path}"/></svg>')


def wifi_text(ssid: str, password: str) -> str:
    """WIFI: 형식. 구분자로 쓰이는 문자는 역슬래시로 이스케이프한다."""
    def esc(s):
        return "".join("\\" + ch if ch in '\\;,":' else ch for ch in s)
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"
