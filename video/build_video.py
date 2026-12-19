#!/usr/bin/env python3
"""WinTune animated explainer — PIL frames piped to ffmpeg.
Re-render: python3 build_video.py   (expects narration.mp3 beside it)
"""
import math, os, re, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1920, 1080, 30
BG = (10, 14, 20); PANEL = (18, 26, 37); PANEL2 = (24, 35, 49)
ACCENT = (34, 211, 238); RED = (248, 113, 113); AMBER = (251, 191, 36)
GREEN = (52, 211, 153); TEXT = (235, 242, 248); MUTED = (148, 163, 184)
LINE = (45, 62, 82)

SCENES = [
 "Your Windows PC didn't start slow. It got slow, one startup app and one background updater at a time. And most tools promising to fix it? They make it worse.",
 "The cheap debloater deletes first and asks questions never. Rip out apps, flip undocumented registry switches, disable security, flash a fake speed number. Then updates break, features vanish, and there's no undo.",
 "WinTune does the opposite. Measure first. Decide with evidence. Apply every change with a journal and a verified undo. Then keep watching for drift. If a tweak can't prove it helped, it doesn't stay.",
 "Your ideal setup is written down as code: one config describing how your machine should be. WinTune shows the exact plan before touching anything. Reinstall Windows, run one command, and you're back to known-good. That's dotfiles thinking, brought to Windows.",
 "Instead of promises, WinTune sets performance budgets: boot time, idle memory, startup apps, network jitter. When a budget breaks, it doesn't just warn you. It points at the culprit.",
 "For gamers, it measures what decides matches: latency, jitter, and bufferbloat, the hidden lag when your connection chokes under load. No placebo registry hacks. No magic TCP optimizers. Just evidence.",
 "The result is a PC that's faster because it's measured, stable because nothing essential is gutted, and safe because Defender and Windows Update stay untouched. Every change explained, logged, and reversible.",
 "And this is just the start. On the roadmap: a full declarative engine, shareable community profiles, a live health dashboard, one-click health reports, and opt-in benchmark sharing, so tweaks are proven, not claimed.",
 "WinTune. Not a debloater. A Windows install so clean, transparent and reproducible that people start comparing it to Linux. Measure. Decide. Undo anything.",
]
TITLES = ["It got slow", "The cheap debloater way", "The WinTune way",
          "Desired state as code", "Performance budgets", "Built for match day",
          "Why it works", "Future scope", ""]

def font(size, bold=False, mono=False, medium=False):
    if mono: p = "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf"
    elif bold: p = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
    elif medium: p = "/usr/share/fonts/truetype/noto/NotoSans-Medium.ttf"
    else: p = "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"
    return ImageFont.truetype(p, size)

def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def eo(x): x = clamp(x); return 1 - (1 - x) ** 3
def eio(x): x = clamp(x); return x * x * (3 - 2 * x)
def lerp(a, b, x): return a + (b - a) * x
def blend(c1, c2, x): return tuple(int(lerp(a, b, clamp(x))) for a, b in zip(c1, c2))
def phase(t, start, dur): return clamp((t - start) / dur)

def text(d, xy, s, f, fill=TEXT, anchor="la", alpha=1.0):
    if alpha < 1: fill = blend(BG, fill, alpha)
    d.text(xy, s, font=f, fill=fill, anchor=anchor)

def wrap(d, s, f, maxw):
    words, lines, cur = s.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=f) <= maxw: cur = trial
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

def rr(d, box, r, fill=None, outline=None, width=1):
    if box[2]-box[0] < 3 or box[3]-box[1] < 3: return
    r = max(0, min(r, (box[2]-box[0])/2 - 1, (box[3]-box[1])/2 - 1))
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)

def check(d, cx, cy, s, color=GREEN, alpha=1.0):
    c = blend(BG, color, alpha)
    d.line([(cx - s, cy), (cx - s * .3, cy + s * .8), (cx + s, cy - s * .8)], fill=c, width=max(3, int(s * .35)), joint="curve")

def cross(d, cx, cy, s, color=RED, alpha=1.0):
    c = blend(BG, color, alpha)
    d.line([(cx - s, cy - s), (cx + s, cy + s)], fill=c, width=max(3, int(s * .4)))
    d.line([(cx - s, cy + s), (cx + s, cy - s)], fill=c, width=max(3, int(s * .4)))

def warn(d, cx, cy, s, alpha=1.0):
    c = blend(BG, AMBER, alpha)
    d.polygon([(cx, cy - s), (cx - s, cy + s * .8), (cx + s, cy + s * .8)], outline=c, width=4)
    d.line([(cx, cy - s * .35), (cx, cy + s * .25)], fill=c, width=5)
    d.ellipse([cx - 3, cy + s * .45, cx + 3, cy + s * .45 + 6], fill=c)

def heading(d, title, t, kicker=None):
    a = eo(phase(t, 0, .6)); y = lerp(96, 78, a)
    if kicker:
        text(d, (140, y), kicker.upper(), font(26, bold=True), ACCENT, alpha=a); y += 44
    text(d, (140, y), title, font(64, bold=True), TEXT, alpha=a)
    w = 120 * eo(phase(t, .25, .7))
    rr(d, [142, y + 88, 142 + max(w, 8), y + 96], 4, fill=ACCENT)

# ---------------- scenes (t = seconds into scene, dur = scene length) ----------------

def s1(d, t, dur):
    heading(d, "Your PC didn't start slow.", t, "The problem")
    text(d, (140, 252), "It got slow — one startup app at a time.", font(36), MUTED, alpha=eo(phase(t, .5, .6)))
    labels = ["Fresh install", "Month 2", "Month 4", "Month 6"]
    vals = [18, 34, 52, 74]  # illustrative boot seconds
    base, x0, bw, gap = 800, 220, 240, 130
    d.line([(160, base), (1760, base)], fill=LINE, width=3)
    for i, (lab, v) in enumerate(zip(labels, vals)):
        p = eo(phase(t, .8 + i * (dur - 2.2) / 4, 1.0))
        h = v * 5.2 * p; x = x0 + i * (bw + gap)
        col = blend(ACCENT, RED, i / 3)
        rr(d, [x, base - h, x + bw, base], 14, fill=blend(BG, col, .9))
        text(d, (x + bw / 2, base - h - 58), f"{int(v * p)}s", font(44, bold=True), col, anchor="ma", alpha=p)
        text(d, (x + bw / 2, base + 22), lab, font(30), MUTED, anchor="ma", alpha=eo(phase(t, .8 + i * .4, .5)))
    text(d, (140, 318), "boot time (illustrative)", font(26), MUTED, alpha=eo(phase(t, 1.2, .6)))
    a = eo(phase(t, dur - 2.4, .7))
    if a > 0:
        rr(d, [980, 240, 1780, 322], 18, fill=blend(BG, PANEL2, a), outline=blend(BG, RED, a), width=2)
        text(d, (1380, 258), "Most “optimizers” make it worse.", font(38, bold=True), RED, anchor="ma", alpha=a)

def s2(d, t, dur):
    heading(d, "The cheap debloater way", t, "Delete first. Ask never.")
    # fake optimizer window
    a = eo(phase(t, .4, .7)); x = lerp(-700, 140, a)
    rr(d, [x, 300, x + 720, 800], 22, fill=PANEL, outline=LINE, width=2)
    for i, c in enumerate([RED, AMBER, GREEN]):
        d.ellipse([x + 34 + i * 42, 332, x + 58 + i * 42, 356], fill=c)
    text(d, (x + 360, 392), "TURBO OPTIMIZER PRO", font(34, bold=True), TEXT, anchor="ma")
    text(d, (x + 360, 452), "+312% FASTER!!", font(58, bold=True), AMBER, anchor="ma", alpha=.82 + .18 * math.sin(t * 6))
    text(d, (x + 360, 528), "(number invented, obviously)", font(26), MUTED, anchor="ma")
    pulse = 1 + .04 * math.sin(t * 5)
    bw, bh = 420 * pulse, 96 * pulse
    rr(d, [x + 360 - bw / 2, 660 - bh / 2, x + 360 + bw / 2, 660 + bh / 2], 48, fill=RED)
    text(d, (x + 360, 634), "BOOST NOW", font(44, bold=True), (255, 255, 255), anchor="ma")
    items = [("Apps ripped out blindly", RED), ("Undocumented registry hacks", RED),
             ("Security disabled", RED), ("Windows Update broken", AMBER),
             ("Features quietly vanish", AMBER), ("Undo button: doesn't exist", RED)]
    for i, (lab, col) in enumerate(items):
        p = eo(phase(t, 1.0 + i * (dur - 2.6) / len(items), .55))
        if p <= 0: continue
        y = 322 + i * 82; xx = lerp(1050, 960, p)
        cross(d, xx, y + 20, 15, col, p)
        text(d, (xx + 44, y), lab, font(36, medium=True), TEXT, alpha=p)

def s3(d, t, dur):
    heading(d, "The WinTune way", t, "Measure. Decide. Apply. Watch.")
    steps = [("MEASURE", "boot, memory,\nnetwork, idle"),
             ("DECIDE", "evidence ranks\nthe fixes"),
             ("APPLY + UNDO", "journal first,\nverified rollback"),
             ("WATCH DRIFT", "catch regressions\nand culprits")]
    y = 500; xs = [300, 720, 1140, 1560]
    d.line([(xs[0], y), (xs[-1], y)], fill=LINE, width=5)
    prog = clamp((t - .8) / max(dur - 2.4, 1))
    d.line([(xs[0], y), (lerp(xs[0], xs[-1], prog), y)], fill=ACCENT, width=5)
    for i, (name, sub) in enumerate(steps):
        p = eo(phase(t, .8 + i * (dur - 2.4) / 4, .6))
        active = clamp(1 - abs(prog * 3 - i)) if t > .8 else 0
        r = lerp(46, 62, max(p * .4, active)) * (0.6 + .4 * p)
        col = blend(PANEL2, ACCENT, max(active, p * .35))
        d.ellipse([xs[i] - r, y - r, xs[i] + r, y + r], fill=col, outline=ACCENT, width=3)
        text(d, (xs[i], y - 24), str(i + 1), font(46, bold=True), BG if active > .5 else TEXT, anchor="ma", alpha=p)
        text(d, (xs[i], y + 96), name, font(34, bold=True), TEXT, anchor="ma", alpha=p)
        for j, ln in enumerate(sub.split("\n")):
            text(d, (xs[i], y + 148 + j * 38), ln, font(29), MUTED, anchor="ma", alpha=p)
    a = eo(phase(t, dur - 2.6, .7))
    text(d, (960, 800), "If a tweak can't prove it helped, it doesn't stay.", font(38, bold=True), ACCENT, anchor="ma", alpha=a)

def s4(d, t, dur):
    heading(d, "Desired state, written as code", t, "Dotfiles thinking for Windows")
    a = eo(phase(t, .4, .7))
    rr(d, [140, 300, 1020, 820], 20, fill=(13, 19, 27), outline=LINE, width=2)
    for i, c in enumerate([RED, AMBER, GREEN]):
        d.ellipse([172 + i * 40, 330, 194 + i * 40, 352], fill=c)
    text(d, (320, 326), "wintune.json  —  plan before apply", font(27, mono=True), MUTED)
    lines = [("$ wintune plan", ACCENT),
             ("  ~ startup: ChatApp      delay", TEXT),
             ("  ~ power plan            balanced", TEXT),
             ("  ~ dns                   1.1.1.1", TEXT),
             ("  x defender.disable      REFUSED", RED),
             ("  3 changes planned. 0 applied yet.", GREEN),
             ("$ wintune apply --journal", ACCENT),
             ("  applied. undo verified.", GREEN)]
    total_chars = sum(len(l) for l, _ in lines)
    shown = int(total_chars * clamp((t - .9) / max(dur - 3.2, 1)))
    y = 392
    for ln, col in lines:
        if shown <= 0: break
        text(d, (190, y), ln[:shown], font(31, mono=True), col)
        shown -= len(ln); y += 52
    if int(t * 2) % 2 == 0:
        d.rectangle([190, min(y + 4, 772), 208, min(y + 38, 806)], fill=ACCENT)
    cards = [("Fresh Windows install", "clean slate"), ("One bootstrap command", "config + apps + settings"),
             ("Known-good, again", "reproducible, every time")]
    for i, (h1, h2) in enumerate(cards):
        p = eo(phase(t, 1.2 + i * (dur - 3) / 3, .6))
        if p <= 0: continue
        y = 316 + i * 172; x = lerp(1180, 1100, p)
        rr(d, [x, y, 1780, y + 140], 18, fill=blend(BG, PANEL, p), outline=blend(BG, LINE, p), width=2)
        if i == 2: check(d, x + 58, y + 70, 22, GREEN, p)
        else: text(d, (x + 58, y + 42), str(i + 1), font(42, bold=True), ACCENT, anchor="ma", alpha=p)
        text(d, (x + 116, y + 30), h1, font(35, bold=True), TEXT, alpha=p)
        text(d, (x + 116, y + 80), h2, font(29), MUTED, alpha=p)
        if i < 2:
            d.line([(x + 58, y + 146), (x + 58, y + 168)], fill=ACCENT, width=4)

def s5(d, t, dur):
    heading(d, "Performance budgets, not promises", t, "SLOs for your PC")
    rows = [("Boot time (p95)", "≤ 70 s", .62, ACCENT, "within budget"),
            ("Idle RAM", "≤ 7 GB / 16 GB", .55, ACCENT, "within budget"),
            ("Startup entries", "≤ 8 enabled", .8, AMBER, "close"),
            ("Game jitter (evening)", "≤ 5 ms", 1.0, RED, "BREACH")]
    for i, (name, slo, frac, col, tag) in enumerate(rows):
        p = eo(phase(t, .7 + i * .55, 1.1))
        y = 330 + i * 118
        text(d, (140, y), name, font(36, medium=True), TEXT, alpha=eo(phase(t, .5 + i * .55, .5)))
        text(d, (1780, y), slo, font(32, mono=True), MUTED, anchor="ra", alpha=eo(phase(t, .5 + i * .55, .5)))
        rr(d, [140, y + 54, 1780, y + 88], 17, fill=PANEL)
        w = 1640 * frac * p
        if w > 34: rr(d, [140, y + 54, 140 + w, y + 88], 17, fill=col)
        if i == 3 and p > .85:
            a = eo(phase(t, 3.4, .6))
            rr(d, [1150, y - 6, 1780, y + 46], 12, fill=blend(BG, (58, 26, 30), a), outline=blend(BG, RED, a), width=2)
            text(d, (1465, y + 2), "culprit: background updater", font(29, bold=True), RED, anchor="ma", alpha=a)
    a = eo(phase(t, dur - 2.2, .7))
    text(d, (960, 826), "Budgets move, or the claim doesn't count.  (targets illustrative)", font(33), MUTED, anchor="ma", alpha=a)

def s6(d, t, dur):
    heading(d, "Built for match day", t, "CS2 / Valorant network evidence")
    # chart panel
    rr(d, [140, 300, 1240, 790], 20, fill=PANEL, outline=LINE, width=2)
    text(d, (190, 330), "latency under load (illustrative)", font(28), MUTED)
    gx0, gy0, gx1, gy1 = 210, 410, 1170, 700
    for gy in range(gy0, gy1 + 1, 72):
        d.line([(gx0, gy), (gx1, gy)], fill=LINE, width=1)
    n = 90
    def series(spiky, upto):
        pts = []
        for i in range(int(n * upto) + 1):
            x = lerp(gx0, gx1, i / n)
            if spiky:
                v = .72 + .18 * math.sin(i * .55) + (.55 if i % 17 in (3, 4) else 0) + .1 * math.sin(i * 1.7)
            else:
                v = .16 + .035 * math.sin(i * .5)
            pts.append((x, gy1 - clamp(v, 0, 1.15) * (gy1 - gy0) / 1.15))
        return pts
    p1 = clamp(phase(t, .8, dur * .38))
    if p1 > 0: d.line(series(True, p1), fill=RED, width=5, joint="curve")
    p2 = clamp(phase(t, dur * .48, dur * .38))
    if p2 > 0: d.line(series(False, p2), fill=ACCENT, width=5, joint="curve")
    text(d, (gx0, gy1 + 22), "bufferbloat spikes", font(29, bold=True), RED, alpha=eo(phase(t, 1.4, .6)))
    text(d, (gx1, gy1 + 22), "after SQM + evidence-based fixes", font(29, bold=True), ACCENT, anchor="ra", alpha=eo(phase(t, dur * .62, .6)))
    items = [("Latency", "median + p95"), ("Jitter", "what your aim feels"),
             ("Bufferbloat", "lag under load"), ("Loss", "counted, not guessed")]
    for i, (h1, h2) in enumerate(items):
        p = eo(phase(t, .9 + i * .7, .55))
        if p <= 0: continue
        y = 316 + i * 122; x = lerp(1400, 1320, p)
        rr(d, [x, y, 1780, y + 102], 16, fill=blend(BG, PANEL, p), outline=blend(BG, LINE, p), width=2)
        text(d, (x + 34, y + 16), h1, font(34, bold=True), TEXT, alpha=p)
        text(d, (x + 34, y + 58), h2, font(27), MUTED, alpha=p)
    a = eo(phase(t, dur - 2.4, .7))
    if a > 0:
        for i, myth in enumerate(["Nagle registry hacks", "TCP “optimizers”"]):
            x = 430 + i * 760
            text(d, (x, 828), myth, font(33, medium=True), MUTED, anchor="ma", alpha=a)
            w = d.textlength(myth, font=font(33, medium=True))
            d.line([(x - w / 2 - 8, 848), (x + w / 2 + 8, 848)], fill=blend(BG, RED, a), width=5)

def s7(d, t, dur):
    heading(d, "Why it works", t, "Debloater vs WinTune")
    rows = [("Deletes blindly", "Measures first"),
            ("Registry folklore", "Documented settings only"),
            ("Disables security", "Defender + Update untouched"),
            ("Fake speed numbers", "Budgets + A/B proof"),
            ("No way back", "Journal + verified undo")]
    # header
    a = eo(phase(t, .5, .6))
    rr(d, [140, 300, 920, 376], 16, fill=blend(BG, (58, 26, 30), a))
    rr(d, [960, 300, 1780, 376], 16, fill=blend(BG, (16, 52, 58), a))
    text(d, (530, 318), "CHEAP DEBLOATER", font(34, bold=True), RED, anchor="ma", alpha=a)
    text(d, (1370, 318), "WINTUNE", font(34, bold=True), ACCENT, anchor="ma", alpha=a)
    for i, (bad, good) in enumerate(rows):
        p = eo(phase(t, 1.0 + i * (dur - 2.6) / len(rows), .55))
        if p <= 0: continue
        y = 404 + i * 92
        rr(d, [140, y, 920, y + 76], 14, fill=blend(BG, PANEL, p))
        rr(d, [960, y, 1780, y + 76], 14, fill=blend(BG, PANEL, p))
        cross(d, 196, y + 38, 14, RED, p)
        check(d, 1016, y + 38, 15, GREEN, p)
        text(d, (240, y + 18), bad, font(33), MUTED, alpha=p)
        text(d, (1064, y + 18), good, font(33, medium=True), TEXT, alpha=p)

def s8(d, t, dur):
    heading(d, "Future scope", t, "Roadmap — ideas, labelled as such")
    items = [("Declarative engine", "one safe mutation path"),
             ("Community profiles", "shareable, diffable bundles"),
             ("Live dashboard", "budgets + drift at a glance"),
             ("Health reports", "one click, redacted, local"),
             ("Benchmark sharing", "opt-in, proven across machines")]
    y = 560; xs = [300, 640, 980, 1320, 1640]
    d.line([(xs[0], y), (xs[-1], y)], fill=LINE, width=5)
    prog = clamp((t - .8) / max(dur - 2.6, 1))
    d.line([(xs[0], y), (lerp(xs[0], xs[-1], prog), y)], fill=ACCENT, width=5)
    for i, (h1, h2) in enumerate(items):
        p = eo(phase(t, .8 + i * (dur - 2.6) / 5, .6))
        r = 30 * (0.5 + .5 * p) + (8 if prog * 4 >= i else 0)
        d.ellipse([xs[i] - r, y - r, xs[i] + r, y + r], fill=blend(PANEL2, ACCENT, p * .8), outline=ACCENT, width=3)
        up = i % 2 == 0
        ty = y - 190 if up else y + 80
        d.line([(xs[i], y - r - 46 if up else y + r + 6), (xs[i], y - r - 6 if up else y + r + 46)], fill=blend(BG, LINE, p), width=3)
        for j, ln in enumerate(wrap(d, h1, font(33, bold=True), 300)):
            text(d, (xs[i], ty + j * 40), ln, font(33, bold=True), TEXT, anchor="ma", alpha=p)
        for j, ln in enumerate(wrap(d, h2, font(26), 300)):
            text(d, (xs[i], ty + 86 + j * 34), ln, font(26), MUTED, anchor="ma", alpha=p)

def s9(d, t, dur):
    a = eo(phase(t, .2, 1.0))
    # logo mark: three tuning bars
    cx, cy = 960, 300
    for i, h in enumerate([70, 120, 92]):
        hh = h * eo(phase(t, .3 + i * .25, .8))
        x = cx - 90 + i * 72
        rr(d, [x, cy - hh / 2, x + 40, cy + hh / 2], 20, fill=blend(BG, ACCENT, a))
    text(d, (960, 420), "WinTune", font(150, bold=True), TEXT, anchor="ma", alpha=a)
    text(d, (960, 610), "Not a debloater.", font(52, bold=True), ACCENT, anchor="ma", alpha=eo(phase(t, 1.2, .8)))
    lines = wrap(d, "A Windows install so clean, transparent and reproducible, people start comparing it to Linux.",
                 font(38), 1300)
    for j, ln in enumerate(lines):
        text(d, (960, 700 + j * 52), ln, font(38), MUTED, anchor="ma", alpha=eo(phase(t, 1.8, .8)))
    words = ["Measure.", "Decide.", "Undo anything."]
    for i, w in enumerate(words):
        p = eo(phase(t, dur - 3.4 + i * .8, .5))
        text(d, (560 + i * 400, 830), w, font(40, bold=True), TEXT, anchor="ma", alpha=p)

DRAW = [s1, s2, s3, s4, s5, s6, s7, s8, s9]

def captions_for(scene_text):
    parts = re.split(r'(?<=[.?!])\s+', scene_text)
    chunks = []
    for p in parts:
        while len(p) > 95:
            cut = p.rfind(',', 0, 95)
            if cut < 40: cut = p.rfind(' ', 0, 95)
            chunks.append(p[:cut + 1].strip()); p = p[cut + 1:].strip()
        if p: chunks.append(p)
    return [(c, len(c.split())) for c in chunks]

def render_frame(gt, bounds, total):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # subtle dot grid, slow drift
    off = int(gt * 6) % 72
    for gx in range(-72 + off, W, 72):
        for gy in range(60, 920, 72):
            d.ellipse([gx, gy, gx + 3, gy + 3], fill=(22, 32, 45))
    # find scene
    idx = 0
    for i, (a, b) in enumerate(bounds):
        if a <= gt < b: idx = i; break
    else:
        idx = len(bounds) - 1
    a, b = bounds[idx]; t, dur = gt - a, b - a
    # crossfade: draw previous scene fading at scene start
    DRAW[idx](d, t, dur)
    # wordmark + scene number
    if idx < 8:
        text(d, (1780, 44), "WinTune", font(30, bold=True), MUTED, anchor="ra")
        d.ellipse([1632, 52, 1648, 68], fill=ACCENT)
    # progress bar
    d.rectangle([0, 908, W, 914], fill=PANEL2)
    d.rectangle([0, 908, W * clamp(gt / total), 914], fill=ACCENT)
    # caption band
    d.rectangle([0, 914, W, H], fill=(7, 10, 15))
    caps = captions_for(SCENES[idx])
    tw = sum(w for _, w in caps); acc = 0; cap = caps[-1][0]
    for txt, w in caps:
        if t / dur <= (acc + w) / tw: cap = txt; break
        acc += w
    lines = wrap(d, cap, font(42, bold=True), 1560)[:2]
    y = 914 + (166 - len(lines) * 54) / 2
    for ln in lines:
        text(d, (960, y), ln, font(42, bold=True), TEXT, anchor="ma"); y += 54
    return img

def make_music(path, seconds):
    sr = 44100; n = int(sr * seconds); tt = np.arange(n) / sr
    chords = [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63],
              [196.0, 246.94, 293.66], [164.81, 220.0, 261.63]]  # Am F G Am-ish pad
    out = np.zeros(n); bar = 4.0
    for i in range(int(seconds / bar) + 1):
        chord = chords[i % len(chords)]
        seg = slice(int(i * bar * sr), min(n, int((i + 1) * bar * sr)))
        st = tt[seg] - i * bar
        env = np.minimum(1, st / 1.2) * np.minimum(1, np.maximum(0, (bar - st) / 1.2))
        wave_ = sum(np.sin(2 * np.pi * f * st) + .35 * np.sin(2 * np.pi * f * 2 * st) for f in chord)
        bass = .6 * np.sin(2 * np.pi * chord[0] / 2 * st)
        out[seg] += (wave_ / 3 + bass) * env
    out *= 0.055
    fade = int(sr * 2.5)
    out[:fade] *= np.linspace(0, 1, fade); out[-fade:] *= np.linspace(1, 0, fade)
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

def main():
    narr = os.path.join(HERE, "narration.mp3")
    dur = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", narr]))
    tempo = 1.08; speech = dur / tempo; lead, tail = 0.4, 1.4
    total = lead + speech + tail
    words = [len(s.split()) for s in SCENES]; tw = sum(words)
    bounds, cur = [], lead
    for w in words:
        seg = speech * w / tw; bounds.append((cur, cur + seg)); cur += seg
    bounds[0] = (0.0, bounds[0][1]); bounds[-1] = (bounds[-1][0], total)
    print("total", round(total, 1), "bounds", [(round(a,1), round(b,1)) for a, b in bounds])
    music = os.path.join(HERE, "music.wav"); make_music(music, total)
    out = os.path.join(HERE, "wintune-explainer.mp4")
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-i", narr, "-i", music,
           "-filter_complex",
           f"[1:a]atempo={tempo},adelay={int(lead*1000)}|{int(lead*1000)},apad=whole_dur={total:.3f}[voice];"
           f"[2:a]volume=0.9[music];[voice][music]amix=inputs=2:duration=first:normalize=0,"
           f"loudnorm=I=-16:TP=-1.5:LRA=11[aout]",
           "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-crf", "19", "-preset", "medium", "-c:a", "aac", "-b:a", "160k",
           "-t", f"{total:.3f}", "-movflags", "+faststart", out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    frames = int(total * FPS)
    poster_t = bounds[8][0] + 3.2
    for f in range(frames):
        gt = f / FPS
        img = render_frame(gt, bounds, total)
        if abs(gt - poster_t) < 1 / FPS:
            poster = Image.new("RGB", (W, H), BG)
            pd = ImageDraw.Draw(poster)
            for gx in range(0, W, 72):
                for gy in range(60, H, 72):
                    pd.ellipse([gx, gy, gx + 3, gy + 3], fill=(22, 32, 45))
            s9(pd, 4.0, 11.0)
            poster.save(os.path.join(HERE, "poster.png"))
        try:
            proc.stdin.write(img.tobytes())
        except BrokenPipeError:
            break
        if f % 300 == 0: print(f"frame {f}/{frames}", flush=True)
    proc.stdin.close(); err = proc.stderr.read().decode()[-3000:]
    proc.wait()
    print(err)
    if proc.returncode != 0: sys.exit(proc.returncode)
    print("done", out)

if __name__ == "__main__":
    main()
