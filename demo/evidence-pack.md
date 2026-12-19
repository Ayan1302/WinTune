# Network evidence pack

> **SYNTHETIC DEMO DATA** -- generated sample numbers showing the format. Do not send this to an ISP.

## Summary

**Problem starts inside the house: fix the local link first.**

- Primary suspect: `local-link`
- ISP escalation warranted: no
- Samples: 8400 (2026-12-05T15:00:00 to 2026-12-18T21:13:00)
- Medium: wifi

### Why

- Gateway idle jitter/loss shows the problem starts inside the house.
- Bufferbloat grade F (+188.3 ms p95 under load, cloudflare-dns): home queueing under household load, with background upload from GameUpdater, CloudBackup. Fix is SQM (CAKE/fq_codel) on the router and/or capping the uploader -- not an ISP line fault, and not claimed as one.

### What we are asking

No ISP action requested yet: the evidence localises the problem inside the home. Fix the local link and enable SQM / cap the background uploader for the bufferbloat above, then re-measure with the same endpoints and hours.

### What we are NOT claiming

- We do not attribute in-home Wi-Fi/cable jitter to the ISP.

## Gateway localisation (in-home link)

Gateway idle is NOT clean (median 4.1 ms, p95 30.6 ms, jitter 5.7 ms, loss 0.18%, n=1120): delay/loss appears inside the house (Wi-Fi/cable/router) before the ISP path starts. Fix the local link first -- Ethernet, AP placement/channel -- then re-measure.

## Endpoints: idle vs loaded

| Endpoint | Idle | Loaded |
|---|---|---|
| cloudflare-dns | median 14 ms, p95 16.9 ms, jitter 1.9 ms, loss 0%, n=1120 | median 97.5 ms, p95 205.2 ms, jitter 47.5 ms, loss 1.43%, n=560 |
| cs2-mumbai | median 21 ms, p95 24.5 ms, jitter 2.6 ms, loss 0%, n=1120 | median 102.7 ms, p95 207.8 ms, jitter 46.3 ms, loss 2.68%, n=560 |
| gateway | median 4.1 ms, p95 30.6 ms, jitter 5.7 ms, loss 0.18%, n=1120 | median 4.2 ms, p95 46.7 ms, jitter 10.3 ms, loss 0.36%, n=560 |
| valorant-mumbai | median 19.1 ms, p95 22.7 ms, jitter 2.4 ms, loss 0%, n=1120 | median 101.7 ms, p95 201.5 ms, jitter 47.1 ms, loss 2.14%, n=560 |
| valorant-singapore | median 51.9 ms, p95 59.3 ms, jitter 5 ms, loss 0%, n=1120 | median 133.3 ms, p95 236.2 ms, jitter 45.5 ms, loss 1.96%, n=560 |

## Bufferbloat (latency under load)

Worst endpoint **cloudflare-dns**: grade **F**, p95 16.9 ms idle -> 205.2 ms loaded (+188.3 ms). Loaded latency measures queueing when the link is saturated. It diagnoses bufferbloat/SQM need; by itself it does not incriminate the ISP.

## Evening degradation (19:00-23:59 vs rest of day)

Evening: median 20 ms, p95 56.2 ms, jitter 19.4 ms, loss 0%, n=2240. Rest of day: median 20.1 ms, p95 55.6 ms, jitter 19.2 ms, loss 0%, n=2240. Delta: median -0.1 ms, p95 +0.6 ms.

## Background traffic observed

- GameUpdater: up 17.5 Mbps, down 2.0 Mbps (evenings 19:00-23:00) -- household load we control; listed for honesty, not as an ISP claim.
- CloudBackup: up 3.0 Mbps, down 0.2 Mbps (evenings) -- household load we control; listed for honesty, not as an ISP claim.
- Browser: up 0.4 Mbps, down 6.0 Mbps (evenings) -- household load we control; listed for honesty, not as an ISP claim.

## Traceroute: valorant-mumbai (synthetic example)

| Hop | Host | Median |
|---|---|---|
| 1 | <gateway> | 2 ms |
| 2 | <gateway> | 9 ms |
| 3 | Request timed out. | no reply |
| 4 | example-mumbai.isp.net (203.0.113.9 | 21 ms |

- Hop(s) [3] did not answer ICMP. That usually means rate-limiting/filtering at that router, not that traffic dies there -- later hops answering proves forwarding works. We do not claim otherwise.
- No single hop adds a large sustained step; latency accumulates gradually, which points away from one bad peering hop.

## Methodology and caveats

- ICMP probes are a proxy for UDP game traffic: comparisons (idle vs loaded, evening vs day, gateway vs external) are trustworthy, single absolute values are approximate.
- Medians/p95/jitter (mean absolute successive difference) and loss are reported with sample counts; no claim rests on a handful of pings.
- Evening = 19:00-23:59 local time as logged.
- Bufferbloat grade from loaded-vs-idle p95 delta: A <5 ms, B <15, C <30, D <60, F >=60.

## Next measurement step

- Re-probe after any change with the same endpoints/hours and A/B the result before claiming it helped.

_Generated 2026-12-19T04:56:32 by WinTune Next (local file; nothing was sent anywhere)._
