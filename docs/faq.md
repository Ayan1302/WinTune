# FAQ

## How is this different from a debloater / "optimizer"?

Debloaters delete first and ask questions never: mass-uninstall apps, flip
undocumented registry values, disable security, flash a fake speed number.
Then updates break, features vanish, and there's no undo.

WinTune does the opposite. **Measure → decide → apply with undo → watch
drift.** Desired state is written down as code, the plan is shown before
anything changes, every change is journalled before it lands and verified
after, and performance is held to budgets. If a tweak can't prove it
helped in an A/B test, it doesn't stay. Nothing is uninstalled by default,
services are never disabled, and Defender, the firewall and Windows Update
are never touched. See [VISION.md](../VISION.md) and [safety.md](safety.md).

## Will it make Windows "like Linux"?

Honestly: it borrows Linux *values* — transparency, reproducibility
(dotfiles-style desired state, bundle/bootstrap), minimalism (idle means
idle), user control that doesn't require breaking the OS — and implements
them the Windows way (PowerShell, winget, documented settings).

It cannot repeal Windows realities, and won't pretend to:

- **Idle floor:** Windows services, Defender, search indexing and the
  shell set a higher idle RAM/CPU floor than a minimal Linux desktop.
  WinTune can approach a clean floor and prove it.
- **Updates:** Windows Update will occasionally reboot, re-enable or
  change defaults. Drift detection exists precisely because the OS moves
  under you.
- **Drivers/DPC:** vendor driver quality varies; some stutter is
  diagnosable, not fixable in software.
- **Telemetry:** settings can reduce, not eliminate, OS telemetry.
  WinTune reports state; it doesn't sell false privacy.
- **Compatibility:** anti-cheat, games and pro apps are why the machine
  runs Windows. Optimisation that breaks them is failure.

Earning the Linux comparison means being more honest than the optimizer
genre, not louder.

## Myths, debunked

Full list with reasoning: `python -m wintune_next network-myths` and
[NETWORK.md](../NETWORK.md). Short version:

- **"Disable Nagle / set TcpAckFrequency for lower ping."** Game traffic
  is UDP; Nagle is TCP-only. It cannot affect CS2/Valorant packets.
- **"NetworkThrottlingIndex / SystemResponsiveness unlocks bandwidth."**
  Background-traffic and CPU-reservation knobs; they don't cap game UDP
  and can hurt.
- **"Faster DNS = lower match ping."** Resolution happens before
  connecting. DNS affects menus/logins/browsing — WinTune benchmarks it
  and labels it honestly.
- **"TCP optimizer / latency-fix tools work."** Bundled placebos with
  fake before/after pings, sometimes malware-adjacent.
- **"Set MTU to a magic value."** Small game packets don't care. Only
  real fragmentation/blackhole faults matter, and those are measured.
- **"Port forwarding / open NAT / fixing CGNAT lowers ping."** CS2 and
  Valorant are outbound client-server/relay; there's nothing to forward,
  and CGNAT doesn't raise ping. DMZ-ing your PC is a security downgrade
  for zero benefit.
- **"A gaming VPN always helps."** It adds a hop. It only wins against a
  genuinely bad ISP route, proven by traceroute + interleaved A/B.
- **"Disable IPv6 / firewall / Defender for performance."** No per-packet
  cost to remove; real protection lost. Broken IPv6 is a fault to fix,
  not a tweak. WinTune will never do this.
- **"A faster plan means lower ping."** Only via saturation headroom.
  SQM fixes queueing (bufferbloat) directly, at any plan speed.
- **"PC-side DSCP/QoS tags prioritise my game."** Stripped/ignored beyond
  your router. Prioritise where the queue is: router SQM.
- **"Pinging 8.8.8.8 tells me my game ping."** Anycast baseline, possibly
  a different city and peering. Probe the game endpoint.
- **"Killing services / debloating gives FPS."** Unmeasured interference
  removal is how machines break. WinTune removes *measured* interference
  (upload saturation, Wi-Fi jitter, memory pressure) and proves it.

## Does it send telemetry or need an account?

No. No telemetry, no cloud, no account. Reports and dashboards are local
files; sharing is manual and passes through redaction (usernames, paths,
machine names, emails, SIDs). Network probes only ping endpoints you
configure (plus gateway/anycast baselines), only when you explicitly run
them.

## Why Python *and* PowerShell?

The analytics are statistics over CSV/JSON — code that benefits from fast,
cross-platform unit tests (stdlib-only). PowerShell is the
Windows surface and ports the boot-verdict maths + config validation
natively, so WinTune works with zero new dependencies; Python is the
optional deep-analysis layer. If they ever disagree, Python wins.

## Is it safe to run apply?

Apply paths are dry-run by default, journal-first (before-state on disk
before the first mutation), verified afterwards, and undoable from the
journal — including after a crash mid-apply. That said, the PowerShell
modules still need their first full run on real Windows hardware: run the
Pester suites and dry-run everything before using `-Apply`. See
[safety.md](safety.md) and the README's "Honest limitations".

## What should I fix first for gaming lag?

Measure, in this order of suspicion: bufferbloat (→ router SQM),
Wi-Fi jitter (→ Ethernet), background upload saturation (→ cap/schedule),
then routing/server choice. The [network guide](network-guide.md) walks
through it; [NETWORK.md](../NETWORK.md) has the full detail and the ISP
evidence pack.

## Can I share my config / bundle?

Yes — that's the reproducibility point. Bundles are validated (secrets are
rejected) and reports can be redacted. Community desired-state examples
should be reviewed bundles, not tweak packs; see
[CONTRIBUTING.md](../CONTRIBUTING.md) for the hard rules.
