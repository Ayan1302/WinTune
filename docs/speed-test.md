# Live speed test

Plain question it answers: **how fast is my internet right now,
and is it good for gaming and streaming?**

## How to run it

- Dashboard: **Test my speed** on the first (Simple) screen, or
  under **More details → Wi-Fi**. Live progress, **Stop test**
  any time.
- PowerShell, in the WinTune folder:
  `.\wintune-cli.ps1 speed`
  Past tests: `.\wintune-cli.ps1 speed -History`

## What it measures

1. **Ping** — how long a tiny request takes to go there and
   back, in milliseconds. Lower is better.
2. **Wobble (jitter)** — how much the ping jumps around.
   Games feel wobble more than raw speed.
3. **Download** — Mbps coming to you (streaming, downloads).
4. **Upload** — Mbps going out (video calls, sending files).

The verdict is in plain words for gaming, streaming and calls.
Honest point WinTune repeats: **a faster plan does not fix
lag** — ping and wobble do that, and a cable or 5 GHz closer
to the router usually beats paying for more Mbps.

## Privacy and data use

- Only **empty test data** (zero bytes made in memory) is
  sent and received — about **35 MB** per test. On a metered
  connection, that counts like any download.
- No files, no Wi-Fi name, no username, nothing personal.
  The test server sees your IP address, like any website,
  because it has to send the data back.
- Results are saved **on this PC only** in
  `backups\speed\speed.json` (numbers and time only), so
  WinTune can compare a new test with the median of your
  usual tests instead of judging from one snapshot.
  Nothing is uploaded.

## Which server?

Default is Cloudflare's public speed-test service
(`speed.cloudflare.com`), the same backend as visiting that
site in a browser. To use another compatible server, set the
`WINTUNE_SPEED_ENDPOINT` environment variable to its https
address (or `--endpoint` on the Python CLI). The dashboard
deliberately cannot choose a server — only you, on the PC,
can. Non-https addresses are refused (localhost excepted,
for testing).

## Honest limits

- One test is a snapshot. Evening congestion, other people
  on the Wi-Fi, and distance to the test server all move
  the number. Test at different times; the median compare
  is the honest picture.
- This measures your connection to the internet, not your
  ping to a specific game server. For CS2/Valorant, the
  network audit's latency/jitter probes and the in-game
  net graph are the closer measure.
- Wi-Fi vs cable: if the test is slow on Wi-Fi, try once
  with a cable. A big jump means placement/band, not plan.
