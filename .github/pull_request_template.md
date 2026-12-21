## What this changes

<!-- One or two sentences. Link the issue if there is one. -->

## Safety checklist (hard rules — see CONTRIBUTING.md)

- [ ] Does not disable Defender, firewall, Windows Update, or services
- [ ] No placebo tweak without A/B evidence attached
- [ ] Any mutation is dry-run by default, journal-first, with verified undo
- [ ] Read-only commands stay read-only
- [ ] No telemetry, cloud calls, or new runtime dependencies

## Tests

- [ ] `python -m unittest discover -s tests` passes
- [ ] New behaviour has a test
- [ ] Tested on real Windows hardware, or honestly noted as not yet
