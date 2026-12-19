# Network optimisation for CS2 / Valorant (Bengaluru edition)

Honest version. No registry placebos, no "latency fix" tools, nothing
that weakens security. Everything here follows WinTune's loop:
**measure → decide → apply with undo → watch drift**, and every change
must survive an A/B test with enough samples to beat noise
(`python -m wintune_next network-ab`).

## What actually decides how the games feel

1. **Jitter and loss, not headline ping.** Valorant is 128-tick
   (~7.8 ms/tick); CS2 is subtick on 64-tick servers. Both interpolate
   around your packets. Steady 45 ms beats 25 ms spiking to 120 ms.
   Judge connections by median + p95 + jitter + loss together.
2. **Latency under load (bufferbloat).** A match uses well under
   1 Mbps. It suffers when bulk traffic (cloud backup, game update,
   someone streaming/uploading) fills an oversized queue in your
   router/ISP equipment and game packets wait behind it. This is the
   classic "speed test fine, match rubber-bands" cause, and it is
   fixable (SQM, below) at any plan speed.
3. **The local link.** Wi-Fi retransmissions, roaming, power-save
   wakeups and neighbour contention add jitter no setting removes.
   Ethernet deletes the whole category.
4. **Routing/geography.** Bengaluru→Mumbai should be ~15–30 ms;
   Bengaluru→Singapore ~45–65 ms on healthy routes. If Mumbai measures
   worse than Singapore, your ISP's peering is the story — server
   choice and ISP escalation are the levers, not tweaks.
5. **Everything else is context.** DNS, MTU, Nagle, "TCP optimizers":
   see *Myths* below.

## Measure first (the toolkit)

```powershell
. .\lib\Network.ps1        # or via wintune.ps1 once integrated
Invoke-WTNetwork -BenchmarkDns          # read-only audit
Invoke-WTNetworkProbe -Count 100 -Load idle
Invoke-WTBufferbloatTest                # idle vs saturated link
Export-WTNetworkAudit -BenchmarkDns     # JSON for the Python side
```

```bash
python -m wintune_next network-demo     # synthetic story, see it work
python -m wintune_next network-analyze \
  --probes data/network-probes.csv --audit data/network-audit.json \
  --html network.html
python -m wintune_next network-ab --before before.csv --after after.csv
python -m wintune_next network-myths
```

Probe endpoints: gateway (localises faults to inside/outside the
house), Cloudflare/Google/Quad9 anycast (routing baselines), plus
**your** game endpoints from config — never hardcoded, because
Riot/Valve rotate addresses and CS2 goes via Steam Datagram Relay:

```json
"network": {
  "enabled": true, "probeCount": 100, "bufferbloatTest": true,
  "endpoints": ["valorant-mumbai=<address>", "cs2-mumbai=<address>"]
}
```

Get the address while in a match: Valorant net graph / Resource
Monitor → Network (the game's remote address); CS2 console `status`.
Expect addresses to change between matches; re-check occasionally.
ICMP ping is a proxy (routers may deprioritise it) — comparisons
(idle vs loaded, evening vs day, A vs B) are the trustworthy signal,
not any single absolute number.

## Ranked fixes (expected gaming impact)

### 1. SQM on the router — CAKE / fq_codel (bufferbloat)

The single biggest win when loaded latency is bad. SQM (Smart Queue
Management) shapes traffic slightly below line rate and uses fair
queueing + active queue management so bulk flows can't build a
standing queue in front of game packets.

- Router with OpenWrt / cake: enable SQM, CAKE qdisc, set down/up
  shaping to ~90% of *measured* throughput (measure wired, off-peak),
  then re-run the bufferbloat test and tune in 5% steps. Per-host
  fairness (`dual-srchost`/`dual-dsthost`) helps in shared homes.
- ISP router without SQM: put your own SQM-capable router behind it
  (bridge mode if offered; else DMZ/double-NAT is usually fine for
  client-server games), or as a stopgap cap per-device upload and
  schedule bulk jobs outside match hours.
- "QoS" that only prioritises by port/device without shaping/AQM is
  much weaker; gaming-router marketing QoS often does nothing
  measurable. A/B it: grade should move toward A/B (<15 ms added p95).
- Cost: ~10% peak throughput, by design. Downloads slightly slower,
  matches dramatically steadier while the house uses the internet.

### 2. Ethernet; if Wi-Fi, do it properly

- Cable first: Cat5e or better, check negotiated 1 Gbps full duplex.
  Flat cables under doors/rugs are fine. A 100 Mbps negotiation means
  cable/port/duplex trouble worth fixing anyway.
- Wi-Fi fallback: 5 GHz (6 GHz if router+adapter support Wi-Fi 6E/7),
  AP in line of sight, same room if possible, scan channels and pick
  the least congested (in Indian apartment blocks 2.4 GHz is usually
  hopeless for ranked). Avoid band-steering flapping mid-match by
  using a dedicated 5 GHz SSID for the gaming PC if needed.
- Signal below ~-70 dBm or retries climbing = move AP/PC before
  buying anything. Mesh hops add latency/jitter; wire the backhaul.

### 3. Stop self-inflicted upload saturation

Game updaters, cloud backup, stream uploads, Delivery Optimisation
peer sharing, someone's phone backup at 9 pm. Cap/schedule them
outside match hours; set Delivery Optimisation bandwidth limits in
Settings (never disable Windows Update/Defender). The audit +
background list + evening probes identify the culprit with evidence.

### 4. Server and route choice

Play Mumbai when queues allow. Probe Mumbai vs Singapore at match
hours over several evenings. If Singapore wins, traceroute both:
look for where latency jumps *and stays jumped*, and for tromboning
(Bengaluru→Delhi→Mumbai, or via Europe). That traceroute pair is ISP
escalation evidence. A gaming VPN is only rational if it demonstrably
fixes a bad route — A/B interleaved at match hours before paying.

### 5. NIC settings — report, A/B, revert if noise

- "Allow computer to turn off this device": plausible spike source;
  journal, untick, probe two evenings, keep only if A/B says helped.
- EEE (Energy Efficient Ethernet): same protocol on wired links.
- Interrupt moderation / flow control / RSS: reported by the audit;
  defaults are right for almost everyone. Toggling blind is placebo
  behaviour; change one at a time only with measured evidence.
- Driver: use the vendor/Windows Update driver; "driver updater"
  tools are a malware vector, not an optimisation.

### 6. DNS — for menus, honestly labelled

Benchmark ISP vs Cloudflare (1.1.1.1) vs Google (8.8.8.8) vs Quad9
(9.9.9.9): resolution latency, failure rate, filtering (Quad9 blocks
malware domains; Cloudflare/Google don't by default), privacy policy,
and whether the resolver returns nearby CDN addresses. Switch with the
journalled apply/undo if it wins. Expect **zero** change to in-game
ping; expect snappier logins/menus/browsing. Anyone promising DNS
lowers match ping is selling something.

## Router / home-network checklist

- SQM on (above); shaping rates from measured throughput, re-measure
  if the plan/line changes.
- Router firmware current; reboot schedule only if it actually leaks/
  degrades (measure uptime vs jitter before ritualising reboots).
- Wired backhaul for mesh; AP placement central/high, away from
  metal/microwave; 5 GHz channel width 80 MHz is plenty (160 MHz in a
  dense block often hurts via contention/DFS).
- Separate SSID/band for gaming PC if band steering flaps.
- Check line stats if DSL/fibre ONT exposes them: error counts,
  optical power, sync rate. Rising errors = ISP fault evidence.
- Don't chase: port forwarding for CS2/Valorant (outbound
  client-server/relay; nothing to forward), DMZ-ing your PC (security
  downgrade, zero ping benefit), "gaming mode" router toggles without
  A/B proof.

## CGNAT / port forwarding reality

Many Indian ISPs put homes behind CGNAT. For CS2/Valorant this does
not raise ping and does not need fixing: connections are outbound to
servers/relays. CGNAT matters for hosting servers, some peer-to-peer
voice/lobbies in *other* games, and remote access to home. Ask the
ISP for a public/static IP only if a specific feature is broken —
and never expose the gaming PC via DMZ/port forwards as a "ping fix".

## ISP escalation evidence pack

ISPs respond to evidence, not adjectives. Log for ~a week at match
hours and send:

- Timestamped probe summaries: gateway clean (proves in-home link),
  game endpoint median/p95/jitter/loss bad (proves beyond-home).
- Idle vs loaded results (separates bufferbloat you can fix from
  congestion/loss you can't).
- Traceroutes to Mumbai + Singapore at good and bad hours, showing
  the hop where latency jumps and stays, or the trombone route.
- Router/ONT line stats: sync rate, error counters, optical levels,
  reboot log; plan speed vs measured wired speed off-peak/peak.
- Exact ask: "routing/peering to Mumbai game servers", "line errors",
  "evening congestion on my segment" — specific beats "ping high".
- Ticket numbers and dates; escalate with the pack attached.

## A/B experiment protocol (beat the noise)

1. One change at a time; same endpoint/server/hours (match hours).
2. Interleave ABAB blocks across evenings (or 15-min blocks for
   cable-vs-Wi-Fi). One before-week vs after-week confounds congestion.
3. ≥100 probes/side for a 3–5 ms claim; ≥300 for 2 ms. `ping -n 4`
   proves nothing.
4. Judge median + p95 + jitter + loss together.
5. Keep only if `network-ab` says **helped** (beyond bootstrap noise
   *and* a 3 ms practical floor). "Within noise" = revert. Unproven
   tweaks accumulate into superstition.
6. Journal before-state so undo is exact (the apply path does this).

## Myths (placebos and security cuts)

Full list with reasoning: `python -m wintune_next network-myths`.
Short version:

- **Nagle/TcpAckFrequency:** game traffic is UDP; Nagle is TCP-only.
- **NetworkThrottlingIndex/SystemResponsiveness:** background-traffic
  and CPU-reservation knobs; do not cap game UDP, can hurt.
- **DNS lowers match ping:** resolution happens before connecting.
- **TCP optimizer / latency-fix tools:** bundled placebos, fake
  before/after pings, sometimes malware-adjacent.
- **MTU folklore values:** small game packets don't care; only real
  fragmentation/blackhole faults matter, and those are measured.
- **Port forwarding/open NAT/CGNAT:** irrelevant to outbound
  client-server ping.
- **Gaming VPN always helps:** adds a hop; only wins against a
  genuinely bad ISP route, proven by traceroute + A/B.
- **Disable IPv6/firewall/Defender:** no per-packet cost to remove;
  real protection lost. Broken IPv6 is a fault to fix, not a tweak.
- **Faster plan = lower ping:** only via saturation headroom; SQM
  fixes queueing directly.
- **PC-side DSCP/QoS tags:** stripped/ignored beyond your router;
  prioritise where the queue is (router SQM).
- **8.8.8.8 ping = game ping:** anycast baseline, different city and
  peering possible. Probe the game endpoint.

## Integration into WinTune

1. Copy `lib/Network.ps1` → `lib\Network.ps1`; add `'Network'` to the
   module list and a `network` command → `Invoke-WTNetwork`
   (audit/suggestions read-only; probes/apply explicit).
2. Add the `network` section to `config\wintune.json` (schema already
   in `wintune_next/config.py` + `lib/Next.ps1`): endpoints with your
   Mumbai addresses, probe count, bufferbloat toggle.
3. Optional Python layer: `network-analyze` / `network-ab` /
   `network-myths` via the same wrapper pattern as `Invoke-WTNext`.
4. Background task idea (not built): evening probe session logged to
   `data\network-probes.csv`, drift alert if session grade drops —
   same pattern as Boot Tracker, with retention/rollups.
