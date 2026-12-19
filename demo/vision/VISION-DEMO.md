# WinTune Next vision demo (synthetic)

## Declarative plan
```
Plan: 6 change(s), 1 refused (protected), 3 already correct.
  ✗ defender.disable: False -> True  (protected by WinTune safety rules; not expressible)
  ~ gaming.disableGameBarCapture: False -> True
  ~ network.dns: ['192.168.1.1'] -> ['1.1.1.1', '9.9.9.9']
  ~ network.profile: 'Public' -> 'Private'
  ~ power.fastStartup: True -> False
  ~ power.plan: 'high-performance' -> 'balanced'
  ~ startup.disable: ['*ChatApp*'] -> ['*ChatApp*', '*MusicStreamer*']
```
Verify after apply: clean; idempotent re-plan changes: 0; undo restores original: True; crash rollback restores original: True.

## Budgets
Score: 2/9 budgets within SLO
- Boot time p95: p95 74.8s vs budget 70s -- BREACH (70.0% of 30 samples inside; top culprits: ChatApp).
- Idle RAM (10 min after boot): median 7882.3MB vs budget 7168MB -- BREACH (0.0% of 14 samples inside; top culprits: Browser).
- Idle CPU sustained: p95 2.6% vs budget 3% -- within budget (100.0% of 14 samples inside).
- Enabled startup entries: max 11.0entries vs budget 8entries -- BREACH (0.0% of 14 samples inside).
- Game endpoint median latency: median 21.4ms vs budget 35ms -- within budget (100.0% of 14 samples inside).
- Game endpoint jitter: p95 14.5ms vs budget 5ms -- BREACH (0.0% of 14 samples inside; top culprits: Wi-Fi retransmissions).
- Game endpoint packet loss: max 0.2% vs budget 0.1% -- BREACH (71.4% of 14 samples inside).
- Bufferbloat (+p95 under load): max 153.4ms vs budget 15ms (grade F) -- BREACH (0.0% of 7 samples inside; top culprits: GameUpdater upload).
- DPC latency p99 (where measurable): p95 535.1µs vs budget 500µs -- BREACH (85.7% of 7 samples inside).

## Idle footprint
Idle footprint 4935 MB across 13 processes; essential Windows floor 2260 MB; 415 MB is bloat-candidate and reversible via startup config.

## Bundle
Valid: True; diff to v2: {'config_changes': [], 'settings_changes': ["network.dns: ['1.1.1.1', '9.9.9.9'] -> ['9.9.9.9', '1.1.1.1']"], 'apps_added': ['Microsoft.VisualStudioCode'], 'apps_removed': [], 'refused_protected': []}

## Benchmark
Improvement proven on: boot_sec, game_jitter_ms, game_median_ms, idle_ram_mb.
- boot_sec: helped (median diff -17.8 s)
- game_jitter_ms: helped (median diff -7.8 ms)
- game_median_ms: helped (median diff -3.3 ms)
- idle_ram_mb: helped (median diff -958.9 MB)
