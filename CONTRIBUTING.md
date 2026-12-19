# Contributing to WinTune Next

Thanks for helping. WinTune's whole value is trust: it optimises Windows
without breaking it, and proves every claim with measurement. Contributions
are welcome **within the safety lines below — they are hard rules, not
preferences.** A pull request that crosses one will be declined however
well-written it is.

## Hard rules (non-negotiable)

1. **Never disable Defender, the firewall, or Windows Update.** No code,
   config option, recommendation or doc may do this, suggest it, or make it
   easier. Same for disabling services and mass-uninstalling apps
   ("debloat lists"). The recommender's protected-item filter exists for
   this reason; do not weaken it.
2. **No placebo tweaks without A/B evidence.** Registry folklore (Nagle /
   `TcpAckFrequency`, `NetworkThrottlingIndex`, `SystemResponsiveness`,
   TCP "optimizers", MTU magic values, DNS-lowers-ping, …) is debunked in
   [NETWORK.md](NETWORK.md) and [docs/faq.md](docs/faq.md) and hard-filtered
   from recommendations. To propose any tweak, bring an A/B result:
   interleaved blocks, enough samples to beat noise (≥100 probes/side for a
   3–5 ms network claim), judged by the project's verdict functions, with a
   practical-effect floor — not just statistical significance. "Within
   noise" means the tweak does not ship.
3. **Journal-first + verified undo for any mutation.** Before-state is
   written to disk *before* the first change, updated as changes land, and
   undo verifies the machine matches the journal afterwards. A crash
   mid-apply must be recoverable. No mutation path may exist without this.
4. **Dry-run by default.** Anything that can change the system previews by
   default and requires an explicit opt-in (`-Apply`) to execute. Read-only
   commands must stay read-only (no side effects on read paths).
5. **Measure first.** New optimisations need a measurement motivating them
   and a budget or benchmark that can show whether they helped. No fake
   before/after numbers; sample counts next to every claim.
6. **Config is validated loudly.** New config keys go in the schema
   (`wintune_next/config.py` and the PowerShell mirror in `lib/Next.ps1`);
   unknown keys stay errors. Game/server endpoints are config, never
   hardcoded addresses.
7. **No telemetry, no cloud, no account.** Reports are local files.
   Anything shareable must pass through redaction and secret validation.
8. **Tests are required.** New behaviour needs tests; bug fixes need a
   regression test. Safety filters (protected items, placebo myths) must
   keep their tests green — if your change makes one fail, the change is
   wrong, not the test.

## Dev setup

Python core (any OS, Python 3.10+, standard library only — keep it that way):

```bash
git clone https://github.com/Ayan1302/WinTune2.git wintune-next
cd wintune-next
python -m unittest discover -s tests -v     # must stay green
python -m wintune_next demo --dir demo      # regenerate demo outputs
python -m wintune_next network-demo
python -m wintune_next vision-demo
```

PowerShell modules (Windows, Windows PowerShell 5.1 or PowerShell 7):

```powershell
Install-Module Pester -Force -Scope CurrentUser -MinimumVersion 5.0
Install-Module PSScriptAnalyzer -Force -Scope CurrentUser
Invoke-Pester .\tests\Next.Tests.ps1, .\tests\Network.Tests.ps1
Invoke-ScriptAnalyzer -Path . -Recurse -Severity Error,Warning `
    -ExcludeRule PSAvoidUsingWriteHost
```

Notes:

- If the Python and PowerShell implementations of the same logic ever
  disagree, Python wins — fix the PowerShell side.
- The version's single source of truth is `wintune_next/__init__.py`.
  Don't hardcode version strings elsewhere.
- Video renders (`video/*.mp4` etc.) are git-ignored and ship as GitHub
  release assets; only scripts under `video/` are tracked.
- Runtime state (`data/`, `backups/`, journals, logs) is machine-local and
  git-ignored. Never commit real machine data; use synthetic fixtures and
  redact anything derived from a real machine.

## Making a change

1. Open an issue first for anything beyond a small fix — especially new
   mutations, new config keys, or anything touching the safety filters —
   so the measurement and undo design can be agreed before code.
2. Keep changes small and single-purpose. Match the existing style:
   plain-language explanations in output, honest labels ("within noise",
   "proxy measurement"), no promised savings from overlapping culprit
   seconds.
3. Update docs in the same PR when behaviour changes (README, `docs/`,
   `NETWORK.md` / `VISION.md` as relevant) and add a `CHANGELOG.md` entry
   under an "Unreleased" heading.

## PR checklist

- [ ] No hard rule above is crossed (Defender/firewall/Update untouched,
      services never disabled, nothing mass-uninstalled).
- [ ] Any new tweak ships with A/B evidence that beats noise, or is
      clearly labelled experimental and off by default.
- [ ] Any mutation is dry-run by default, journal-first, and has a
      verified undo — with tests for apply, undo, and crash/rollback.
- [ ] Python tests pass: `python -m unittest discover -s tests -v`.
- [ ] PowerShell changes: Pester suites pass on Windows and
      PSScriptAnalyzer reports no errors (say so in the PR; if you can't
      run Windows, say that instead — don't claim it).
- [ ] New/changed config keys are in both schemas (Python + PowerShell)
      and example configs still validate.
- [ ] Docs and `CHANGELOG.md` updated.
- [ ] No real machine data, secrets, or video binaries committed.

## Licence

By contributing, you agree your contributions are licensed under the MIT
licence in [LICENSE](LICENSE).
