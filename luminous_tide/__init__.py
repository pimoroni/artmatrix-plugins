"""Luminous Tide. A 128 x 128 jellyfish colony with an optional JSON feed."""

import math
import time
from array import array
from random import getrandbits

import micropython
from micropython import const
from plugin_config import plugin_config

settings = plugin_config(
    "luminous_tide", {"show_fps": False, "data_url": "", "poll_seconds": 10}
)
show_fps = settings["show_fps"]
data_url = settings["data_url"].strip() if isinstance(settings["data_url"], str) else ""
# The firmware template evaluates attributes without escaping them.
url_value = (
    data_url.replace("&", "&amp;")
    .replace('"', "&quot;")
    .replace("<", "&lt;")
    .replace(">", "&gt;")
)
poll_seconds = max(1, min(3600, settings["poll_seconds"]))
FRAME_MS = const(50)
MAX_JELLIES = const(12)
OPAQUE = const(-16777216)  # 0xff000000 in a signed 32-bit register
SIN = array("i", [256 + round(256 * math.sin(i * math.pi / 512)) for i in range(1024)])


def rnd(low, high):
    return low + (high - low) * (getrandbits(16) / 65536)


def clamp(x, low, high):
    return max(low, min(high, x))


def words(count):
    return array("I", bytes(count * 4))


def pack(r, g, b):
    # PicoVector stores RGBA in increasing byte order.
    return 0xFF000000 | (int(b) << 16) | (int(g) << 8) | int(r)


def ramp(colors, value):
    pos = clamp(value, 0, 1) * (len(colors) - 1)
    i = min(len(colors) - 2, int(pos))
    a, b = colors[i], colors[i + 1]
    f = pos - i
    return pack(
        (a >> 16) * (1 - f) + (b >> 16) * f,
        ((a >> 8) & 255) * (1 - f) + ((b >> 8) & 255) * f,
        (a & 255) * (1 - f) + (b & 255) * f,
    )


# Cyan, orange and violet. Each animal can use the full gradient.
SHELLS = (
    (0x141468, 0x1537AB, 0x027BCC, 0x00C5EB, 0x48FFD7, 0xCBFFE7, 0xFAFFFF),
    (0x411258, 0x961451, 0xE93366, 0xFF7148, 0xFFB452, 0xFFED9D, 0xFFFBEA),
    (0x260B56, 0x5B20B5, 0x9D3BF7, 0xE966FB, 0xFFA3EC, 0xFFE0F6, 0xF5F5FF),
)
INK = tuple(array("I", [ramp(colors, i / 63) for i in range(64)]) for colors in SHELLS)
SEA = (0x079EBE, 0x01518D, 0x092762, 0x0B1948, 0x06092A, 0x060722, 0x06061B)
REEF = words(128 * 128)
RAYS = bytearray(256)


def reef():
    def mark(x, y, color):
        x, y = round(x), round(y)
        if 0 <= x < 128 and 0 <= y < 128:
            REEF[y * 128 + x] = color

    def coral(x, y, angle, length, depth, colors):
        # Forked corals grow once when the plugin is loaded.
        for i in range(length):
            angle += rnd(-0.21, 0.21)
            x += math.sin(angle)
            y -= math.cos(angle)
            mark(x, y, colors[0 if i < length * 0.55 else 1])
            if depth and i == length // 2:
                coral(x, y, angle + rnd(-1.1, 1.1), length // 2, depth - 1, colors)
        if depth:
            for delta in (-0.58, 0.58):
                coral(x, y, angle + delta, int(length * 0.74), depth - 1, colors)
        else:
            mark(x, y, colors[2])

    for layer in range(3):
        base = (pack(12, 32, 84), pack(8, 22, 62), pack(5, 10, 36))[layer]
        lip = (pack(16, 65, 112), pack(11, 50, 90), pack(16, 38, 77))[layer]
        edge = 0
        for x in range(128):
            edge = edge * 0.8 + rnd(-2, 2)
            h = int(
                112
                + layer * 9
                - 54 * (abs(x - 64) / 64) ** 3.5
                + math.sin(x * 0.2 + layer) * 4
                + math.sin(x * 0.42) * 2
                + edge
            )
            for y in range(h, 128):
                mark(x, y, lip if y < h + 3 and getrandbits(2) else base)
            if abs(x - 64) > 22 and getrandbits(2) == 0:
                for i in range(4 + getrandbits(4)):
                    xx = x + math.sin(i * 0.38 + x) * 1.6
                    mark(xx, h - i, lip)
                    if i % 3 == 1:
                        mark(xx + 1, h - i - 1, lip)
    far = (pack(8, 30, 78), pack(11, 50, 106), pack(22, 76, 128))
    red = (pack(73, 18, 83), pack(155, 42, 121), pack(237, 88, 143))
    teal = (pack(6, 28, 78), pack(0, 95, 124), pack(27, 218, 203))
    coral(121, 88, -0.57, 11, 3, far)
    coral(6, 77, 0.55, 9, 3, far)
    coral(12, 120, 0.16, 12, 3, red)
    coral(124, 109, -0.33, 10, 3, red)
    coral(96, 130, -0.35, 9, 3, far)
    coral(34, 132, -0.6, 7, 3, teal)


def seawater():
    # Precompute a depth gradient at 16 light levels. One lookup per open pixel.
    lut = words(128 * 16)
    for depth in range(128):
        for light in range(16):
            f = light / 15
            c = ramp(SEA, (0.81 - f * 0.29) * depth / 128 + 0.10)
            add = (1 - depth / 128) ** 2 * f * 0.55
            lut[depth * 16 + light] = pack(
                (c & 255) + 18 * add,
                ((c >> 8) & 255) + 135 * add,
                min(255, ((c >> 16) & 255) + 159 * add),
            )
    return lut


@micropython.viper
def map_depth(rocks: ptr32):
    # Store a water table offset in each transparent pixel. Coral keeps
    # its opaque alpha byte so the same array is also the occlusion mask.
    for y in range(128):
        for x in range(128):
            at = (y << 7) + x
            if rocks[at] == 0:
                d = x - 58
                if d < 0:
                    d = -d
                depth = y + (d >> 2)
                if depth > 127:
                    depth = 127
                rocks[at] = depth << 4


reef()
map_depth(REEF)
BASE_WATER = seawater()
WATER = BASE_WATER[:]


@micropython.viper
def tint_water(lut: ptr32, base: ptr32, level: int):
    # Tint the small light table only when the tide crosses a whole step.
    # A darker indigo shelf at ebb, green shafts at flood and violet depths
    # during a bloom. The reef keeps its own pigments throughout.
    for i in range(2048):
        color = base[i]
        r = color & 255
        g = (color >> 8) & 255
        b = (color >> 16) & 255
        if level < 40:
            g = (g * (10 + level)) // 50
            b = (b * (30 + level)) // 70
            r = (r * (40 + level)) // 80
        else:
            rise = level - 40
            g += (g * rise) >> 6
            b += ((b + 48) * rise) >> 8
            if level > 78:
                flare = level - 78
                r += (flare * (30 + (i >> 5))) >> 5
                g -= (flare * g) >> 6
                b += flare
            if g > 255:
                g = 255
            if b > 255:
                b = 255
        lut[i] = ((color >> 24) << 24) | r | (g << 8) | (b << 16)


@micropython.viper
def ocean(pixels: ptr32, rocks: ptr32, lut: ptr32, rays: ptr8, wave: ptr32, tick: int):
    # A fan of moving light shafts refracted by the surface.
    for i in range(256):
        p = i + ((wave[(tick * 7 + i * 14) & 1023] - 256) >> 6)
        level = wave[(p * 19 + tick * 4) & 1023] + (
            wave[(p * 51 - tick * 7) & 1023] * 3 >> 2
        )
        level += wave[(p * 151 + tick * 10) & 1023] >> 2
        level = (level - 265) >> 5
        if level < 2:
            level = 2
        if level > 15:
            level = 15
        # The edges of the reef shade the water.
        dist = i - 108
        if dist < 0:
            dist = -dist
        rays[i] = (level * (128 - ((dist * 3) >> 2))) >> 7
    for y in range(128):
        origin = (56 << 8) + y * 105 + wave[(y * 13 + tick * 4) & 1023] - 256
        step = 256 - ((y * 7) >> 2)
        for x in range(128):
            at = (y << 7) + x
            color = rocks[at]
            if color >> 24 == 0:
                color = lut[color + rays[origin >> 8]]
            pixels[at] = color
            origin += step
    for y in range(8):
        for x in range(128):
            q = (
                wave[(x * 15 + y * 223 + tick * 9) & 1023]
                + wave[((x >> 2) * 83 - y * 99 - tick * 11) & 1023]
            )
            if q > 630:
                at = (y << 7) + x
                bright = ((q - 630) * (9 - y)) >> 6
                old = pixels[at]
                g = ((old >> 8) & 255) + bright
                b = ((old >> 16) & 255) + bright
                if g > 255:
                    g = 255
                if b > 255:
                    b = 255
                pixels[at] = OPAQUE | ((old & 255) + bright) | (g << 8) | (b << 16)


def bell_texture():
    # Local coordinates for a scalloped bell. Index zero is transparent.
    tex = bytearray(64 * 48)
    for x in range(64):
        u = (x - 31.5) / 32
        side = math.sqrt(1 - u * u)
        crown = -side * (1 + 0.07 * u * u)
        fold = math.cos(u * 15.3)
        rim = side * (0.135 + 0.061 * fold)
        light = max(0, 1 - abs(u + 0.37) * 1.65)
        for y in range(48):
            v = (y - 34) / 32
            if v < crown or v > rim + 0.09:
                continue
            depth = (v - crown) * 12
            hem = (rim - v) * 12
            if depth < 1.05:
                shade = 0.79 + 0.19 * light
            elif depth < 2.1 and abs(u) < 0.86:
                shade = 0.69 + 0.14 * light
            elif hem < 0:
                shade = 0.22 + 0.2 * fold
            elif hem < 1.15:
                shade = 0.84 + 0.11 * fold
            elif hem < 2.22:
                shade = 0.57 + 0.14 * fold
            else:
                level = (v - crown) / (rim - crown + 0.01)
                stripe = math.cos(math.atan2(u, 0.12 - v) * 12 + math.sin(v * 4) * 0.34)
                shape = max(0, 1 - (u * u * 3.1 + (v + 0.18) ** 2 * 5.8))
                shade = (
                    0.42
                    + 0.23 * (1 - level)
                    + 0.115 * light
                    + 0.14 * abs(u)
                    + 0.055 * stripe
                )
                shade -= 0.27 * shape + 0.09 * max(0, (level - 0.38) * 2.5)
                if (
                    math.cos(u * 12.4 / (0.9 + 0.1 * side) - v * 0.65) > 0.72
                    and level > 0.62
                ):
                    shade += 0.21
                if abs(v + 0.22 + math.cos(u * 10) * 0.054) < 0.048 and abs(u) < 0.71:
                    shade += 0.23
                if getrandbits(5) == 0:
                    shade += 0.34
            tex[y * 64 + x] = clamp(round(shade * 63), 1, 63)
    return tex


BELL = bell_texture()


@micropython.viper
def bell(
    pixels: ptr32,
    tex: ptr8,
    ink: ptr32,
    cx: int,
    cy: int,
    radius: int,
    ux: int,
    uy: int,
    vx: int,
    vy: int,
    light: int,
):
    # Inverse rotation and contraction in Q8 texture space.
    for y in range(cy - radius, cy + radius + 1):
        if y >= 0 and y < 128:
            u = (32 << 8) - ux * radius + uy * (y - cy)
            v = (34 << 8) - vx * radius + vy * (y - cy)
            for x in range(cx - radius, cx + radius + 1):
                if x >= 0 and x < 128 and u >= 0 and u < 16384 and v >= 0 and v < 12288:
                    shade = tex[((v >> 8) << 6) + (u >> 8)]
                    if shade:
                        shade += light
                        if shade > 63:
                            shade = 63
                        if shade < 0:
                            shade = 0
                        pixels[(y << 7) + x] = ink[shade]
                u += ux
                v += vx


@micropython.viper
def glow(pixels: ptr32, cx: int, cy: int, radius: int, color: int, strength: int):
    # Quadratic additive falloff, clamped per channel.
    r2 = radius * radius
    # Compute the reciprocal once, not once per pixel.
    scale = (1 << 18) // r2
    for y in range(cy - radius, cy + radius + 1):
        if y >= 0 and y < 128:
            row = r2 - (y - cy) * (y - cy)
            for x in range(cx - radius, cx + radius + 1):
                q = row - (x - cx) * (x - cx)
                if q > 0 and x >= 0 and x < 128:
                    falloff = (q * scale) >> 10
                    a = (falloff * falloff * strength) >> 10
                    at = (y << 7) + x
                    old = pixels[at]
                    r = (old & 255) + (((color & 255) * a) >> 14)
                    g = ((old >> 8) & 255) + ((((color >> 8) & 255) * a) >> 14)
                    b = ((old >> 16) & 255) + ((((color >> 16) & 255) * a) >> 14)
                    if r > 255:
                        r = 255
                    if g > 255:
                        g = 255
                    if b > 255:
                        b = 255
                    pixels[at] = OPAQUE | r | (g << 8) | (b << 16)


# Currents are sampled at the 17 x 17 corners of an eight-pixel grid.
# Velocities use 1/256 px per frame, biased by 2048 for unsigned loads.
FIELD_X = words(17 * 17)
FIELD_Y = words(17 * 17)
WAKE = bytearray(17 * 17)
VORTICES = const(7)
VORTEX = words(VORTICES * 6)
next_vortex = 0


def current(x, y, power):
    global next_vortex
    i = next_vortex * 6
    next_vortex = (next_vortex + 1) % VORTICES
    VORTEX[i] = clamp(round(x), 0, 127)
    VORTEX[i + 1] = clamp(round(y), 0, 127)
    VORTEX[i + 2] = frame
    VORTEX[i + 3] = frame + 72 + getrandbits(5)
    VORTEX[i + 4] = round(power * 150)
    VORTEX[i + 5] = getrandbits(1)


@micropython.viper
def currents(fx: ptr32, fy: ptr32, wave: ptr32, vort: ptr32, tick: int):
    drift = 21 + (int(tide_level) * 7) // 10
    for y in range(17):
        for x in range(17):
            i = y * 17 + x
            u = wave[(y * 106 - tick * 6) & 1023] - 256
            v = wave[(x * 121 + 256 + tick * 5) & 1023] - 256
            u += ((wave[(x * 81 + y * 38 + tick * 7) & 1023] - 256) * 2) // 3
            v += wave[(x * 87 + y * 59 + tick * 7) & 1023] - 256
            fx[i] = 2048 + (u * drift >> 8)
            fy[i] = 2048 + (v * drift >> 9)
    for n in range(VORTICES):
        j = n * 6
        left = vort[j + 3] - tick
        if left > 0:
            age = tick - vort[j + 2]
            weight = left * vort[j + 4]
            impulse = 12 - age
            if impulse < 0:
                impulse = 0
            spin = 12 - impulse
            if vort[j + 5]:
                spin = -spin
            for y in range(17):
                dy = (y << 3) - vort[j + 1]
                for x in range(17):
                    dx = (x << 3) - vort[j]
                    i = y * 17 + x
                    power = (weight * 5) // (dx * dx + dy * dy + 210)
                    fx[i] += (power * (impulse * dx - spin * dy)) >> 7
                    fy[i] += (power * (impulse * dy + spin * dx)) >> 7


# Draw a chain from root to tip. Each node keeps its previous position.
# Each x/y pair is biased by 65536 so offscreen coordinates stay unsigned.
@micropython.viper
def tentacles(
    pixels: ptr32,
    nodes: ptr32,
    wave: ptr32,
    ink: ptr32,
    fx: ptr32,
    fy: ptr32,
    cx: int,
    cy: int,
    span_x: int,
    span_y: int,
    strands: int,
    steps: int,
    size: int,
    tick: int,
    phase: int,
    light: int,
):
    for s in range(strands):
        base = s * (steps * 2 + 1)
        drift = nodes[base]
        offset = (s * 2 + 1 - strands) * 210 // (strands - 1)
        x = cx + (span_x * offset >> 8)
        y = cy + (span_y * offset >> 8)
        ribbon = strands == 9 and (s == 3 or s == 5)
        length = (size * (470 + (drift & 255))) // (steps << 8)
        if ribbon:
            length = (size * 2) // steps
        for i in range(steps):
            node = base + 1 + (i << 1)
            bx = nodes[node] - 65536
            by = nodes[node + 1] - 65536
            # Interpolate the current at the old node. Clamp offscreen tips.
            gx = bx >> 7
            gy = by >> 7
            if gx < 0:
                gx = 0
            if gy < 0:
                gy = 0
            if gx > 255:
                gx = 255
            if gy > 255:
                gy = 255
            cell = (gy >> 4) * 17 + (gx >> 4)
            u = gx & 15
            v = gy & 15
            top = fx[cell] * (16 - u) + fx[cell + 1] * u
            bottom = fx[cell + 17] * (16 - u) + fx[cell + 18] * u
            flow_x = ((top * (16 - v) + bottom * v) >> 8) - 2048
            top = fy[cell] * (16 - u) + fy[cell + 1] * u
            bottom = fy[cell + 17] * (16 - u) + fy[cell + 18] * u
            flow_y = ((top * (16 - v) + bottom * v) >> 8) - 2048
            curl = (
                wave[(i * 83 - tick * 31 + drift) & 1023]
                + wave[(i * 47 - tick * 17 + phase) & 1023]
                - 512
            )
            dx = bx - x + flow_x + ((curl * 49) >> 8) + (offset >> 3) - (span_y >> 6)
            dy = by - y + flow_y + 62 + (span_x >> 7)
            # Approximate the Euclidean length with max + 3/8 min.
            ax = dx
            ay = dy
            if ax < 0:
                ax = -ax
            if ay < 0:
                ay = -ay
            if ax > ay:
                distance = ax + ((ay * 3) >> 3)
            else:
                distance = ay + ((ax * 3) >> 3)
            scale = (length << 8) // (distance + 1)
            bx = x + ((dx * scale) >> 8)
            by = y + ((dy * scale) >> 8)
            nodes[node] = bx + 65536
            nodes[node + 1] = by + 65536
            shade = 24 + (wave[(i * 89 - tick * 42 + drift) & 1023] >> 5) + light
            flash = wave[(tick * 33 - i * 56 + drift) & 1023] - 425
            if flash > 0:
                shade += flash >> 2
            shade -= (i * 17) // steps
            if shade < 3:
                shade = 3
            if shade > 50:
                shade = 50
            if ribbon:
                shade += 11
            color = ink[shade]
            # A segment is at most a few pixels long. Fill its intermediate pixels.
            px = (x + 128) >> 8
            py = (y + 128) >> 8
            ex = (bx + 128) >> 8
            ey = (by + 128) >> 8
            while True:
                if px >= 0 and px < 128 and py >= 0 and py < 128:
                    at = (py << 7) + px
                    pixels[at] = color
                    if ribbon and px < 127:
                        pixels[at + 1] = ink[shade - 9]
                if px == ex and py == ey:
                    break
                if px < ex:
                    px += 1
                elif px > ex:
                    px -= 1
                if py < ey:
                    py += 1
                elif py > ey:
                    py -= 1
            x = bx
            y = by


class Jelly:
    def __init__(self, kind, x, y, size, tilt, adult=False):
        self.kind = kind
        self.adult = adult
        self.x, self.y = x, y
        self.vx, self.vy = math.sin(tilt) * 6, rnd(-3, 1)
        self.r = self.target = size
        self.depth = y
        self.tilt = self.aim = tilt
        self.age = self.charge = 0
        self.repel_x = self.repel_y = 0.0
        self.life = 260 + getrandbits(8)
        self.phase = getrandbits(10)
        self.pulse = rnd(0, 0.4)
        self.heat = 0.12
        self.beat = frame + 6 + getrandbits(5)
        self.turn_at = frame + 18 + getrandbits(6)
        self.strands = 9 if adult else 5
        self.steps = 22 if adult else 9
        self.nodes = words(self.strands * (2 * self.steps + 1))
        self.reset_tips(round(x * 256), round(y * 256), round(size * 256))

    @micropython.viper
    def reset_tips(self, x: int, y: int, size: int):
        nodes = ptr32(self.nodes)
        strands = int(self.strands)
        steps = int(self.steps)
        seed = int(self.phase)
        wave = ptr32(SIN)
        for s in range(strands):
            base = s * (steps * 2 + 1)
            phase = (seed + s * 373) & 1023
            nodes[base] = phase
            offset = (s * 2 + 1 - strands) * size * 4 // ((strands - 1) * 5)
            for i in range(steps):
                idx = base + 1 + i * 2
                sway = wave[(phase + 58 * i) & 1023] - 256
                nodes[idx] = 65536 + x + offset + (sway * size >> 10)
                nodes[idx + 1] = 65536 + y + (size * 2 * i) // steps

    def swim(self, slot):
        self.age += 1
        self.r += (self.target - self.r) * 0.013
        self.heat *= 0.941
        self.pulse *= 0.88
        if self.x < self.r + 4:
            self.aim = 0.8
        elif self.x > 124 - self.r:
            self.aim = -0.8
        elif frame >= self.turn_at:
            self.aim = clamp(rnd(-0.93, 0.93) + (64 - self.x) * 0.012, -1, 1)
            self.turn_at = frame + 22 + getrandbits(6)
            if getrandbits(1):
                self.depth = rnd(24, 85)
        if frame >= self.beat:
            self.beat = frame + int(rnd(26, 73) / (1 + self.heat * 0.81))
            self.pulse = 1
            force = (8 if self.adult else 11) + 6 * self.heat
            self.vx += math.sin(self.tilt) * force
            self.vy -= math.cos(self.tilt) * force

        index = clamp(round(self.y / 8), 0, 16) * 17 + clamp(round(self.x / 8), 0, 16)
        ax = (FIELD_X[index] - 2048) * 0.075 + (64 - self.x) * 0.084 + self.aim * 2.4
        ay = (FIELD_Y[index] - 2048) * 0.07 + (self.depth - self.y) * 0.21 + 5.6
        # Young spread into deeper water as the surface gets crowded.
        if not self.adult and tide_level > 40:
            ay += (self.depth + 12 - self.y) * ((tide_level - 40) * 0.005)
        # Neighbours move only a few pixels in three frames. Stagger the
        # pair checks for young, but integrate motion and wake every frame.
        if self.adult or len(colony) < 7 or (frame + slot) % 3 == 0:
            self.repel_x = self.repel_y = 0.0
            for other in colony:
                if other is self or (self.adult and not other.adult):
                    continue
                dx, dy = self.x - other.x, self.y - other.y
                space = 1.25 * (self.r + other.r) + (10 if self.adult else 1)
                d2 = dx * dx + dy * dy
                if 0 < d2 < space * space:
                    d = math.sqrt(d2)
                    push = (space - d) * (1.6 if self.adult else 0.97) / d
                    self.repel_x += dx * push
                    self.repel_y += dy * push
        ax += self.repel_x
        ay += self.repel_y
        pad = self.r + 5
        ax += 2.12 * (max(0, pad - self.x) - max(0, self.x + pad - 127))
        ay += 1.65 * (max(0, pad + 9 - self.y) - max(0, self.y - 96))
        self.vx = (self.vx + ax * 0.05) * 0.946
        self.vy = (self.vy + ay * 0.05) * 0.946
        self.x = clamp(self.x + self.vx * 0.05, self.r * 0.6, 128 - self.r * 0.6)
        self.y = clamp(self.y + self.vy * 0.05, self.r * 0.8 + 2, 111)
        heading = self.vx * 0.063 + self.aim * 0.56 + (FIELD_X[index] - 2048) * 0.0018
        self.tilt += (clamp(heading, -1.1, 1.1) - self.tilt) * 0.086

    def draw(self, pixels):
        ink = INK[self.kind]
        size = self.r
        if not self.adult:
            size *= min(
                1, 0.29 + self.age * 0.02, 0.64 + (self.life - self.age) * 0.011
            )
        pulse = (SIN[(frame * 23 + self.phase) & 1023] - 256) / 256
        w = size * (1.025 - 0.20 * self.pulse + 0.025 * pulse)
        h = size * (0.82 + 0.22 * self.pulse + 0.044 * pulse)
        c, s = math.cos(self.tilt), math.sin(self.tilt)
        x, y = round(self.x), round(self.y)
        light = round(self.heat * 6 + pulse * 3) + (tide_level - 40) // 10
        glow(
            pixels,
            x,
            y,
            round(w * (1.85 if self.adult else 1.55)) + 1,
            ink[22] & 0xFFFFFF,
            44 + (tide_level * 3 // 4) + round(self.heat * 49),
        )
        tentacles(
            pixels,
            self.nodes,
            SIN,
            ink,
            FIELD_X,
            FIELD_Y,
            round(self.x * 256),
            round(self.y * 256),
            round(c * w * 256),
            round(s * w * 256),
            self.strands,
            self.steps,
            round(size * 256),
            frame,
            self.phase,
            light,
        )
        bell(
            pixels,
            BELL,
            ink,
            x,
            y,
            round(max(w, h)) + 2,
            round(c * 8192 / w),
            round(s * 8192 / w),
            round(-s * 8192 / h),
            round(c * 8192 / h),
            light,
        )
        if self.adult:
            gx = x + round(-0.46 * w * c + 0.77 * h * s)
            gy = y + round(-0.46 * w * s - 0.77 * h * c)
            glow(pixels, gx, gy, 3, ink[32] & 0xFFFFFF, 124 + light * 6)


# Drifting plankton, fish schools and foreground sea grass.
MOTES = const(245)
DUST = words(MOTES * 3)
for _i in range(MOTES):
    DUST[3 * _i] = getrandbits(15)
    DUST[3 * _i + 1] = getrandbits(15)
    DUST[3 * _i + 2] = getrandbits(10)


@micropython.viper
def ribbons(
    pixels: ptr32,
    rocks: ptr32,
    wave: ptr32,
    flow: ptr32,
    dust: ptr32,
    tick: int,
    strength: int,
):
    # Two plankton fronts fold through one another. Sample the vertical
    # current between grid columns so a passing pressure wave bends the light.
    if strength <= 0:
        return
    for layer in range(2):
        t = tick * (3 + layer) + layer * 389
        for col in range(128):
            x = col
            if layer:
                x = 127 - col
            phase = col * 8 - t + (wave[(col * 5 + t) & 1023] >> 1)
            center = 34 + layer * 36 + (wave[phase & 1023] >> 4)
            center += (wave[(col * 13 + t * 2) & 1023] >> 5) - 8
            center += (wave[(t + 451 * layer) & 1023] >> 4) - 16
            cell = (center >> 3) * 17 + (x >> 3)
            lift = (flow[cell] - 2048) * (8 - (x & 7)) + (flow[cell + 1] - 2048) * (
                x & 7
            )
            center += lift >> 8
            energy = (wave[(phase * 2 - tick * 4) & 1023] * strength) >> 7
            energy += (wave[(col * 5 - t * 3) & 1023] * strength) >> 8
            # Each bright core is surrounded by a soft wake and stray sparks.
            noise = dust[((col - (tick >> 1)) & 127) * 3 + 2]
            # Sample a narrow core and two moving sparks in its outer wake.
            # Avoid shading twenty-one pixels per column for a few sparks.
            for point in range(11):
                dy = point - 4
                if point == 9:
                    dy = (noise & 7) - 10
                if point == 10:
                    dy = 3 + ((noise >> 5) & 7)
                y = center + dy
                if y < 0 or y > 127:
                    continue
                at = y * 128 + x
                if rocks[at] >> 24:
                    continue
                dist = dy
                if dist < 0:
                    dist = -dist
                light = (energy * (5 - dist)) >> 3
                if point >= 9:
                    light = energy * (noise & 15) >> 4
                if light > 0:
                    old = pixels[at]
                    r = old & 255
                    g = (old >> 8) & 255
                    b = ((old >> 16) & 255) + light
                    if layer:
                        r += light
                        g += light >> 2
                    else:
                        g += (light * 3) >> 1
                        r += light >> 3
                    if r > 255:
                        r = 255
                    if g > 255:
                        g = 255
                    if b > 255:
                        b = 255
                    pixels[at] = OPAQUE | r | (g << 8) | (b << 16)


@micropython.viper
def habitat(
    pixels: ptr32, dust: ptr32, wave: ptr32, fx: ptr32, fy: ptr32, wake: ptr8, tick: int
):
    tide_light = int(tide_level)
    for i in range(45 + 2 * tide_light):
        j = i * 3
        x = dust[j]
        y = dust[j + 1]
        phase = dust[j + 2]
        grid = (y >> 11) * 17 + (x >> 11)
        x = (x + ((fx[grid] - 2048) >> 1)) & 32767
        y = (y + ((fy[grid] - 2048) >> 1) - 13 - (phase & 47)) & 32767
        dust[j] = x
        dust[j + 1] = y
        at = ((y >> 8) << 7) + (x >> 8)
        level = wave[(phase + tick * (6 + (phase & 7))) & 1023]
        bright = 14 + (tide_light >> 1) + ((level * (phase & 127)) >> 9)
        pixels[at] = OPAQUE | (bright >> 2) | (bright << 8) | ((bright + 45) << 16)
        if (
            ((level > 505 - tide_light and phase & 7 == 0) or wake[grid] > 148)
            and at >= 128
            and at < 16256
        ):
            pixels[at - 128] = OPAQUE | 0xDD9455
            pixels[at + 128] = OPAQUE | 0xDD9455
            if (at & 127) > 0 and (at & 127) < 127:
                pixels[at - 1] = OPAQUE | 0x92572C
                pixels[at + 1] = OPAQUE | 0x92572C
            pixels[at] = OPAQUE | 0xFFFBC7
    for group in range(3):
        speed = 3 + group
        x = ((tick * speed // 10 + group * 66 + 32) % 176) - 24
        if group == 1:
            x = 127 - x
        y = 19 + group * 33 + ((wave[(tick * 4 + group * 342) & 1023] - 256) >> 5)
        for i in range(9):
            px = (
                x
                + ((i * 17) % 35)
                - 17
                + ((wave[(tick * 15 + i * 73) & 1023] - 256) >> 7)
            )
            py = (
                y
                + ((i * 7) % 11)
                - 5
                + ((wave[(tick * 19 + i * 39) & 1023] - 256) >> 8)
            )
            if px <= 0 or px >= 127:
                continue
            # A school fans apart as the front passes, then regroups.
            kick = wake[(py >> 3) * 17 + (px >> 3)]
            px += (kick * (i - 4)) >> 7
            py += (kick * (((i * 7) % 9) - 4)) >> 7
            if px > 0 and px < 127 and py > 0 and py < 128:
                at = (py << 7) + px
                color = OPAQUE | 0x360F06
                if kick > 70 or (i + group) % 5 == 0:
                    color = OPAQUE | 0xD2A637
                pixels[at] = color
                pixels[at + 1] = color
                if (tick + 3 * i) & 4:
                    pixels[at - 129] = color


@micropython.viper
def grass(pixels: ptr32, wave: ptr32, wake: ptr8, tick: int):
    for i in range(38):
        root = (i * 23) % 32
        origin = 128 - ((32 - root) * (32 - root) >> 5)
        if i & 1:
            root = 127 - root
        size = 9 + (i * 11) % 14
        bend = wake[((origin - size) >> 3) * 17 + (root >> 3)]
        if root < 64:
            bend = -bend
        for j in range(size):
            x = root + ((j * (wave[(i * 91 + j * 30 + tick * 7) & 1023] - 256)) >> 11)
            x += (j * bend) >> 9
            y = origin - j
            if x > 0 and x < 127 and y < 128:
                at = (y << 7) + x
                lit = (j * j * 168) // (size * size)
                color = OPAQUE | (lit >> 3) | ((lit + 4) << 8) | ((lit + 31) << 16)
                pixels[at] = color
                if j % 3 == 1:
                    pixels[at - 127 + (i & 1) * -2] = color


# A bounded pool holds three types of particle. Positive modes home in on
# the corresponding adult. Negative modes turn the spray into a spiral.
CAPACITY = const(240)
STRIDE = const(8)
PARTICLES = words(CAPACITY * STRIDE)
PARENTS = words(6)
next_particle = 0


@micropython.viper
def scatter(
    pool: ptr32,
    start: int,
    count: int,
    kind: int,
    x: int,
    y: int,
    speed: int,
    mode: int,
    seed: int,
    wave: ptr32,
):
    for i in range(count):
        slot = ((start + i) % CAPACITY) * STRIDE
        phase = (seed + 371 * i) & 1023
        if mode < 0:
            phase = (seed + (i % 3) * 341 + i * 7) & 1023
        power = (speed * (128 + ((phase * 31) & 255))) >> 8
        pool[slot] = 65536 + x
        pool[slot + 1] = 65536 + y
        pool[slot + 2] = 4096 + ((power * (wave[(phase + 256) & 1023] - 256)) >> 8)
        pool[slot + 3] = 4096 + ((power * (wave[phase] - 256)) >> 8)
        pool[slot + 4] = 24 + (phase & 31)
        pool[slot + 5] = kind
        pool[slot + 6] = mode + 1
        pool[slot + 7] = phase


def spray(x, y, kind, number, speed, mode=0):
    global next_particle
    scatter(
        PARTICLES,
        next_particle,
        number,
        kind,
        round(x * 256),
        round(y * 256),
        round(speed * 12.8),
        mode,
        getrandbits(10),
        SIN,
    )
    next_particle = (next_particle + number) % CAPACITY


PARTICLE_INK = array("I", [color for palette in INK for color in palette])


@micropython.viper
def plankton(
    pixels: ptr32,
    pool: ptr32,
    target: ptr32,
    ink: ptr32,
    fx: ptr32,
    fy: ptr32,
    tick: int,
):
    for i in range(CAPACITY):
        j = i * STRIDE
        left = pool[j + 4]
        if left == 0:
            continue
        kind = pool[j + 5]
        mode = pool[j + 6]
        x = pool[j] - 65536
        y = pool[j + 1] - 65536
        dx = pool[j + 2] - 4096
        dy = pool[j + 3] - 4096
        if x < 0 or x >= 32768 or y < 0 or y >= 32768:
            pool[j + 4] = 0
            continue
        cell = (y >> 11) * 17 + (x >> 11)
        nx = (dx * 243 >> 8) + ((fx[cell] - 2048) >> 3)
        ny = (dy * 243 >> 8) + ((fy[cell] - 2048) >> 3) - 3
        if mode == 0:
            nx -= dy >> 3
            ny += dx >> 3
        if mode == 2:
            nx += (target[kind * 2] - x) >> 7
            ny += (target[kind * 2 + 1] - y) >> 7
        pool[j] = 65536 + x + nx
        pool[j + 1] = 65536 + y + ny
        pool[j + 2] = 4096 + nx
        pool[j + 3] = 4096 + ny
        pool[j + 4] = left - 1
        at = ((y >> 8) << 7) + (x >> 8)
        light = left + 10 + ((pool[j + 7] + tick) & 7)
        if light > 63:
            light = 63
        pixels[at] = ink[kind * 64 + light]
        if (
            light > 47
            and pool[j + 7] & 7 == 0
            and at >= 128
            and at < 16256
            and at & 127 > 0
            and at & 127 < 127
        ):
            faint = ink[kind * 64 + 24]
            pixels[at - 128] = faint
            pixels[at + 128] = faint
            pixels[at - 1] = faint
            pixels[at + 1] = faint


# The three adults always occupy slots 0..2. Each ten-second batch is
# split into short bursts rather than changing the speed of the whole scene.
frame = 0
colony = [
    Jelly(0, 94, 70, 13, -0.35, True),
    Jelly(1, 44, 43, 17, 0.29, True),
    Jelly(2, 25, 84, 9, -0.1, True),
]
for _kind, _x, _y, _size in (
    (2, 96, 22, 5.4),
    (0, 72, 95, 4.7),
    (1, 109, 41, 3.2),
    (0, 12, 31, 3.5),
    (2, 85, 31, 3),
):
    _young = Jelly(_kind, _x, _y, _size, rnd(-0.55, 0.55))
    _young.age = 120
    colony.append(_young)
events = []


def batch():
    # Generate a loose sequence of feeding, swimming and spawning.
    peak = getrandbits(8) % 3
    rush = rnd(0.66, 1.24)
    for k, average in enumerate((20, 7, 8)):
        volume = average * rush * (rnd(1.35, 2.25) if k == peak else rnd(0.48, 1.09))
        gather = round(volume * rnd(0.68, 1.32))
        flow = round(volume * rnd(0.7, 1.4))
        energy = round(volume * rnd(0.7, 1.32))
        wave = round(
            energy * (rnd(0.12, 0.26) if getrandbits(3) == 0 else rnd(0, 0.063))
        )
        colony[k].target = clamp(7.5 + (3.9 * flow + gather) / average, 9, 18.6)
        start = frame + 1 + getrandbits(7)
        for phase, total in enumerate((gather, flow, energy - wave, wave)):
            if total:
                when = (
                    frame + int(rnd(20, 194))
                    if phase == 3
                    else start + phase * int(rnd(11, 31))
                )
                events.append((when, k, phase, total))
    events.sort(reverse=True)


def endpoint(url):
    scheme, sep, rest = url.partition("://")
    scheme = scheme.lower()
    if not sep or scheme not in ("http", "https") or len(url) > 512:
        raise ValueError("Expected an HTTP or HTTPS URL")
    if "#" in url or any(ord(c) < 33 or ord(c) > 126 for c in url):
        raise ValueError("Use a URL without spaces or fragments")
    address, query, params = rest.partition("?")
    authority, _, path = address.partition("/")
    host, colon, number = authority.partition(":")
    allowed = "abcdefghijklmnopqrstuvwxyz0123456789-._"
    if not host or any(c not in allowed for c in host.lower()):
        raise ValueError("Expected a hostname or IPv4 address")
    secure = scheme == "https"
    port = 443 if secure else 80
    if colon:
        if not number.isdigit() or len(number) > 5 or not 1 <= int(number) <= 65535:
            raise ValueError("Invalid port")
        port = int(number)
    return host, port, secure, "/" + path + query + params


COLOURS = ("cyan", "orange", "violet")
EFFECTS = ("gather", "current", "bloom", "wave")
WAVE_FRAMES = const(43)


def levels(data, counts=False):
    """Validate the whole sample before changing any part of the scene."""
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    found = False
    result = []
    for name in COLOURS:
        group = data.get(name, {})
        if counts and type(group) is int:
            group = {"gather": group, "current": group, "bloom": group}
        if not isinstance(group, dict):
            raise ValueError("Expected an object for each colour")
        row = []
        for effect in EFFECTS:
            value = group.get(effect, 0)
            if type(value) is not int or value < 0 or (not counts and value > 100):
                raise ValueError("Invalid activity level")
            if counts:
                value = min(value, 1_000_000_000)
            found = found or effect in group
            row.append(value)
        result.append(row)
    if not found:
        raise ValueError("Missing colour or effect")
    return result


class CountFeed:
    """Turn counts into ongoing activity, independent of the polling clock."""

    def __init__(self):
        self.mean = [[None] * 4 for _ in COLOURS]
        self.previous = [None] * 3
        self.progress = [[int(rnd(1800, 3900)) for _ in range(3)] for _ in COLOURS]
        self.next_wave = 0

    def scale(self, k, phase, count):
        # Keep absolute differences on a log scale. Give a temporary boost
        # to changes relative to this colour and effect's own recent activity.
        size = math.log(1 + count)
        mean = self.mean[k][phase]
        if mean is None:
            mean = size
        change = size - mean
        # Limit how far a single outlier can move the baseline.
        weight = poll_seconds / (50 + poll_seconds)
        self.mean[k][phase] = mean + weight * clamp(change, -1.2, 1.2)
        if count == 0:
            return 0
        level = 100 * size / (size + 4) + 30 * change / (abs(change) + 1.5)
        return clamp(round(level), 10, 96)

    def accept(self, data, sample):
        self.activity = sample
        strongest = 0
        source = 0
        for k, row in enumerate(sample):
            previous = self.previous[k]
            simple = type(data.get(COLOURS[k])) is int
            count = row[1]
            self.previous[k] = count if simple else None
            for phase in range(4):
                row[phase] = self.scale(k, phase, row[phase])
            colony[k].target = 9 + 0.02 * row[0] + 0.075 * row[1]
            # A steady stream must not send a shock on every poll.
            if simple and previous is not None and count >= max(8, 3 * previous):
                row[3] = row[1]
            if row[3] > strongest:
                source, strongest = k, row[3]
        if strongest and frame >= self.next_wave:
            queue_wave(source, strongest)
            self.next_wave = frame + 160

    def play(self):
        # Forty steps per ten seconds at 20 FPS. Keep each clock running
        # across polls so even a constant sample has a changing rhythm.
        for k, row in enumerate(self.activity):
            progress = self.progress[k]
            for phase, rate in enumerate((7, 5, 2)):
                level = row[phase]
                if not level:
                    continue
                # The same count can feed a sparse or a thriving colony.
                progress[phase] += level * rate * (60 + tide_level) // 100
                if progress[phase] < 4000:
                    continue
                progress[phase] = int(rnd(-800, 800))
                if phase == 2:
                    # Small streams can still hatch young without filling the reef.
                    strength = max(1, level * level // 400 + tide_level // 10)
                else:
                    strength = (level * (18 if phase == 0 else 31) + 99) // 100
                feed(k, phase, strength)


def queue_wave(source, strength):
    # Finish the previous wave without letting it swallow a new colour.
    when = frame if surge is None else max(frame, surge.release + WAVE_FRAMES)
    events.append((when, source, 3, (strength * 6 + 99) // 100))


def apply_sample(sample):
    # Each response replaces pending activity. Leave the live swimmers alone.
    events.clear()
    strongest = 0
    source = 0
    for k, row in enumerate(sample):
        colony[k].target = 9 + 0.02 * row[0] + 0.075 * row[1]
        # Spread the small effects out so they do not fire in lockstep.
        for phase, limit in enumerate((18, 31, 31)):
            if row[phase]:
                delay = int(rnd(0, min(50, poll_seconds * 15)))
                strength = (row[phase] * limit + 99) // 100
                events.append((frame + delay, k, phase, strength))
        if row[3] > strongest:
            source, strongest = k, row[3]
    if strongest:
        queue_wave(source, strongest)
    events.sort(reverse=True)


client = None
if data_url:
    try:
        host, port, secure, path = endpoint(data_url)
    except ValueError as error:
        print("Luminous Tide using random motion:", error)
    else:
        import fetch

        client = fetch.AsyncFetch(
            host, port=port, use_tls=secure, max_bytes=4096, timeout=4
        )

last_poll = None
fetching = False
next_random = 0 if client is None else None
count_feed = None


# Optional, slow whole-reef motion shared by all three colours.
NORMAL_TIDE = const(40)
tide = 40.0
tide_level = NORMAL_TIDE
tide_target = NORMAL_TIDE


def accept_feed(data):
    global next_random, count_feed, tide_target
    counts = isinstance(data, dict) and "counts" in data
    sample = levels(data["counts"] if counts else data, counts)
    target = data.get("tide", NORMAL_TIDE)
    if type(target) is not int or not 0 <= target <= 100:
        raise ValueError("Tide must be a whole number from 0 to 100")
    tide_target = target
    if counts:
        if next_random is not None or count_feed is None:
            events.clear()
        if count_feed is None:
            count_feed = CountFeed()
        count_feed.accept(data["counts"], sample)
    else:
        count_feed = None
        apply_sample(sample)
    next_random = None


def random_motion():
    global next_random, tide_target
    tide_target = NORMAL_TIDE
    if next_random is None:
        events.clear()
        next_random = frame


def poll(now):
    global last_poll, fetching
    elapsed = time.ticks_diff(now, last_poll) if last_poll is not None else None
    try:
        if not fetching:
            if elapsed is not None and 0 <= elapsed < poll_seconds * 1000:
                return
            client.fetch(path, headers={"Accept": "application/json"})
            last_poll = now
            fetching = True
        elif elapsed < 0 or elapsed >= 8000:
            # The firmware timeout only covers inactivity between reads.
            raise OSError("Sample expired")
        state = client.update()
        if state == fetch.AsyncFetch.FETCHING:
            return
        if state != fetch.AsyncFetch.DONE:
            raise ValueError("Incomplete response")
        accept_feed(client.to_json())
    except (OSError, ValueError, TypeError, IndexError, fetch.HTTPException) as error:
        client.reset()
        last_poll = time.ticks_ms()
        if next_random is None:
            print("Luminous Tide using random motion:", type(error).__name__)
        random_motion()
    fetching = False


def hatch(parent, power):
    if len(colony) >= MAX_JELLIES:
        oldest = 3
        for i in range(4, len(colony)):
            if colony[i].age > colony[oldest].age:
                oldest = i
        retire(oldest)
    young = Jelly(
        parent.kind,
        parent.x,
        parent.y,
        rnd(3.3, 5.8) * min(1.23, power),
        rnd(-0.67, 0.67),
    )
    young.life += (tide_level - NORMAL_TIDE) * 3
    young.heat = 1
    young.vy = -9
    young.depth = rnd(19, 88)
    colony.append(young)


def retire(i):
    old = colony.pop(i)
    spray(old.x, old.y, old.kind, 12, 12)


@micropython.viper
def push_water(
    fx: ptr32, fy: ptr32, wake: ptr8, x: int, y: int, radius: int, power: int
):
    # The pressure band travels through the same grid as the tentacles and dust.
    # The difference in squared radii approximates distance to the crest.
    width = 24 * radius
    for row in range(17):
        dy = (row << 3) - y
        for col in range(17):
            dx = (col << 3) - x
            diff = dx * dx + dy * dy - radius * radius
            if diff < 0:
                diff = -diff
            i = row * 17 + col
            wake[i] = (wake[i] * 3) >> 2
            if diff < width:
                force = ((width - diff) * power) // width
                if (force >> 2) > wake[i]:
                    wake[i] = force >> 2
                vx = fx[i] + (dx * force) // (radius + 6)
                vy = fy[i] + (dy * force) // (radius + 6)
                if vx < 0:
                    vx = 0
                if vy < 0:
                    vy = 0
                if vx > 4095:
                    vx = 4095
                if vy > 4095:
                    vy = 4095
                fx[i] = vx
                fy[i] = vy


@micropython.viper
def crest(pixels: ptr32, ink: ptr32, wave: ptr32, x: int, y: int, r: int, age: int):
    # Broken, bending filaments of light. Before release the strands spiral in.
    for i in range(256):
        angle = i * 4
        ripple = wave[(angle * 5 - age * 16) & 1023] - 256
        ripple += (wave[(angle * 11 + age * 22) & 1023] - 256) >> 1
        dist = r + ((ripple * (r + 24)) >> 13)
        flicker = wave[(angle * 7 + age * 27) & 1023]
        if age < 0:
            if i & 7:
                continue
            angle += age * 14
            dist += (flicker * -age) >> 9
            shade = 61 + age * 2
        else:
            shade = 47 + (flicker >> 5) - age
        dx = wave[(angle + 256) & 1023] - 256
        dy = wave[angle & 1023] - 256
        for strand in range(3):
            level = shade - strand * 13
            if level < 13:
                break
            px = x + ((dx * dist + 128) >> 8)
            py = y + ((dy * dist + 128) >> 8)
            if px >= 0 and px < 128 and py >= 0 and py < 128:
                pixels[(py << 7) + px] = ink[level]
            dist -= 1 + (flicker >> 8)


class Surge:
    """One bell gathers light and releases a pulse through the colony."""

    def __init__(self, parent, total):
        self.parent = parent
        self.release = frame + 14
        self.power = min(total, 6)
        self.touched = [parent]
        self.x, self.y = round(parent.x), round(parent.y)
        self.radius = 0
        parent.beat = self.release + 18

    def advance(self):
        age = frame - self.release
        parent = self.parent
        if age <= 0:
            self.x, self.y = round(parent.x), round(parent.y)
            parent.heat = (age + 15) * 0.16
            parent.pulse = (age + 14) / 14
        if age < 0:
            self.radius = round(parent.r * 0.6) - age * 2
            return
        if age == 0:
            parent.vx += math.sin(parent.tilt) * 19
            parent.vy -= math.cos(parent.tilt) * 19
            current(self.x, self.y, 0.8)
            spray(self.x, self.y, parent.kind, 38, 36, -1)

        self.radius = 6 + 4 * age
        if frame % 2 == 0:
            push_water(
                FIELD_X,
                FIELD_Y,
                WAKE,
                self.x,
                self.y,
                self.radius,
                550 + 44 * self.power,
            )
        for animal in colony:
            if animal in self.touched:
                continue
            dx, dy = animal.x - self.x, animal.y - self.y
            distance = math.sqrt(dx * dx + dy * dy)
            if distance <= self.radius + animal.r * 0.6:
                self.touched.append(animal)
                force = (36 + self.power * 2) / (
                    (1 + distance * 0.014) * (distance + 1)
                )
                animal.vx += dx * force
                animal.vy += dy * force
                animal.pulse = 1.2
                animal.heat = 2.4
                animal.beat = frame + 14

    def draw(self, pixels):
        age = frame - self.release
        ink = INK[self.parent.kind]
        if -8 <= age < 9:
            glow(pixels, self.x, self.y, 22, ink[36] & 0xFFFFFF, (9 - abs(age)) * 20)
        crest(pixels, ink, SIN, self.x, self.y, self.radius, age)


surge = None


def feed(kind, phase, total):
    global surge
    j = colony[kind]
    power = min(1.63, 0.48 + total / 27)
    if phase == 0:
        x = clamp(j.x + rnd(-44, 44), 8, 120)
        y = clamp(j.y + rnd(-12, 40), 12, 104)
        spray(x, y, kind, min(total, 18), 12, 1)
        j.depth = y
    elif phase == 1:
        current(j.x + rnd(-29, 29), j.y + rnd(4, 23), power)
        j.turn_at = j.beat = frame
        j.heat = 0.8
    elif phase == 2:
        j.charge += total
        j.heat = 1
        j.beat = frame
        spray(j.x, j.y + j.r * 0.5, kind, round(12 * power), 18 + power * 10)
        if j.charge >= 12 or getrandbits(8) < tide_level * 8 // 5:
            hatch(j, 0.93 + power * 0.24)
            j.charge = 0
    elif surge is None:
        surge = Surge(j, total)
    else:
        # Closely spaced pulses reinforce one wave so the scene stays readable.
        surge.power = min(6, surge.power + total)


def advance():
    global surge, next_random, tide, tide_level
    tide += (tide_target - tide) * 0.032
    if round(tide) != tide_level:
        tide_level = round(tide)
        tint_water(WATER, BASE_WATER, tide_level)
    if surge is not None and frame - surge.release >= WAVE_FRAMES:
        surge = None
        WAKE[:] = bytes(len(WAKE))
    if next_random is not None and frame >= next_random:
        batch()
        next_random = frame + 200
    if next_random is None and count_feed is not None and frame % 5 == 0:
        count_feed.play()
    while events and events[-1][0] <= frame:
        _, kind, phase, total = events.pop()
        feed(kind, phase, total)
    if frame % 2 == 0:
        currents(FIELD_X, FIELD_Y, SIN, VORTEX, frame)
    if surge is not None:
        surge.advance()
    for i in range(len(colony) - 1, -1, -1):
        j = colony[i]
        j.swim(i)
        if j.age > j.life and not j.adult:
            retire(i)
        elif j.adult:
            PARENTS[2 * i] = round(j.x * 256)
            PARENTS[2 * i + 1] = round(j.y * 256)


def render(pixels):
    ocean(pixels, REEF, WATER, RAYS, SIN, frame)
    if tide_level > 80:
        ribbons(pixels, REEF, SIN, FIELD_Y, DUST, frame, tide_level - 80)
    habitat(pixels, DUST, SIN, FIELD_X, FIELD_Y, WAKE, frame)
    if surge is not None:
        surge.draw(pixels)
    for i in range(len(colony) - 1, -1, -1):
        colony[i].draw(pixels)
    plankton(pixels, PARTICLES, PARENTS, PARTICLE_INK, FIELD_X, FIELD_Y, frame)
    grass(pixels, SIN, WAKE, frame)


DIGITS = (
    0x7B6F,
    0x2492,
    0x73E7,
    0x73CF,
    0x5BC9,
    0x79CF,
    0x79EF,
    0x7249,
    0x7BEF,
    0x7BCF,
)


@micropython.viper
def digit(pixels: ptr32, x: int, bits: int):
    for i in range(15):
        at = (121 + i // 3) * 128 + x + i % 3
        if bits & (1 << (14 - i)):
            pixels[at] = -1
        else:
            pixels[at] = OPAQUE


last_ms = None
last_surface = None
credit = 0
fps_count = 0
fps_ms = 0
fps = 0
current(72, 63, 0.94)
spray(69, 63, 0, 18, 20)


def update():
    global last_ms, last_surface, credit, frame, fps_count, fps_ms, fps
    now = time.ticks_ms()
    elapsed = 0 if last_ms is None else time.ticks_diff(now, last_ms)
    last_ms = now
    if last_surface != id(screen) or elapsed > 500 or elapsed < 0:
        # On rotation, the firmware clears and rebinds the global screen.
        last_surface = id(screen)
        credit = 0
        fps_count = fps_ms = 0
    else:
        credit += elapsed
        fps_ms += elapsed
        if credit < FRAME_MS:
            return
        credit = min(credit - FRAME_MS, FRAME_MS - 1)
        fps_count += 1
        if fps_ms >= 1000:
            fps = min(99, (1000 * fps_count + fps_ms // 2) // fps_ms)
            fps_ms = fps_count = 0
    if client is not None:
        poll(now)
    advance()
    pixels = memoryview(screen)
    render(pixels)
    if show_fps:
        digit(pixels, 3, DIGITS[fps // 10])
        digit(pixels, 7, DIGITS[fps % 10])
    frame += 1
