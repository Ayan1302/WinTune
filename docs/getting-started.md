# Getting started

WinTune has two layers: a Python analytics/planning core that runs
anywhere, and PowerShell modules for Windows. Start with the demo — it's
synthetic data, read-only, and shows the whole idea in two minutes.

## 0. On your Windows laptop, no git needed (5 minutes)

1. Download `WinTune.exe` from the latest release on GitHub
   (Releases -> Assets). No Python install, no unzip, no admin.
   Honest note: the published exe may lag the code in this repo
   (v1.10.0 published; v1.24.1 code) -- the ZIP + `WinTune.bat`
   path below always has the newest dashboard.
2. **Double-click `WinTune.exe`.** That's it. Read-only checks run
   (network, memory/storage/processes, boot/startup, app updates
   list via winget, battery health), then your
   results dashboard opens in your browser with grades, headline
   verdict and calm fix cards already loaded. Nothing is applied,
   changed or uploaded. SmartScreen may warn because the exe is
   unsigned for now -- More info -> Run anyway, only if it came
   from this repo (see `exe-and-smartscreen.md`).
3. First visit, a 3-screen welcome (v1.18.0) explains WinTune
   in plain words -- what it does, nothing is deleted /
   measurement first, you approve every change
   (Preview -> Do it -> Undo). Skip it or tick "Don't show
   this again"; replay it any time from **Help / About**.
   Your results are already on the page below it -- the
   welcome never blocks them.
   The dashboard (calm editorial design since v1.14.0: tab views
   for Overview / What to do / All fixes / module detail, dark
   mode follows your system) shows calm fix cards for your findings plus the
   full "What WinTune can fix" catalogue (what/how/who/risk/undo
   for every fix, triggered or not). Fix cards have buttons --
   **Preview plan** (read-only scan, summary in the card), then
   **Apply** (journal-first, verified), then **Undo** -- for
   organise, duplicates quarantine, relocate, merge folders and
   the network fixes, no PowerShell needed. Keep the WinTune window open while
   using them; the buttons only exist in that tab, served from
   your own PC (127.0.0.1 + one-time token; a random website
   cannot trigger them -- see `dashboard-bridge.md`). The advanced
   copy-command stays on every card, and the actions menu (type
   `A` after the audit in plain-file mode, `WinTune.exe --actions`
   / `.\WinTune.ps1 -Actions`) still works with typed `APPLY`.
   `--no-bridge` / `-NoBridge` opens the plain file instead.
   Controlled Folder Access blocks are explained calmly -- never
   turn Defender/CFA off. Network fixes (DNS/profile/NIC) need
   administrator permission to apply: **Preview plan** still works,
   then the card offers **Reopen WinTune with permission** -- approve
   the Windows prompt and the same results dashboard reopens
   (audit is not re-run); preview and confirm again there, nothing
   changes before that second confirmation. Declining the prompt
   changes nothing. **Fix what's safe** (v1.13.0) batches the
   measured, reversible fixes behind one preview + one
   confirmation (one permission prompt for the group, per-fix
   journals, individual + Undo-all, honest before -> after proof);
   duplicates/relocate/startup/manual fixes are never batched. The
   copyable **short summary** at the top is redacted (no paths,
   usernames or IPs) and safe to share. The **App updates** tab
   (v1.19.0) lists outdated apps from winget (read-only); updating
   is Preview -> tick -> warnings -> confirm, one app at a time,
   never silent -- and honestly **not undoable by WinTune**
   (unknown-version/pinned apps excluded from one-click; see
   `app-updates.md`). The **Battery** tab (v1.20.0) shows wear
   (design vs full-charge capacity), cycles when reported, and
   charge -- desktops calmly show "no battery". The **Wi-Fi** tab
   is a walk-around mode: Start, carry the laptop, mark spots,
   compare signal honestly (under ~5 points apart is noise),
   Stop; your network name stays on the page only (see
   `battery-wifi.md`). The **Profile** tab (v1.21.0) exports your
   verified settings to a redacted `wintune.json` for a new
   laptop and imports one with preview -> tick -> apply -> undo
   (settings only, not a PC clone; see
   `declarative-profile.md`). **Check for updates** (v1.22.0) is
   opt-in: click it (or tick automatic) and WinTune asks GitHub
   only for the latest release number, caches the answer 24 hours,
   and shows a banner link if newer -- it never downloads or
   installs anything (see `update-check.md`).
4. Privacy: the results dashboard/files describe your machine
   (file names, Wi-Fi name, process names) -- read before sharing.

Alternative ZIP path: install Python 3.10+ from python.org (tick
"Add python.exe to PATH"), Download ZIP from the green **Code**
button, unzip (e.g. `C:\WinTune`), double-click `WinTune.bat`.

Advanced/manual: open PowerShell in the folder,
`Set-ExecutionPolicy -Scope Process Bypass`, run
`.\collect-results.ps1`, `.\collect-memory-storage.ps1`,
`.\collect-boot.ps1`, then double-click `dashboard.html` and drop
the results files in.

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
