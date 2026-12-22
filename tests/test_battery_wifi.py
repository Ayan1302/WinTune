"""Battery + Wi-Fi placement (v1.20.0): parsers, honesty, privacy.

No Windows needed: CIM/netsh/powercfg fixtures + injected runners.
Load-bearing promises pinned here:
- wear = full-charge vs design capacity; missing/zero firmware
  values degrade to "not reported", never invented numbers;
- desktop/no-battery is calm; drain estimates always carry limits;
- serial numbers are never collected (powercfg XML drops them);
- Wi-Fi sample argv is one fixed netsh command, no user input;
- SSID shows locally only: redacted sample, summary lines and
  history metrics never contain it (or spot labels / BSSID);
- bridge allowlist: battery check / wifi sample only, no params,
  wifi polling rate-limited server-side;
- dashboard degrade: copy-command + labelled demo without bridge.
"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from wintune_next.battery import (
    CIM_COMMAND, DRAIN_LIMITS, build_battery_audit, collect_battery,
    demo_audit as demo_battery, format_audit, health_verdict,
    parse_battery_cim, parse_battery_report_xml, summary_line)
from wintune_next.bridge import Bridge, BridgeError
from wintune_next.history import build_entry, drift_report
from wintune_next.wifi import (
    NETSH_ARGS, collect_wifi_sample, compare_spots, demo_sample,
    format_sample, parse_netsh_interfaces, redact_sample,
    signal_quality, summary_line as wifi_summary)

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")

CIM_JSON = json.dumps({
    "win32": [{"Name": "Internal Battery",
               "EstimatedChargeRemaining": 76, "BatteryStatus": 1,
               "EstimatedRunTime": 285, "DesignVoltage": 11400}],
    "static": [{"DesignedCapacity": 56000,
                "ManufactureName": "ExampleCorp",
                "DeviceName": "Internal Battery"}],
    "full": [{"FullChargedCapacity": 48720}],
    "cycle": [{"CycleCount": 412}],
    "status": [{"PowerOnline": False, "Charging": False,
                "Discharging": True, "RemainingCapacity": 37027,
                "ChargeRate": 0, "DischargeRate": 8200,
                "Voltage": 11200}],
})

POWERCfg_XML = """<?xml version="1.0"?>
<BatteryReport>
  <Batteries>
    <Battery>
      <Id>EXAMPLE-SERIAL-12345</Id>
      <Manufacturer>ExampleCorp</Manufacturer>
      <SerialNumber>SECRET-SERIAL-999</SerialNumber>
      <Chemistry>Li-ion</Chemistry>
      <DesignCapacity>56000</DesignCapacity>
      <FullChargeCapacity>48720</FullChargeCapacity>
      <CycleCount>412</CycleCount>
    </Battery>
  </Batteries>
</BatteryReport>
"""

NETSH_CONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Example Wireless Adapter
    GUID                   : 11111111-2222-3333-4444-555555555555
    Physical address       : aa:bb:cc:dd:ee:ff
    State                  : connected
    SSID                   : MyHomeNetwork
    BSSID                  : 11:22:33:44:55:66
    Network type           : Infrastructure
    Radio type             : 802.11ax
    Authentication         : WPA2-Personal
    Cipher                 : CCMP
    Connection mode        : Auto Connect
    Band                   : 5 GHz
    Channel                : 44
    Receive rate (Mbps)    : 866.7
    Transmit rate (Mbps)   : 866.7
    Signal                 : 72%
    Profile                : MyHomeNetwork
"""

NETSH_DISCONNECTED = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Example Wireless Adapter
    State                  : disconnected
"""

NETSH_NONE = ("There is no wireless interface on the system. "
              "The Wireless AutoConfig Service (wlansvc) is not "
              "running.")


def fake_proc(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class BatteryParserTests(unittest.TestCase):
    def test_cim_fixture_wear_cycles_charge_drain(self):
        audit = build_battery_audit(parse_battery_cim(CIM_JSON))
        self.assertEqual(audit["status"], "ok")
        b = audit["batteries"][0]
        self.assertEqual(b["health_pct"], 87.0)
        self.assertEqual(b["wear_pct"], 13.0)
        self.assertEqual(b["cycle_count"], 412)
        self.assertEqual(b["charge_pct"], 76)
        self.assertEqual(b["status"], "discharging")
        self.assertEqual(b["level"], "normal-wear")
        est = b["drain_estimate"]
        self.assertEqual(est["kind"], "time-left")
        self.assertAlmostEqual(est["hours"], 4.5, places=1)
        self.assertEqual(est["limits"], DRAIN_LIMITS)

    def test_cim_bare_objects_and_nulls_ps51_shapes(self):
        text = json.dumps({
            "win32": {"Name": "Battery",
                      "EstimatedChargeRemaining": 100,
                      "BatteryStatus": 3},
            "static": None, "full": None, "cycle": None,
            "status": {"PowerOnline": True, "Charging": False,
                       "Discharging": False}})
        audit = build_battery_audit(parse_battery_cim(text))
        b = audit["batteries"][0]
        self.assertEqual(b["status"], "fully charged")
        self.assertIsNone(b["health_pct"])
        self.assertEqual(b["level"], "unknown")
        self.assertIn("cannot estimate wear", b["verdict"])

    def test_zero_capacities_and_cycles_are_not_reported(self):
        raw = [{"design_mwh": 0, "full_charge_mwh": 0,
                "cycle_count": 0, "charge_pct": 50,
                "win32_status": 2}]
        b = build_battery_audit(raw)["batteries"][0]
        self.assertIsNone(b["health_pct"])
        self.assertIsNone(b["cycle_count"])
        self.assertIsNone(b["design_wh"])

    def test_new_battery_over_100_health_wear_floors_at_zero(self):
        raw = [{"design_mwh": 50000, "full_charge_mwh": 52000,
                "cycle_count": 3, "charge_pct": 100,
                "win32_status": 3}]
        b = build_battery_audit(raw)["batteries"][0]
        self.assertEqual(b["health_pct"], 104.0)
        self.assertEqual(b["wear_pct"], 0.0)
        self.assertEqual(b["level"], "good")

    def test_runtime_sentinel_never_shown_as_estimate(self):
        raw = [{"design_mwh": 50000, "full_charge_mwh": 45000,
                "charge_pct": 40, "win32_status": 1,
                "estimated_runtime_min": 71582788,
                "remaining_mwh": None, "discharge_rate_mw": None}]
        b = build_battery_audit(raw)["batteries"][0]
        self.assertIsNone(b["drain_estimate"])

    def test_charging_time_to_full_estimate(self):
        raw = [{"design_mwh": 50000, "full_charge_mwh": 50000,
                "charge_pct": 50, "win32_status": 6,
                "remaining_mwh": 25000, "charge_rate_mw": 25000,
                "charging": True, "power_online": True}]
        b = build_battery_audit(raw)["batteries"][0]
        self.assertEqual(b["status"], "charging")
        self.assertEqual(b["drain_estimate"]["kind"], "time-to-full")
        self.assertEqual(b["drain_estimate"]["hours"], 1.0)

    def test_no_battery_is_calm_desktop_state(self):
        audit = build_battery_audit([])
        self.assertEqual(audit["status"], "no-battery")
        self.assertIn("normal for a desktop", audit["message"])
        self.assertIn("nothing to fix", audit["message"])
        self.assertEqual(summary_line(audit),
                         "Battery: none found (normal for a desktop).")

    def test_health_verdict_thresholds(self):
        self.assertEqual(health_verdict(95)[0], "good")
        self.assertEqual(health_verdict(85)[0], "normal-wear")
        self.assertEqual(health_verdict(75)[0], "worn")
        self.assertEqual(health_verdict(60)[0], "replace")
        self.assertEqual(health_verdict(None)[0], "unknown")
        self.assertIn("Swollen", health_verdict(60)[1])

    def test_powercfg_xml_drops_serials(self):
        raw = parse_battery_report_xml(POWERCfg_XML)
        self.assertEqual(len(raw), 1)
        self.assertEqual(raw[0]["design_mwh"], 56000)
        audit = build_battery_audit(raw, source="powercfg")
        blob = json.dumps(audit)
        self.assertNotIn("SECRET-SERIAL", blob)
        self.assertNotIn("EXAMPLE-SERIAL", blob)
        self.assertNotIn("SerialNumber", CIM_COMMAND)

    def test_summary_line_numbers_only(self):
        audit = build_battery_audit(parse_battery_cim(CIM_JSON))
        line = summary_line(audit)
        self.assertIn("87%", line)
        self.assertIn("412 cycles", line)
        self.assertNotIn("ExampleCorp", line)
        self.assertNotIn("Internal Battery", line)
        self.assertIsNone(summary_line(demo_battery()))

    def test_format_audit_carries_caveats(self):
        text = format_audit(build_battery_audit(
            parse_battery_cim(CIM_JSON)))
        self.assertIn("rough, right-now estimate", text)
        self.assertIn("fuel gauge", text)
        self.assertIn("Nothing was changed", text)


class BatteryCollectTests(unittest.TestCase):
    def test_collect_via_cim_fixed_argv(self):
        calls = []

        def runner(argv, **kw):
            calls.append(argv)
            return fake_proc(CIM_JSON)

        audit = collect_battery(
            runner=runner,
            which=lambda n: "powershell.exe" if "powershell" in n
            else None)
        self.assertEqual(audit["status"], "ok")
        self.assertEqual(calls[0][1:4],
                         ["-NoProfile", "-NonInteractive", "-Command"])
        self.assertEqual(calls[0][4], CIM_COMMAND)

    def test_collect_desktop_cim_empty_no_powercfg(self):
        calls = []

        def runner(argv, **kw):
            calls.append(argv)
            return fake_proc(json.dumps(
                {"win32": [], "static": [], "full": [],
                 "cycle": [], "status": []}))

        audit = collect_battery(
            runner=runner, which=lambda n: n + ".exe")
        self.assertEqual(audit["status"], "no-battery")
        self.assertEqual(len(calls), 1)  # no slow powercfg detour

    def test_collect_powercfg_fallback_enriches_capacities(self):
        cim = json.dumps({
            "win32": [{"Name": "Battery",
                       "EstimatedChargeRemaining": 80,
                       "BatteryStatus": 2}],
            "static": [], "full": [], "cycle": [], "status": []})

        def runner(argv, **kw):
            if "powercfg" in argv[0]:
                Path(argv[-1]).write_text(POWERCfg_XML)
                return fake_proc("")
            return fake_proc(cim)

        audit = collect_battery(
            runner=runner, which=lambda n: n + ".exe")
        self.assertEqual(audit["source"], "cim+powercfg")
        self.assertEqual(audit["batteries"][0]["health_pct"], 87.0)
        self.assertEqual(audit["batteries"][0]["charge_pct"], 80)

    def test_collect_unavailable_without_windows_tools(self):
        audit = collect_battery(runner=lambda *a, **k: fake_proc(),
                                which=lambda n: None)
        self.assertEqual(audit["status"], "unavailable")
        self.assertIn("Nothing was changed", audit["message"])


class WifiParserTests(unittest.TestCase):
    def test_connected_fixture(self):
        s = parse_netsh_interfaces(NETSH_CONNECTED)
        self.assertTrue(s["connected"])
        self.assertEqual(s["signal_pct"], 72)
        self.assertEqual(s["band"], "5 GHz")
        self.assertEqual(s["channel"], 44)
        self.assertEqual(s["receive_mbps"], 866.7)
        self.assertEqual(s["quality"], "good")
        self.assertEqual(s["ssid"], "MyHomeNetwork")  # local only

    def test_bssid_and_mac_never_stored(self):
        blob = json.dumps(parse_netsh_interfaces(NETSH_CONNECTED))
        self.assertNotIn("11:22:33:44:55:66", blob)
        self.assertNotIn("aa:bb:cc:dd:ee:ff", blob)

    def test_disconnected_and_no_adapter_calm(self):
        s = parse_netsh_interfaces(NETSH_DISCONNECTED)
        self.assertEqual(s["status"], "disconnected")
        self.assertIn("Nothing was changed", s["message"])
        s = parse_netsh_interfaces(NETSH_NONE)
        self.assertEqual(s["status"], "no-wifi")
        self.assertIn("Ethernet is the best", s["message"])
        s = parse_netsh_interfaces("garbage with no fields")
        self.assertEqual(s["status"], "unavailable")

    def test_multiple_interfaces_connected_wins(self):
        text = NETSH_DISCONNECTED + "\n" + NETSH_CONNECTED
        s = parse_netsh_interfaces(text)
        self.assertTrue(s["connected"])
        self.assertEqual(s["signal_pct"], 72)

    def test_24ghz_overlapping_channel_guidance(self):
        text = (NETSH_CONNECTED.replace("5 GHz", "2.4 GHz")
                .replace("Channel                : 44",
                         "Channel                : 3"))
        s = parse_netsh_interfaces(text)
        joined = " ".join(s["guidance"])
        self.assertIn("crowded", joined)
        self.assertIn("1, 6 and 11", joined)

    def test_signal_quality_scale(self):
        self.assertEqual(signal_quality(90), "excellent")
        self.assertEqual(signal_quality(70), "good")
        self.assertEqual(signal_quality(55), "fair")
        self.assertEqual(signal_quality(40), "weak")
        self.assertEqual(signal_quality(10), "poor")
        self.assertEqual(signal_quality(None), "unknown")

    def test_redact_and_summary_hide_ssid(self):
        s = parse_netsh_interfaces(NETSH_CONNECTED)
        redacted = redact_sample(s)
        self.assertIsNone(redacted["ssid"])
        self.assertNotIn("MyHomeNetwork", json.dumps(redacted))
        line = wifi_summary(s)
        self.assertIn("72%", line)
        self.assertNotIn("MyHomeNetwork", line)
        self.assertNotIn("MyHomeNetwork",
                         format_sample(s, redact=True))
        self.assertIn("shown locally only", format_sample(s))

    def test_collect_fixed_argv_only(self):
        calls = []

        def runner(argv, **kw):
            calls.append(argv)
            return fake_proc(NETSH_CONNECTED)

        s = collect_wifi_sample(runner=runner,
                                which=lambda n: "netsh.exe")
        self.assertTrue(s["connected"])
        self.assertEqual(calls, [["netsh.exe", *NETSH_ARGS]])
        self.assertEqual(NETSH_ARGS,
                         ("wlan", "show", "interfaces"))

    def test_collect_missing_netsh_unavailable(self):
        s = collect_wifi_sample(runner=lambda *a, **k: fake_proc(),
                                which=lambda n: None)
        self.assertEqual(s["status"], "unavailable")


class WifiCompareTests(unittest.TestCase):
    def test_best_spot_and_gap(self):
        out = compare_spots([
            {"label": "Desk", "signal_pct": 54, "band": "5 GHz"},
            {"label": "Doorway", "signal_pct": 81, "band": "5 GHz"},
        ])
        self.assertEqual(out["best"]["label"], "Doorway")
        self.assertEqual(out["ranked"][1]["delta_vs_best"], -27.0)
        self.assertIn("probably real", " ".join(out["guidance"]))

    def test_within_noise_is_a_tie_not_a_winner(self):
        out = compare_spots([
            {"label": "Desk", "signal_pct": 70, "band": "5 GHz"},
            {"label": "Sofa", "signal_pct": 73, "band": "5 GHz"},
        ])
        self.assertIn("within noise", " ".join(out["guidance"]))

    def test_5ghz_nuance_against_stronger_24(self):
        out = compare_spots([
            {"label": "Desk", "signal_pct": 78, "band": "2.4 GHz"},
            {"label": "Doorway", "signal_pct": 70, "band": "5 GHz"},
        ])
        self.assertIn("less crowded", " ".join(out["guidance"]))

    def test_summary_hides_spot_labels_and_ssid(self):
        line = wifi_summary(spots=[
            {"label": "Mums bedroom", "signal_pct": 81,
             "band": "5 GHz"},
            {"label": "Desk", "signal_pct": 54, "band": "5 GHz"}])
        self.assertIn("81%", line)
        self.assertNotIn("Mums", line)
        self.assertNotIn("Desk", line)

    def test_empty_and_garbage_spots(self):
        out = compare_spots([{"label": "x"}, "junk", None])
        self.assertEqual(out["ranked"], [])
        self.assertIsNone(out["best"])


class BridgeAllowlistTests(unittest.TestCase):
    def make_bridge(self, **kw):
        return Bridge(Path(tempfile.mkdtemp()), "<html></html>",
                      executor=lambda req: {"ok": True},
                      elevated=False, **kw)

    def test_battery_check_read_only(self):
        audit = build_battery_audit(parse_battery_cim(CIM_JSON))
        bridge = self.make_bridge(battery_collector=lambda: audit)
        out = bridge.handle({"action": "battery", "phase": "check"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["kind"], "battery")
        for bad in ({"action": "battery", "phase": "apply"},
                    {"action": "battery", "phase": "check",
                     "params": {"path": "C:\\Windows"}},
                    {"action": "battery", "phase": "plan"}):
            with self.assertRaises(BridgeError):
                bridge.handle(bad)

    def test_wifi_sample_and_rate_limit_cache(self):
        calls = []

        def sampler():
            calls.append(1)
            return parse_netsh_interfaces(NETSH_CONNECTED)

        bridge = self.make_bridge(wifi_sampler=sampler)
        first = bridge.handle({"action": "wifi", "phase": "sample"})
        second = bridge.handle({"action": "wifi", "phase": "sample"})
        self.assertTrue(first["connected"])
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(len(calls), 1)  # polling floor enforced
        for bad in ({"action": "wifi", "phase": "apply"},
                    {"action": "wifi", "phase": "sample",
                     "params": {"ssid": "EvilNet"}},
                    {"action": "wifi", "phase": "connect"}):
            with self.assertRaises(BridgeError):
                bridge.handle(bad)


class HistoryIntegrationTests(unittest.TestCase):
    def test_battery_metrics_and_no_ssid_in_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "battery.json").write_text(json.dumps(
                build_battery_audit(parse_battery_cim(CIM_JSON))))
            (data / "network-audit.json").write_text(json.dumps({
                "wifi": {"connected": True, "ssid": "MyHomeNetwork",
                         "signal_pct": 72, "band": "5 GHz",
                         "channel": 44,
                         "receive_rate_mbps": 866.7}}))
            entry = build_entry(Path(tmp))
            metrics = entry["metrics"]
            self.assertEqual(metrics["battery_health_pct"], 87.0)
            self.assertEqual(metrics["battery_wear_pct"], 13.0)
            self.assertEqual(metrics["battery_cycle_count"], 412)
            self.assertEqual(metrics["wifi_channel"], 44)
            self.assertNotIn("MyHomeNetwork", json.dumps(entry))
            self.assertNotIn("ExampleCorp", json.dumps(entry))

    def test_battery_and_wifi_drift(self):
        def entry(health, signal):
            return {"timestamp": "2026-12-22T00:00:00+05:30",
                    "overall": {"score": 80, "grade": "B"},
                    "metrics": {"battery_health_pct": health,
                                "wifi_signal_pct": signal}}
        items = drift_report([entry(92, 85), entry(78, 55)])
        kinds = {(i["kind"], i["severity"]) for i in items}
        self.assertIn(("battery", "watch"), kinds)
        self.assertIn(("wifi", "info"), kinds)
        # Small wobble is not drift.
        items = drift_report([entry(90, 80), entry(87, 72)])
        self.assertFalse([i for i in items
                          if i["kind"] in ("battery", "wifi")])


class DashboardTests(unittest.TestCase):
    maxDiff = 0  # never dump the whole dashboard on failure
    def test_tabs_and_sections_exist(self):
        for needle in ('href="#battery"', 'href="#wifi"',
                       'id="sec-battery"', 'id="sec-wifi"',
                       'id="batteryBody"', 'id="wifiBody"'):
            self.assertIn(needle, DASHBOARD)

    def test_walkaround_polling_mark_stop(self):
        for needle in ("data-wifi-start", "data-wifi-stop",
                       "data-wifi-mark", "Mark this spot",
                       "Stop walk-around",
                       'bridgeCall({action:"wifi", phase:"sample"})',
                       "WIFI_POLL_MS = 3000",
                       "within noise"):
            self.assertIn(needle, DASHBOARD)

    def test_degrade_copy_command_and_labelled_demo(self):
        for needle in ("netsh wlan show interfaces",
                       "data-wifi-demo-start",
                       "labelled demo walk-around",
                       "Demo walk-around",
                       r".\\collect-battery.ps1",
                       "data-battery-refresh"):
            self.assertIn(needle, DASHBOARD)

    def test_ssid_privacy_copy_and_summary(self):
        self.assertIn("never put in the copied summary", DASHBOARD)
        self.assertIn("network name and spot", DASHBOARD)
        # Summary builder must not read the SSID field.
        summary = DASHBOARD.split("function wifiSummaryLine()")[1]
        summary = summary.split("function renderWifi()")[0]
        self.assertNotIn(".ssid", summary)

    def test_battery_verdict_and_caveats_in_dashboard(self):
        for needle in ("battery health (full-charge vs design",
                       "not reported",
                       "rough, right-now estimate",
                       "serial numbers are never",
                       "no battery"):
            self.assertIn(needle, DASHBOARD)

    def test_collectors_wired_into_launchers(self):
        self.assertTrue((ROOT / "collect-battery.ps1").is_file())
        wintune_ps1 = (ROOT / "WinTune.ps1").read_text(
            encoding="utf-8")
        self.assertIn("collect-battery.ps1", wintune_ps1)
        self.assertIn("data\\battery.json", wintune_ps1)
        launcher = (ROOT / "packaging" / "wintune_launcher.py"
                    ).read_text(encoding="utf-8")
        self.assertIn('"collect-battery.ps1"', launcher)
        self.assertIn('"data/battery.json"', launcher)


if __name__ == "__main__":
    unittest.main()
