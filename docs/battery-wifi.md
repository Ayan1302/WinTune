# Battery health + Wi-Fi placement (v1.20.0)

Two read-only measuring instruments, added because placement and
wear are physical facts no tweak can argue with. Neither changes
anything: no power-plan edits, no charge-limit tweaks, no
connecting/disconnecting Wi-Fi, no profile editing.

## Battery tab

Part of the normal WinTune.exe / WinTune.bat audit
(`collect-battery.ps1` → `data\battery.json`), with a read-only
**Check battery again** button when the bridge served the page.
Plain-file mode degrades to the collector copy-command; the demo
battery is labelled synthetic.

What it shows, in plain words:

- **Health % and wear %** — full-charge capacity vs design
  capacity. A battery designed for 56 Wh that now holds 48.7 Wh at
  "100%" is at about 87% health. Sources: CIM `root\wmi` classes
  (`BatteryStaticData`, `BatteryFullChargedCapacity`), with
  `powercfg /batteryreport /xml` as a fallback when CIM does not
  expose capacities.
- **Cycle count** — only when the firmware reports it
  (`BatteryCycleCount` / battery report). Many laptops report
  nothing (or 0); that is shown as "not reported", never invented.
  Context: most laptop batteries are rated for roughly 300–1,000
  full cycles before reaching about 80% health; the maker's rating
  is the one that counts.
- **Charge now + status** — percent, charging / discharging /
  plugged in / fully charged (`Win32_Battery`, `BatteryStatus`).
- **Rough drain estimate** — remaining capacity divided by the
  discharge rate measured at that instant (or time-to-full while
  charging). It is labelled a rough, right-now estimate everywhere:
  brightness, a game, or a background update can halve or double
  the real time. WinTune never turns it into a battery-life promise.

Verdict bands are guidance, not a warranty line: ≥90% healthy,
80–90% normal wear, 70–80% noticeably worn, <70% heavily worn
(replacement is the real fix; a swollen battery is a safety issue —
stop using it and get it serviced). Health is a fuel-gauge
estimate: it can wobble a few points between checks and read above
100% on a new battery. Judge the trend (History tab) over weeks.

**Desktops:** no battery is a calm first-class result ("normal for
a desktop, nothing to fix"), not an error. Missing fields degrade
the same way: whatever Windows reported is shown, whatever it did
not is named.

**Privacy:** battery serial numbers and IDs are never collected —
the CIM query does not request them and the powercfg XML parser
drops them unread. The local audit may carry the generic
device/manufacturer name Windows reports; the copied summary and
history carry numbers only (health/wear/cycles).

Advanced: `python -m wintune_next battery [--out data/battery.json]
[--json]`, or parse a saved report with `--from-file`.

## Wi-Fi tab (walk-around mode)

When WinTune opened the page, **Start walk-around** polls one
allowlisted read-only bridge action (`wifi` / `sample`) every
~3 seconds. Server-side it is exactly one fixed command —
`netsh wlan show interfaces`, no user input in the argv — and
samples are rate-limited (1.5 s floor, cached) so a second tab or a
misbehaving page cannot spawn netsh in a tight loop. **Stop**
ends it; it also stops after 15 minutes or when you leave the tab.
Marked spots are kept.

Live reading: signal % with a plain quality label, band, channel,
radio type, and receive/transmit link rate. Honest labels:

- **Signal %** is Windows' own scale and wobbles several points
  standing still. Marking a spot averages the last few readings,
  and differences **under ~5 points between spots are called
  noise**, not a winner.
- **Link rate** is the negotiated ceiling between laptop and
  router — not internet speed, not ping. A supporting clue only.
- **Band trade-off** is stated both ways: 5/6 GHz is far less
  crowded but fades faster through walls; 2.4 GHz reaches further
  into a neighbour/microwave war zone (channels 1/6/11 are the
  non-overlapping choices). A 5 GHz spot within ~10 points of a
  stronger 2.4 GHz spot usually games better, and the comparison
  says so.

**Privacy:** your network name (SSID) is shown only on the page, on
your PC, so you know what you are measuring. It is never put in
the copied summary, the history, or any export — those carry
signal/band numbers only, and spot labels you type stay in the
page. The router's hardware address (BSSID) is never collected.

**Without the bridge** (plain file / demo): copy-command
(`netsh wlan show interfaces`) for one raw reading, plus a
labelled demo walk-around with synthetic signal so you can see how
marking spots works. No Wi-Fi adapter and not-connected are calm
states, not errors. netsh labels are localised by Windows; parsing
targets the English labels (same approach as `lib/Network.ps1`)
and degrades calmly when they are not recognised.

Advanced: `python -m wintune_next wifi [--json] [--redact]` for one
sample; `--redact` hides the SSID for anything you share.

## History + summary integration

Each audit's history entry now also trends battery health/wear %
and cycle count, plus Wi-Fi channel/link rate (numbers only — never
SSID, spot labels, battery names or serials). Drift watch calls out
a ≥5-point battery-health drop, +100 cycles, or a ≥20-point Wi-Fi
signal drop versus your previous check. The copyable short summary
gains one battery line and, after a walk-around, one redacted Wi-Fi
line (best-spot signal/band, names hidden).
