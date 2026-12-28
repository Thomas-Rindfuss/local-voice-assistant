"""Draws a QR code in the terminal, so a sign-in code never has to be sent to a website that makes them."""

SIZES = {1: (19, 7), 2: (34, 10), 3: (55, 15), 4: (80, 20), 5: (108, 26)}  # version: data bytes, repair bytes (level L)


def _repair(data: list[int], count: int) -> list[int]:
    power, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        power[i], log[x] = x, i
        x = x << 1 ^ (0x11D if x & 0x80 else 0)
    power[255:510] = power[:255]
    times = lambda a, b: power[log[a] + log[b]] if a and b else 0
    generator = [1]
    for i in range(count):
        longer = generator + [0]
        for j, g in enumerate(generator):
            longer[j + 1] ^= times(g, power[i])
        generator = longer
    rest = data + [0] * count
    for i in range(len(data)):
        first = rest[i]
        for j, g in enumerate(generator):
            rest[i + j] ^= times(g, first)
    return rest[len(data):]


def make(text: str) -> list[list[bool]]:
    raw = text.encode()
    version = next((v for v, (room, _) in SIZES.items() if len(raw) + 2 <= room), None)
    if not version:
        raise ValueError("Too long for this QR code")
    room, repair = SIZES[version]
    bits = "0100" + f"{len(raw):08b}" + "".join(f"{b:08b}" for b in raw) + "0000"
    bits = bits[:room * 8]
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(room - len(data))]
    stream = "".join(f"{b:08b}" for b in data + _repair(data, repair))

    n = 17 + 4 * version
    grid = [[None] * n for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):  # the three corner squares and their white borders
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < n and 0 <= left + c < n:
                    ring = max(abs(r - 3), abs(c - 3))
                    grid[top + r][left + c] = ring not in (2, 4)
    if version > 1:
        for r in range(-2, 3):
            for c in range(-2, 3):
                grid[n - 7 + r][n - 7 + c] = max(abs(r), abs(c)) != 1
    for i in range(8, n - 8):
        grid[6][i] = grid[i][6] = i % 2 == 0

    mask = 0
    info = 0b01 << 3 | mask
    left_over = info << 10
    for i in range(14, 9, -1):
        if left_over >> i & 1:
            left_over ^= 0x537 << (i - 10)
    info = (info << 10 | left_over) ^ 0x5412
    bit = lambda i: bool(info >> i & 1)
    for i in range(6):
        grid[i][8] = bit(i)
        grid[8][5 - i] = bit(9 + i)
    grid[7][8], grid[8][8], grid[8][7] = bit(6), bit(7), bit(8)
    for i in range(8):
        grid[8][n - 1 - i] = bit(i)
    for i in range(8, 15):
        grid[n - 15 + i][8] = bit(i)
    grid[n - 8][8] = True

    spot, up, right = 0, True, n - 1
    while right > 0:
        if right == 6:
            right = 5
        for r in range(n - 1, -1, -1) if up else range(n):
            for c in (right, right - 1):
                if grid[r][c] is None:
                    dark = spot < len(stream) and stream[spot] == "1"
                    grid[r][c] = dark ^ ((r + c) % 2 == 0)
                    spot += 1
        up, right = not up, right - 2
    return grid


def draw(text: str) -> str:
    grid = make(text)
    n, edge = len(grid), 3
    dark = lambda r, c: 0 <= r < n and 0 <= c < n and grid[r][c]
    color = lambda d: "0;0;0" if d else "255;255;255"
    lines = []
    for r in range(-edge, n + edge, 2):
        lines.append("".join(f"\x1b[38;2;{color(dark(r, c))}m\x1b[48;2;{color(dark(r + 1, c))}m\u2580"
                             for c in range(-edge, n + edge)) + "\x1b[0m")
    return "\n".join(lines)
