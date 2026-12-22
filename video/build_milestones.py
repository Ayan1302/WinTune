#!/usr/bin/env python3
"""WinTune milestones video — PIL frames piped to ffmpeg. Horizontal + vertical.
Re-render: python3 build_milestones.py [horizontal|vertical|both]
Expects narration-milestones.mp3 / narration-milestones-vertical.mp3 beside it.
All numbers are real 2026-12-19 results on the author's laptop, not benchmarks.
"""
import math, os, re, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FPS = 30
BG = (10, 14, 20); PANEL = (18, 26, 37); PANEL2 = (24, 35, 49)
ACCENT = (34, 211, 238); RED = (248, 113, 113); AMBER = (251, 191, 36)
GREEN = (52, 211, 153); TEXT = (235, 242, 248); MUTED = (148, 163, 184)
LINE = (45, 62, 82); PURPLE = (167, 139, 250)

# scene: narration, kicker, title, cards[(big, label, sub, color)], footer
H_SCENES = [
 ("This morning, WinTune was a primitive script. Tonight, it's a public release. This is what one day of building in public actually looks like.",
  "19 December 2026 · One day", "Script in the morning.\nRelease by tonight.",
  [("v0", "primitive script", "this morning", RED), ("v1.6.1", "public release", "tonight", GREEN),
   ("1 day", "build in public", "every step measured", ACCENT)], "github.com/Ayan1302/WinTune"),
 ("The vision was never another cheap debloater. It was to optimise Windows so well, people start comparing it to Linux. So WinTune measures first, decides with evidence, applies with a journal and verified undo, then watches for drift.",
  "The vision", "Not a debloater.",
  [("MEASURE", "real numbers first", "boot · memory · network", ACCENT), ("DECIDE", "evidence ranks fixes", "no folklore", PURPLE),
   ("APPLY + UNDO", "journal first", "verified rollback", GREEN), ("WATCH DRIFT", "catch regressions", "name the culprit", AMBER)],
  "Optimise Windows so well, people compare it to Linux."),
 ("First, the network. Latency, jitter, bufferbloat and DNS, measured properly. Grade A on a real laptop, and the fixes, network profile, DNS, adapter power saving, each journalled and reversible.",
  "Milestone · Network", "Grade A. On real hardware.",
  [("A", "network grade", "latency · jitter · loss", GREEN), ("A", "bufferbloat", "lag under load, measured", GREEN),
   ("3", "fixes applied", "profile · DNS · NIC power", ACCENT), ("0", "placebo tweaks", "Nagle hacks refused", RED)],
  "CS2 / Valorant evidence, not registry folklore."),
 ("Memory? Comfortable. Two hundred forty four processes? Normal for Windows, and WinTune explains why instead of killing things for a screenshot.",
  "Milestone · Memory + Processes", "Honest verdicts.",
  [("55%", "RAM available", "16 GB · comfortable", GREEN), ("244", "processes", "normal for Windows", ACCENT),
   ("92×", "svchost", "one host per service, by design", PURPLE), ("0", "processes killed", "no fantasy screenshots", GREEN)],
  "The count is not the metric. Pressure is."),
 ("Then storage got serious. Documents organised. Downloads: two thousand three hundred sixteen files, seventy one gigabytes, filed by type and year. Duplicates hash-verified, quarantined, never auto-deleted.",
  "Milestone · Storage", "71.4 GB, filed.",
  [("2,316", "Downloads files", "organised by type + year", ACCENT), ("71.4 GB", "filed, journalled", "undo ready", GREEN),
   ("SHA256", "duplicates verified", "quarantine, never delete", PURPLE), ("6", "Documents files", "root cleaned, by year", AMBER)],
  "Plan reviewed first. Dry-run matched. Then apply."),
 ("A one hundred forty two gigabyte archive moved off the Desktop, verified file by file, shortcut left behind, undo ready. The Desktop went from a warehouse to a desk again.",
  "Milestone · Relocation", "Desktop: warehouse → desk.",
  [("141.7 GB", "archive relocated", "Desktop → D:\\Archive\\2025", ACCENT), ("5,339", "files verified", "count + size matched", GREEN),
   ("seconds", "same-drive move", "no bytes copied", PURPLE), (".lnk", "shortcut left behind", "habits don't break", AMBER)],
  "Journalled. Verified. Undoable."),
 ("Boot audit: median seventy five seconds, launchers already off, culprits named by Windows' own event log. No boot booster folklore. Just evidence.",
  "Milestone · Boot", "Measured, not boosted.",
  [("75.6s", "median boot", "14 recorded boots", ACCENT), ("102.1s", "latest boot", "settling included", AMBER),
   ("OFF", "Steam · Discord · Spotify", "launchers already trimmed", GREEN), ("~4s", "top culprits", "named by event log", PURPLE)],
  "No boot booster folklore. Just evidence."),
 ("Every change follows the same rules. Dry-run by default. Journal before touching anything. Verified undo. Defender, firewall, Windows Update and services are never disabled. No placebo tweaks.",
  "The safety contract", "Trust is the feature.",
  [("DRY-RUN", "by default", "preview every plan", ACCENT), ("JOURNAL", "before any change", "crash = rollback, not mystery", GREEN),
   ("UNDO", "verified", "restores exact before-state", PURPLE), ("NEVER", "Defender · Update · services", "disabled. Ever.", RED)],
  "Shortcuts and game folders refused in code."),
 ("Two hundred fifty nine tests. CI green on Python and PowerShell. And an interactive dashboard: drag in your audit files, everything parsed in your browser, nothing uploaded.",
  "Milestone · Proof + Dashboard", "259 tests. CI green.",
  [("259", "Python tests", "all passing", GREEN), ("Pester", "PowerShell CI", "Windows runner, green", ACCENT),
   ("DROP", "audit files in", "grades + charts instantly", PURPLE), ("0", "uploads", "parsed in your browser", GREEN)],
  "Bugs caught by CI and real hardware, fixed with regression tests."),
 ("WinTune version one point six point one is live, open source, MIT licensed. Honest limits included: Windows won't match Linux everywhere, and WinTune won't pretend otherwise. Try it. Star it. Contribute. Measure. Decide. Undo anything.",
  "Launch", "WinTune is live.",
  [("v1.6.1", "public release", "ZIP + notes attached", GREEN), ("MIT", "open source", "use it, fork it", ACCENT),
   ("STAR", "star it", "github.com/Ayan1302/WinTune", AMBER), ("PRs", "contribute", "evidence required", PURPLE)],
  "Honest limits included. Measure. Decide. Undo anything."),
]

V_SCENES = [
 ("This morning, WinTune was a primitive script. Tonight, it's a public release. One day. Here's what shipped.",
  "One day · Build in public", "Script → Release",
  [("v0", "this morning", "", RED), ("v1.6.1", "tonight, public", "", GREEN)], "19 December 2026"),
 ("Not another cheap debloater. The goal: optimise Windows so well, people compare it to Linux. Measure. Decide. Apply with undo. Watch drift.",
  "The vision", "Not a debloater.",
  [("MEASURE", "numbers first", "", ACCENT), ("DECIDE", "with evidence", "", PURPLE),
   ("APPLY + UNDO", "journal first", "", GREEN), ("WATCH DRIFT", "name culprits", "", AMBER)],
  "Compare it to Linux."),
 ("Network measured properly: latency, jitter, bufferbloat. Grade A, fixes journalled and reversible.",
  "Network", "Grade A.",
  [("A", "latency · jitter · loss", "", GREEN), ("3", "fixes applied + journalled", "", ACCENT)], "No placebo tweaks."),
 ("Downloads: two thousand three hundred sixteen files, seventy one gigabytes, organised. A one hundred forty two gigabyte archive moved off the Desktop, verified, undo ready.",
  "Storage", "71.4 GB filed.",
  [("2,316", "files organised", "", ACCENT), ("141.7 GB", "archive relocated + verified", "", GREEN)], "Desktop: warehouse → desk."),
 ("Memory comfortable. Two hundred forty four processes? Normal. Boot median seventy five seconds, culprits named, no folklore.",
  "Honest verdicts", "Normal is fine.",
  [("244", "processes = normal", "", ACCENT), ("75.6s", "median boot, measured", "", PURPLE)], "Evidence over screenshots."),
 ("Dry-run first. Journal before changes. Verified undo. Defender and Windows Update never disabled. No placebo tweaks.",
  "Safety", "Trust is the feature.",
  [("DRY-RUN", "by default", "", ACCENT), ("NEVER", "Defender / Update off", "", RED)], "Journal. Verify. Undo."),
 ("Two hundred fifty nine tests, CI green, and a dashboard that parses your audit files in your browser. Nothing uploaded.",
  "Proof", "259 tests. CI green.",
  [("259", "tests passing", "", GREEN), ("0", "uploads — client-side only", "", PURPLE)], "Drag audit files. See grades."),
 ("WinTune is live and open source. Try it, star it, contribute. Measure. Decide. Undo anything.",
  "Launch", "WinTune is live.",
  [("v1.6.1", "MIT · open source", "", GREEN), ("STAR", "github.com/Ayan1302/WinTune", "", AMBER)],
  "Measure. Decide. Undo anything."),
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

def draw_scene(d, scene, t, dur, W, H, vertical):
    _, kicker, title, cards, footer = scene
    margin = 80 if vertical else 140
    a = eo(phase(t, 0, .6))
    y = (300 if vertical else 84) + lerp(24, 0, a)
    text(d, (margin, y), kicker.upper(), font(30 if vertical else 27, bold=True), ACCENT, alpha=a)
    y += 52 if vertical else 46
    tsize = 76 if vertical else 72
    for ln in title.split("\n"):
        for wl in wrap(d, ln, font(tsize, bold=True), W - 2 * margin):
            text(d, (margin, y), wl, font(tsize, bold=True), TEXT, alpha=a); y += tsize + 14
    wbar = 140 * eo(phase(t, .25, .7))
    rr(d, [margin + 2, y + 6, margin + 2 + max(wbar, 8), y + 15], 4, fill=ACCENT)
    y += 56
    # cards grid
    n = len(cards)
    cols = 2 if vertical else (2 if n == 4 else n)
    rows = math.ceil(n / cols)
    gap = 28
    cw = (W - 2 * margin - gap * (cols - 1)) / cols
    avail_h = (H - (430 if vertical else 210)) - y - 90
    ch = min(avail_h / rows - gap, 300 if vertical else 250)
    for i, (big, label, sub, col) in enumerate(cards):
        p = eo(phase(t, .7 + i * max(dur - 2.4, 1) / max(n, 1), .55))
        if p <= 0: continue
        cx = margin + (i % cols) * (cw + gap); cy = y + (i // cols) * (ch + gap)
        cy += lerp(36, 0, p)
        rr(d, [cx, cy, cx + cw, cy + ch], 22, fill=blend(BG, PANEL, p), outline=blend(BG, LINE, p), width=2)
        rr(d, [cx, cy, cx + 10, cy + ch], 5, fill=blend(BG, col, p))
        bsize = 64 if vertical else 62
        while d.textlength(big, font=font(bsize, bold=True)) > cw - 70 and bsize > 30: bsize -= 4
        text(d, (cx + 38, cy + 30), big, font(bsize, bold=True), col, alpha=p)
        ly = cy + 30 + bsize + 22
        for wl in wrap(d, label, font(33 if vertical else 32, medium=True), cw - 70)[:2]:
            text(d, (cx + 38, ly), wl, font(33 if vertical else 32, medium=True), TEXT, alpha=p); ly += 42
        if sub:
            for wl in wrap(d, sub, font(27), cw - 70)[:2]:
                text(d, (cx + 38, ly + 4), wl, font(27), MUTED, alpha=p); ly += 36
    fa = eo(phase(t, dur - 2.4, .7))
    if fa > 0:
        fy = H - (430 if vertical else 210) - 64
        for wl in wrap(d, footer, font(36 if vertical else 37, bold=True), W - 2 * margin)[:2]:
            text(d, (W / 2, fy), wl, font(36 if vertical else 37, bold=True), ACCENT, anchor="ma", alpha=fa); fy += 48

def render_frame(gt, bounds, total, scenes, W, H, vertical):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    cap_h = 430 if vertical else 210
    off = int(gt * 6) % 72
    for gx in range(-72 + off, W, 72):
        for gy in range(60, H - cap_h, 72):
            d.ellipse([gx, gy, gx + 3, gy + 3], fill=(22, 32, 45))
    idx = len(bounds) - 1
    for i, (a, b) in enumerate(bounds):
        if a <= gt < b: idx = i; break
    a, b = bounds[idx]; t, dur = gt - a, b - a
    draw_scene(d, scenes[idx], t, dur, W, H, vertical)
    # wordmark
    text(d, (W - (80 if vertical else 140), 150 if vertical else 44), "WinTune",
         font(34 if vertical else 30, bold=True), MUTED, anchor="ra")
    # progress
    py = H - cap_h - 6
    d.rectangle([0, py, W, py + 6], fill=PANEL2)
    d.rectangle([0, py, W * clamp(gt / total), py + 6], fill=ACCENT)
    # caption band (vertical: above bottom safe zone)
    d.rectangle([0, H - cap_h, W, H], fill=(7, 10, 15))
    caps = captions_for(scenes[idx][0])
    tw = sum(w for _, w in caps); acc = 0; cap = caps[-1][0]
    for txt, w in caps:
        if t / dur <= (acc + w) / tw: cap = txt; break
        acc += w
    csize = 52 if vertical else 42
    lines = wrap(d, cap, font(csize, bold=True), W - (160 if vertical else 360))[:3 if vertical else 2]
    lh = csize + 14
    y = H - cap_h + (cap_h - (120 if vertical else 0) - len(lines) * lh) / 2
    for ln in lines:
        text(d, (W / 2, y), ln, font(csize, bold=True), TEXT, anchor="ma"); y += lh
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

def build(vertical):
    scenes = V_SCENES if vertical else H_SCENES
    W, H = (1080, 1920) if vertical else (1920, 1080)
    narr = os.path.join(HERE, "narration-milestones-vertical.mp3" if vertical else "narration-milestones.mp3")
    out = os.path.join(HERE, "wintune-milestones-vertical.mp4" if vertical else "wintune-milestones.mp4")
    dur = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", narr]))
    tempo = 1.08; speech = dur / tempo; lead, tail = 0.4, 1.4
    total = lead + speech + tail
    words = [len(s[0].split()) for s in scenes]; tw = sum(words)
    bounds, cur = [], lead
    for w in words:
        seg = speech * w / tw; bounds.append((cur, cur + seg)); cur += seg
    bounds[0] = (0.0, bounds[0][1]); bounds[-1] = (bounds[-1][0], total)
    print(("vertical" if vertical else "horizontal"), "total", round(total, 1),
          "bounds", [(round(a, 1), round(b, 1)) for a, b in bounds], flush=True)
    music = os.path.join(HERE, "music-milestones-vertical.wav" if vertical else "music-milestones.wav")
    make_music(music, total)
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
    poster_t = bounds[-1][0] + 7.0
    poster_name = "poster-milestones-vertical.png" if vertical else "poster-milestones.png"
    for f in range(frames):
        gt = f / FPS
        img = render_frame(gt, bounds, total, scenes, W, H, vertical)
        if abs(gt - poster_t) < 1 / FPS:
            img.save(os.path.join(HERE, poster_name))
        try:
            proc.stdin.write(img.tobytes())
        except BrokenPipeError:
            break
        if f % 300 == 0: print(f"frame {f}/{frames}", flush=True)
    proc.stdin.close(); err = proc.stderr.read().decode()[-2000:]
    proc.wait()
    print(err[-800:])
    if proc.returncode != 0: sys.exit(proc.returncode)
    print("done", out, os.path.getsize(out))

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "both"
    if mode in ("horizontal", "both"): build(False)
    if mode in ("vertical", "both"): build(True)
