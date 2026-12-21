# Getting started

WinTune has two layers: a Python analytics/planning core that runs
anywhere, and PowerShell modules for Windows. Start with the demo — it's
synthetic data, read-only, and shows the whole idea in two minutes.

## 0. On your Windows laptop, no git needed (5 minutes)

1. On GitHub, click the green **Code** button -> **Download ZIP**, and
   unzip it somewhere simple (e.g. `C:\WinTune`).
2. Open **Windows PowerShell** inside that folder and run:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\collect-results.ps1
   ```

3. It runs the Python tests, a read-only network audit, an idle latency
   probe, the bufferbloat test (type `skip` to skip it) and the Python
   analysis of your real probes, writing everything to `results.txt`.
   Read-only: nothing is applied or changed. Requires Python 3.10+
   from python.org ("Add python.exe to PATH" ticked).

4. **See what it means:** double-click `dashboard.html` in the
   WinTune folder and drag in `results.txt` (plus
   `memory-storage-results.txt` from `collect-memory-storage.ps1`
   and any `data\` audit files). Grades, charts and ranked fixes,
   parsed entirely in your browser — nothing is uploaded. The
   results files describe your machine (file names, Wi-Fi network
   name, process names), so read them before sharing with anyone.

The PowerShell modules are standalone: dot-sourcing any one of them
(e.g. `. .\lib\Network.ps1`) auto-loads `lib\Common.ps1` and any
sibling modules it needs.

## 1. Run the demo (any OS)

Requires Python 3.10+. No third-party dependencies.

```bash
git clone https://github.com/Ayan1302/WinTune.git wintune-next
cd wintune-next

python -m wintune_next demo --dir demo          # boot/memory story + dashboard
open demo/dashboard.html                        # or double-click the file
python -m wintune_next network-demo             # bufferbloat story
open demo/network/network-dashboard.html
python -m wintune_next vision-demo              # declarative/budgets/bundle/idle
cat demo/vision/VISION-DEMO.md
python -m wintune_next network-myths            # placebo tweaks, debunked
python -m unittest discover -s tests -v         # unit tests
```

What to look for: the demo boots regress from ~52 s to ~70 s when two apps
start auto-launching, one app leaks ~220 MB/day, and evening network
latency collapses under load (bufferbloat grade F). Every finding comes
with evidence and a ranked, safety-filtered recommendation — and zero
registry placebos. Pre-generated outputs are committed under
[`../demo/`](../demo/) if you'd rather just look.

## 2. Pick a config

Copy an example and make it yours:

```bash
cp examples/balanced.json wintune.json
python -m wintune_next validate --config wintune.json
python -m wintune_next profile  --config wintune.json --name gaming   # diff preview
```

`balanced`, `gaming` and `battery` examples are explained in
[`../examples/README.md`](../examples/README.md). Validation is strict:
unknown keys are errors (typos must be loud), `startup.keep` always beats
`startup.disable`, and power plans must be real plan names. Named profiles
are small deltas deep-merged over your base config — preview the diff
before switching.

## 3. Measure your real machine (Windows)

PowerShell modules live in [`../lib/`](../lib/). Everything read-only
first; anything that can change the system is dry-run by default and needs
an explicit `-Apply`.

```powershell
. .\lib\Next.ps1
. .\lib\Network.ps1

Test-WTConfig (Get-Content .\wintune.json -Raw | ConvertFrom-Json)  # validate first; empty = OK
Export-WTStartupJson                      # startup entries -> JSON for analysis

Invoke-WTNetwork -BenchmarkDns            # read-only network audit
Invoke-WTNetworkProbe -Count 100 -Load idle
Invoke-WTBufferbloatTest                  # idle vs loaded latency
Export-WTNetworkAudit -BenchmarkDns       # JSON for the Python side
```

Then analyse with Python (on Windows or anywhere the files can reach):

```bash
python -m wintune_next analyze   --boots data/boots.csv
python -m wintune_next recommend --boots data/boots.csv --memory data/memory.csv \
    --startup data/startup.json --config wintune.json
python -m wintune_next network-analyze --probes data/network-probes.csv \
    --audit data/network-audit.json --html network.html
python -m wintune_next dashboard --boots data/boots.csv --memory data/memory.csv \
    --startup data/startup.json --config wintune.json --out my-dashboard.html
```

For gaming, add your endpoints to `network.endpoints` in the config
(`"valorant-mumbai=<address>"` from the in-game net graph — addresses
rotate, never hardcode them) and read the
[network guide](network-guide.md) / [NETWORK.md](../NETWORK.md).

## 4. Apply — plan, journal, verify, undo

Only after measurement says a change is worth it:

```powershell
# Example: one reversible network change. Preview first.
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9          # dry-run
Invoke-WTNetworkApply -Change DnsServers -DnsServers 1.1.1.1,9.9.9.9 -Apply   # journal-first
Undo-WTNetworkApply                                                          # verified restore
```

The declarative path (`lib/Declarative.ps1`, `python -m wintune_next plan`)
generalises this: plan shows the exact diff, apply writes the journal
before the first mutation, verifies afterwards, and undo restores from the
journal. Re-running on a converged machine is a no-op. Fresh-install
bootstrap from a bundle is likewise dry-run by default:

```powershell
. .\lib\Bootstrap.ps1
Invoke-WTBootstrap -BundlePath .\bundle.json            # plan only
Invoke-WTBootstrap -BundlePath .\bundle.json -Apply     # execute (admin)
```

## 5. Keep it honest

- Set [performance budgets](../VISION.md) (boot, idle, jitter…) and let
  breaches — with culprit attribution — choose the next optimisation.
- A/B every tweak (`python -m wintune_next network-ab` for network
  changes). "Within noise" means revert it.
- Watch drift: actual vs desired state, severity-ranked.
- Share reports only after redaction:
  `python -m wintune_next report ... --redact --out report.json`.

## Before you trust it on Windows

The Python core is fully unit-tested. The PowerShell modules have Pester
suites but need their first full run on real Windows hardware — run
`Invoke-Pester .\tests\Common.Tests.ps1, .\tests\Next.Tests.ps1, .\tests\Network.Tests.ps1, .\tests\Safety.Tests.ps1` and
dry-run every apply path before using `-Apply`. See
[safety](safety.md) and the README's "Honest limitations".
