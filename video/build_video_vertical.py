#!/usr/bin/env python3
"""WinTune vertical explainer (9:16 Reels/Shorts) — PIL frames piped to ffmpeg.
Re-render: python3 build_video_vertical.py  (expects narration-vertical.mp3 beside it)
Layout: content 210..1300, captions ~1330..1600, bottom 15% + top 10% kept clear for platform UI.
"""
import math, os, re, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1080, 1920, 30
BG = (10, 14, 20); PANEL = (18, 26, 37); PANEL2 = (24, 35, 49)
ACCENT = (34, 211, 238); RED = (248, 113, 113); AMBER = (251, 191, 36)
GREEN = (52, 211, 153); TEXT = (235, 242, 248); MUTED = (148, 163, 184)
LINE = (45, 62, 82)
MX = 80  # side margin

SCENES = [
 "Your Windows PC isn't slow. Your optimizer is lying to you. It got slow one startup app at a time, and the fix shouldn't make it worse.",
 "Cheap debloaters delete first, ask never. Fake boost numbers, registry folklore, security disabled, updates broken. And the undo button? It doesn't exist.",
 "WinTune does the opposite. Measure. Decide with evidence. Apply with a journal and verified undo. Then watch for drift. If a tweak can't prove it helped, it doesn't stay.",
 "Your setup is code. See the exact plan before anything changes. Budgets for boot, memory and jitter, and when one breaks, WinTune names the culprit.",
 "For CS2 and Valorant, it measures latency, jitter and bufferbloat, the hidden lag under load. No placebo hacks. Just evidence.",
 "Faster because it's measured. Stable because nothing essential is gutted. Safe because Defender and Update stay untouched.",
 "On the roadmap: community profiles, a live dashboard, one-click health reports.",
 "WinTune. Not a debloater. Windows so clean people compare it to Linux. Measure. Decide. Undo anything.",
]

def font(size, bold=False, mono=False, medium=False):
    if mono: p = "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf"
    elif bold: p = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
    elif medium: p = "/usr/share/fonts/truetype/noto/NotoSans-Medium.ttf"
    else: p = "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"
    return ImageFont.truetype(p, size)

def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def eo(x): x = clamp(x); return 1 - (1 - x) ** 3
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
    d.line([(cx - s, cy), (cx - s * .3, cy + s * .8), (cx + s, cy - s * .8)],
           fill=c, width=max(4, int(s * .38)), joint="curve")

def cross(d, cx, cy, s, color=RED, alpha=1.0):
    c = blend(BG, color, alpha)
    d.line([(cx - s, cy - s), (cx + s, cy + s)], fill=c, width=max(4, int(s * .42)))
    d.line([(cx - s, cy + s), (cx + s, cy - s)], fill=c, width=max(4, int(s * .42)))

def heading(d, title, t, kicker=None, size=76):
    a = eo(phase(t, 0, .55)); y = lerp(268, 238, a)
    if kicker:
        text(d, (MX, y), kicker.upper(), font(30, bold=True), ACCENT, alpha=a); y += 52
    for ln in wrap(d, title, font(size, bold=True), W - 2 * MX):
        text(d, (MX, y), ln, font(size, bold=True), TEXT, alpha=a); y += int(size * 1.14)
    w = 140 * eo(phase(t, .25, .7))
    rr(d, [MX + 2, y + 14, MX + 2 + max(w, 8), y + 24], 5, fill=ACCENT)
    return y + 50

# ---------------- scenes ----------------

def s1(d, t, dur):
    a = eo(phase(t, 0, .45))
    text(d, (MX, 250), "YOUR PC ISN'T SLOW.", font(84, bold=True), TEXT, alpha=a)
    a2 = eo(phase(t, .45, .45))
    y = lerp(380, 352, a2)
    text(d, (MX, y), "Your optimizer", font(84, bold=True), TEXT, alpha=a2)
    text(d, (MX, y + 100), "is ", font(84, bold=True), TEXT, alpha=a2)
    w_is = d.textlength("is ", font=font(84, bold=True))
    text(d, (MX + w_is, y + 100), "LYING.", font(84, bold=True), RED, alpha=a2)
    text(d, (MX, 600), "boot time creeping up (illustrative)", font(32), MUTED,
         alpha=eo(phase(t, 1.1, .6)))
    labels = ["Fresh", "Month 2", "Month 4", "Month 6"]
    vals = [18, 34, 52, 74]
    base, bw, gap = 1180, 180, 60
    x0 = (W - (4 * bw + 3 * gap)) / 2
    d.line([(MX, base), (W - MX, base)], fill=LINE, width=3)
    for i, (lab, v) in enumerate(zip(labels, vals)):
        p = eo(phase(t, 1.3 + i * (dur - 2.6) / 4, .9))
        h = v * 6.4 * p; x = x0 + i * (bw + gap)
        col = blend(ACCENT, RED, i / 3)
        rr(d, [x, base - h, x + bw, base], 16, fill=blend(BG, col, .92))
        text(d, (x + bw / 2, base - h - 66), f"{int(v * p)}s", font(50, bold=True), col,
             anchor="ma", alpha=p)
        text(d, (x + bw / 2, base + 24), lab, font(32), MUTED, anchor="ma",
             alpha=eo(phase(t, 1.3 + i * .35, .5)))

def s2(d, t, dur):
    y = heading(d, "Cheap debloaters delete first.", t, "Ask questions never", size=72)
    a = eo(phase(t, .35, .65)); wy = lerp(y + 90, y + 30, a)
    rr(d, [MX, wy, W - MX, wy + 452], 26, fill=PANEL, outline=LINE, width=2)
    for i, c in enumerate([RED, AMBER, GREEN]):
        d.ellipse([MX + 38 + i * 48, wy + 38, MX + 66 + i * 48, wy + 66], fill=c)
    text(d, (W / 2, wy + 104), "TURBO OPTIMIZER PRO", font(42, bold=True), TEXT, anchor="ma", alpha=a)
    text(d, (W / 2, wy + 172), "+312% FASTER!!", font(76, bold=True), AMBER, anchor="ma",
         alpha=(.82 + .18 * math.sin(t * 6)) * a)
    text(d, (W / 2, wy + 262), "(number invented, obviously)", font(32), MUTED, anchor="ma", alpha=a)
    pulse = 1 + .035 * math.sin(t * 5)
    bw, bh = 520 * pulse, 104 * pulse
    rr(d, [W/2 - bw/2, wy + 382 - bh/2, W/2 + bw/2, wy + 382 + bh/2], 52, fill=blend(BG, RED, a))
    text(d, (W / 2, wy + 352), "BOOST NOW", font(50, bold=True), (255, 255, 255), anchor="ma", alpha=a)
    items = ["Registry folklore", "Security disabled", "Windows Update broken",
             "Undo button: doesn't exist"]
    for i, lab in enumerate(items):
        p = eo(phase(t, 1.1 + i * (dur - 2.4) / len(items), .5))
        if p <= 0: continue
        iy = wy + 516 + i * 92; xx = lerp(MX + 70, MX + 30, p)
        cross(d, xx, iy + 26, 18, RED, p)
        text(d, (xx + 56, iy), lab, font(44, medium=True),
             RED if i == 3 else TEXT, alpha=p)

def s3(d, t, dur):
    y = heading(d, "WinTune does the opposite.", t, "The loop", size=72)
    steps = [("MEASURE", "boot · memory · network · idle"),
             ("DECIDE", "evidence ranks the fixes"),
             ("APPLY + UNDO", "journal first, verified rollback"),
             ("WATCH DRIFT", "catch regressions + culprits")]
    top = y + 40; row_h = 178
    lx = MX + 52
    d.line([(lx, top + 60), (lx, top + 3 * row_h + 60)], fill=LINE, width=6)
    prog = clamp((t - .7) / max(dur - 2.6, 1))
    d.line([(lx, top + 60), (lx, lerp(top + 60, top + 3 * row_h + 60, prog))],
           fill=ACCENT, width=6)
    for i, (name, sub) in enumerate(steps):
        p = eo(phase(t, .7 + i * (dur - 2.6) / 4, .55))
        cy = top + i * row_h + 60
        active = clamp(1 - abs(prog * 3 - i)) if t > .7 else 0
        r = lerp(44, 56, max(p * .4, active)) * (0.6 + .4 * p)
        col = blend(PANEL2, ACCENT, max(active, p * .35))
        d.ellipse([lx - r, cy - r, lx + r, cy + r], fill=col, outline=ACCENT, width=3)
        text(d, (lx, cy - 28), str(i + 1), font(52, bold=True),
             BG if active > .5 else TEXT, anchor="ma", alpha=p)
        xx = lerp(MX + 190, MX + 150, p)
        text(d, (xx, cy - 52), name, font(52, bold=True), TEXT, alpha=p)
        text(d, (xx, cy + 16), sub, font(36), MUTED, alpha=p)
    a = eo(phase(t, dur - 2.4, .65))
    for j, ln in enumerate(wrap(d, "If a tweak can't prove it helped, it doesn't stay.",
                                font(44, bold=True), W - 2 * MX)):
        text(d, (W / 2, top + 4 * row_h - 6 + j * 56), ln, font(44, bold=True),
             ACCENT, anchor="ma", alpha=a)

def s4(d, t, dur):
    y = heading(d, "Your setup is code.", t, "Plan before apply", size=76)
    a = eo(phase(t, .35, .65))
    ty = y + 26
    rr(d, [MX, ty, W - MX, ty + 430], 24, fill=(13, 19, 27), outline=LINE, width=2)
    for i, c in enumerate([RED, AMBER, GREEN]):
        d.ellipse([MX + 36 + i * 46, ty + 36, MX + 62 + i * 46, ty + 62], fill=c)
    text(d, (MX + 190, ty + 32), "wintune plan", font(32, mono=True), MUTED, alpha=a)
    lines = [("$ wintune plan", ACCENT),
             ("  ~ startup ChatApp  delay", TEXT),
             ("  ~ dns              1.1.1.1", TEXT),
             ("  x defender.disable REFUSED", RED),
             ("  2 planned · 0 applied yet", GREEN)]
    total_chars = sum(len(l) for l, _ in lines)
    shown = int(total_chars * clamp((t - .8) / max(dur * .45, 1)))
    ly = ty + 112
    for ln, col in lines:
        if shown <= 0: break
        text(d, (MX + 44, ly), ln[:shown], font(38, mono=True), col)
        shown -= len(ln); ly += 62
    if int(t * 2) % 2 == 0 and ly < ty + 400:
        d.rectangle([MX + 44, ly + 4, MX + 66, ly + 46], fill=ACCENT)
    rows = [("Boot time", .62, ACCENT), ("Idle RAM", .55, ACCENT),
            ("Game jitter", 1.0, RED)]
    by = ty + 510
    text(d, (MX, by), "Performance budgets (illustrative targets)", font(34, bold=True),
         TEXT, alpha=eo(phase(t, dur * .42, .6)))
    for i, (name, frac, col) in enumerate(rows):
        p = eo(phase(t, dur * .45 + i * .5, 1.0))
        ry = by + 72 + i * 104
        text(d, (MX, ry), name, font(38, medium=True), TEXT,
             alpha=eo(phase(t, dur * .45 + i * .5, .5)))
        if i == 2:
            aa = eo(phase(t, dur * .45 + 1.9, .55))
            text(d, (W - MX, ry), "culprit: updater", font(34, bold=True), RED,
                 anchor="ra", alpha=aa)
        rr(d, [MX, ry + 54, W - MX, ry + 88], 17, fill=PANEL)
        w = (W - 2 * MX) * frac * p
        if w > 34: rr(d, [MX, ry + 54, MX + w, ry + 88], 17, fill=col)

def s5(d, t, dur):
    y = heading(d, "Built for match day.", t, "CS2 / Valorant", size=76)
    cy0 = y + 30
    rr(d, [MX, cy0, W - MX, cy0 + 500], 24, fill=PANEL, outline=LINE, width=2)
    text(d, (MX + 44, cy0 + 36), "latency under load (illustrative)", font(32), MUTED)
    gx0, gy0, gx1, gy1 = MX + 60, cy0 + 120, W - MX - 60, cy0 + 380
    for gy in range(int(gy0), int(gy1) + 1, 78):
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
    p1 = clamp(phase(t, .7, dur * .36))
    if p1 > 0: d.line(series(True, p1), fill=RED, width=6, joint="curve")
    p2 = clamp(phase(t, dur * .46, dur * .36))
    if p2 > 0: d.line(series(False, p2), fill=ACCENT, width=6, joint="curve")
    text(d, (gx0, gy1 + 28), "bufferbloat spikes", font(34, bold=True), RED,
         alpha=eo(phase(t, 1.3, .6)))
    text(d, (gx1, gy1 + 28), "after evidence-based fixes", font(34, bold=True), ACCENT,
         anchor="ra", alpha=eo(phase(t, dur * .6, .6)))
    chips = [("Latency", "median + p95"), ("Jitter", "what your aim feels"),
             ("Bufferbloat", "lag under load")]
    for i, (h1, h2) in enumerate(chips):
        p = eo(phase(t, .9 + i * .6, .5))
        if p <= 0: continue
        iy = cy0 + 548 + i * 112; xx = lerp(MX + 60, MX, p)
        rr(d, [xx, iy, W - MX, iy + 96], 18, fill=blend(BG, PANEL, p),
           outline=blend(BG, LINE, p), width=2)
        text(d, (xx + 40, iy + 28), h1, font(42, bold=True), TEXT, alpha=p)
        text(d, (W - MX - 40, iy + 34), h2, font(34), MUTED, anchor="ra", alpha=p)
    a = eo(phase(t, dur - 2.2, .65))
    if a > 0:
        myth = "Nagle hacks · TCP “optimizers”"
        text(d, (W / 2, cy0 + 912), myth, font(38, medium=True), MUTED, anchor="ma", alpha=a)
        w = d.textlength(myth, font=font(38, medium=True))
        d.line([(W/2 - w/2 - 10, cy0 + 936), (W/2 + w/2 + 10, cy0 + 936)],
               fill=blend(BG, RED, a), width=6)

def s6(d, t, dur):
    y = heading(d, "Why it works", t, "Debloater vs WinTune", size=76)
    rows = [("Deletes blindly", "Measures first"),
            ("Disables security", "Defender + Update untouched"),
            ("Fake speed numbers", "Budgets + A/B proof"),
            ("No way back", "Journal + verified undo")]
    top = y + 36
    for i, (bad, good) in enumerate(rows):
        p = eo(phase(t, .6 + i * (dur - 1.8) / len(rows), .5))
        if p <= 0: continue
        iy = top + i * 196
        rr(d, [MX, iy, W - MX, iy + 82], 16, fill=blend(BG, (58, 26, 30), p))
        cross(d, MX + 52, iy + 41, 16, RED, p)
        text(d, (MX + 104, iy + 20), bad, font(40), MUTED, alpha=p)
        rr(d, [MX, iy + 94, W - MX, iy + 176], 16, fill=blend(BG, (16, 52, 58), p))
        check(d, MX + 52, iy + 135, 17, GREEN, p)
        # shrink good text if long
        size = 40
        while d.textlength(good, font=font(size, medium=True)) > W - 2 * MX - 130 and size > 30:
            size -= 2
        text(d, (MX + 104, iy + 94 + (82 - size) / 2 - 4), good,
             font(size, medium=True), TEXT, alpha=p)

def s7(d, t, dur):
    y = heading(d, "Future scope", t, "Roadmap — labelled as such", size=76)
    items = [("Community profiles", "shareable, diffable bundles"),
             ("Live dashboard", "budgets + drift at a glance"),
             ("Health reports", "one click, redacted, local")]
    top = y + 110; row_h = 292; lx = MX + 52
    d.line([(lx, top + 60), (lx, top + 2 * row_h + 60)], fill=LINE, width=6)
    prog = clamp((t - .6) / max(dur - 1.6, 1))
    d.line([(lx, top + 60), (lx, lerp(top + 60, top + 2 * row_h + 60, prog))],
           fill=ACCENT, width=6)
    for i, (h1, h2) in enumerate(items):
        p = eo(phase(t, .6 + i * (dur - 1.6) / 3, .55))
        cy = top + i * row_h + 60
        r = 34 * (0.5 + .5 * p) + 8
        d.ellipse([lx - r, cy - r, lx + r, cy + r], fill=blend(PANEL2, ACCENT, p * .85),
                  outline=ACCENT, width=3)
        xx = lerp(MX + 190, MX + 150, p)
        text(d, (xx, cy - 56), h1, font(54, bold=True), TEXT, alpha=p)
        text(d, (xx, cy + 18), h2, font(38), MUTED, alpha=p)

def s8(d, t, dur):
    a = eo(phase(t, .15, .9))
    cx, cy = W / 2, 480
    for i, h in enumerate([110, 190, 145]):
        hh = h * eo(phase(t, .25 + i * .22, .75))
        x = cx - 130 + i * 104
        rr(d, [x, cy - hh / 2, x + 62, cy + hh / 2], 31, fill=blend(BG, ACCENT, a))
    text(d, (cx, 640), "WinTune", font(168, bold=True), TEXT, anchor="ma", alpha=a)
    text(d, (cx, 860), "Not a debloater.", font(64, bold=True), ACCENT, anchor="ma",
         alpha=eo(phase(t, 1.0, .7)))
    lines = wrap(d, "Windows so clean, transparent and reproducible, people start comparing it to Linux.",
                 font(44), 860)
    for j, ln in enumerate(lines):
        text(d, (cx, 970 + j * 62), ln, font(44), MUTED, anchor="ma",
             alpha=eo(phase(t, 1.6, .7)))
    words = ["Measure.", "Decide.", "Undo anything."]
    for i, w in enumerate(words):
        p = eo(phase(t, max(dur - 3.2, 2.2) + i * .75, .5))
        text(d, (cx, 1184 + i * 82), w, font(56, bold=True), TEXT, anchor="ma", alpha=p)

DRAW = [s1, s2, s3, s4, s5, s6, s7, s8]

def captions_for(scene_text):
    parts = re.split(r'(?<=[.?!])\s+', scene_text)
    chunks = []
    for p in parts:
        while len(p) > 62:
            cut = p.rfind(',', 0, 62)
            if cut < 30: cut = p.rfind(' ', 0, 62)
            chunks.append(p[:cut + 1].strip()); p = p[cut + 1:].strip()
        if p: chunks.append(p)
    return [(c, len(c.split())) for c in chunks]

def render_frame(gt, bounds, total):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    off = int(gt * 6) % 72
    for gx in range(-72 + off, W, 72):
        for gy in range(210, 1620, 72):
            d.ellipse([gx, gy, gx + 3, gy + 3], fill=(22, 32, 45))
    idx = len(bounds) - 1
    for i, (a, b) in enumerate(bounds):
        if a <= gt < b: idx = i; break
    a, b = bounds[idx]; t, dur = gt - a, b - a
    DRAW[idx](d, t, dur)
    # wordmark below top safe zone
    if idx < 7:
        text(d, (W - MX, 196), "WinTune", font(34, bold=True), MUTED, anchor="ra")
        d.ellipse([W - MX - 168, 206, W - MX - 150, 224], fill=ACCENT)
    # progress bar at very top edge
    d.rectangle([0, 0, W, 10], fill=PANEL2)
    d.rectangle([0, 0, W * clamp(gt / total), 10], fill=ACCENT)
    # captions: lower-middle safe zone, above bottom 15% (1632)
    caps = captions_for(SCENES[idx])
    tw = sum(w for _, w in caps); acc = 0; cap = caps[-1][0]
    for txt, w in caps:
        if t / dur <= (acc + w) / tw: cap = txt; break
        acc += w
    lines = wrap(d, cap, font(56, bold=True), 900)[:3]
    lh = 72; box_h = len(lines) * lh + 48
    box_y1 = 1610; box_y0 = box_y1 - box_h
    rr(d, [MX - 24, box_y0, W - MX + 24, box_y1], 28, fill=(7, 10, 15),
       outline=LINE, width=2)
    y = box_y0 + 24
    for ln in lines:
        text(d, (W / 2, y), ln, font(56, bold=True), TEXT, anchor="ma"); y += lh
    return img

def make_music(path, seconds):
    sr = 44100; n = int(sr * seconds); tt = np.arange(n) / sr
    chords = [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63],
              [196.0, 246.94, 293.66], [164.81, 220.0, 261.63]]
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

def poster():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for gx in range(0, W, 72):
        for gy in range(210, 1620, 72):
            d.ellipse([gx, gy, gx + 3, gy + 3], fill=(22, 32, 45))
    text(d, (W / 2, 270), "YOUR PC ISN'T SLOW.", font(72, bold=True), TEXT, anchor="ma")
    text(d, (W / 2, 362), "Your optimizer is LYING.", font(64, bold=True), RED, anchor="ma")
    # logo mark below the hook, then title block (custom poster layout)
    cx, cy = W / 2, 640
    for i, h in enumerate([110, 190, 145]):
        x = cx - 130 + i * 104
        rr(d, [x, cy - h / 2, x + 62, cy + h / 2], 31, fill=ACCENT)
    text(d, (cx, 800), "WinTune", font(168, bold=True), TEXT, anchor="ma")
    text(d, (cx, 1020), "Not a debloater.", font(64, bold=True), ACCENT, anchor="ma")
    for j, ln in enumerate(wrap(d, "Windows so clean, transparent and reproducible, people start comparing it to Linux.", font(44), 860)):
        text(d, (cx, 1130 + j * 62), ln, font(44), MUTED, anchor="ma")
    text(d, (cx, 1360), "Measure. Decide. Undo anything.", font(50, bold=True), TEXT, anchor="ma")
    img.save(os.path.join(HERE, "poster-vertical.png"))

def main():
    narr = os.path.join(HERE, "narration-vertical.mp3")
    dur = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", narr]))
    tempo = 1.08; speech = dur / tempo; lead, tail = 0.25, 1.1
    total = lead + speech + tail
    words = [len(s.split()) for s in SCENES]; tw = sum(words)
    bounds, cur = [], lead
    for w in words:
        seg = speech * w / tw; bounds.append((cur, cur + seg)); cur += seg
    bounds[0] = (0.0, bounds[0][1]); bounds[-1] = (bounds[-1][0], total)
    print("total", round(total, 1), "bounds", [(round(a, 1), round(b, 1)) for a, b in bounds])
    music = os.path.join(HERE, "music-vertical.wav"); make_music(music, total)
    out = os.path.join(HERE, "wintune-explainer-vertical.mp4")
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
    for f in range(frames):
        img = render_frame(f / FPS, bounds, total)
        try:
            proc.stdin.write(img.tobytes())
        except BrokenPipeError:
            break
        if f % 300 == 0: print(f"frame {f}/{frames}", flush=True)
    proc.stdin.close(); err = proc.stderr.read().decode()[-2000:]
    proc.wait(); print(err)
    if proc.returncode != 0: sys.exit(proc.returncode)
    poster()
    print("done", out)

if __name__ == "__main__":
    main()
