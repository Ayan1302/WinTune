# Network guide (condensed)

For CS2/Valorant and anything else where the connection *is* the game.
This is the short version — the full guide, with router/SQM detail,
CGNAT reality, the ISP evidence pack and the A/B protocol, is
[NETWORK.md](../NETWORK.md). Myths are also collected in [faq.md](faq.md).

## What actually decides how games feel

1. **Jitter and loss, not headline ping.** Steady 45 ms beats 25 ms
   spiking to 120 ms. Judge by median + p95 + jitter + loss together.
2. **Latency under load (bufferbloat).** A match uses well under 1 Mbps;
   it suffers when bulk traffic fills an oversized queue in your
   router/ISP equipment. "Speed test fine, match rubber-bands" — fixable
   with SQM at any plan speed.
3. **The local link.** Wi-Fi retransmissions and contention add jitter no
   setting removes. Ethernet deletes the whole category.
4. **Routing/geography.** Bengaluru→Mumbai should be ~15–30 ms,
   Bengaluru→Singapore ~45–65 ms. If Mumbai measures worse than Singapore,
   ISP peering is the story — server choice and escalation are the levers.

## Measure first

```powershell
. .\lib\Network.ps1
Invoke-WTNetwork -BenchmarkDns                 # read-only audit
Invoke-WTNetworkProbe -Count 100 -Load idle    # latency / jitter / loss
Invoke-WTBufferbloatTest                       # idle vs saturated link
Export-WTNetworkAudit -BenchmarkDns            # JSON for Python
```

```bash
python -m wintune_next network-demo            # synthetic story first
python -m wintune_next network-analyze --probes data/network-probes.csv \
    --audit data/network-audit.json --html network.html
python -m wintune_next network-ab --before before.csv --after after.csv
python -m wintune_next network-myths
```

Game endpoints come from config (`network.endpoints`, e.g.
`"valorant-mumbai=<address>"` from the in-game net graph) — never
hardcoded, because addresses rotate. ICMP is a proxy for UDP game
traffic: comparisons (idle vs loaded, evening vs day, A vs B) are the
trustworthy signal, not any single absolute number.

## Ranked fixes

1. **SQM on the router (CAKE/fq_codel)** — the biggest win when loaded
   latency is bad. Shape to ~90% of measured throughput, re-test, tune in
   5% steps. Costs ~10% peak throughput by design. Details and ISP-router
   workarounds: [NETWORK.md](../NETWORK.md).
2. **Ethernet; if Wi-Fi, do it properly** — Cat5e+, 1 Gbps negotiated;
   else 5 GHz, line of sight, least-congested channel, wired mesh
   backhaul.
3. **Stop self-inflicted upload saturation** — cap/schedule updaters,
   cloud backup and Delivery Optimisation peer sharing outside match
   hours (never disable Windows Update/Defender).
4. **Server and route choice** — probe Mumbai vs Singapore at match
   hours; traceroute tromboning is ISP-escalation evidence. A gaming VPN
   only if it demonstrably fixes a bad route, A/B-proven.
5. **NIC settings** — report, A/B one at a time, revert if within noise.
   Defaults are right for almost everyone.
6. **DNS** — benchmark resolvers for menu/login snappiness, honestly
   labelled: expect **zero** change to in-game ping.

The only network changes WinTune will apply are DNS servers, home network
profile and NIC power saving — dry-run by default, journal-first, verified
undo (`Invoke-WTNetworkApply` / `Undo-WTNetworkApply`).

## Prove it

One change at a time, interleaved ABAB blocks at match hours, ≥100
probes/side for a 3–5 ms claim. Keep a change only if `network-ab` says
**helped** (beyond bootstrap noise *and* a 3 ms practical floor).
"Within noise" = revert. Unproven tweaks accumulate into superstition.

## Not fixes

Nagle/`TcpAckFrequency`, `NetworkThrottlingIndex`, TCP optimizers, MTU
folklore, port forwarding/CGNAT "fixes", disabling IPv6/firewall/Defender,
faster-plan-equals-lower-ping. Reasoning for each:
[NETWORK.md](../NETWORK.md) (Myths) and [faq.md](faq.md).
