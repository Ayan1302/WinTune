"""Tests for wintune_next.journal -- Phase 1 safety/correctness.

The properties under test are the IDEAS.md critique #1/#2/#3 fixes:
journal written BEFORE mutation, crash mid-apply is recoverable from
the journal alone, undo restores *and verifies*, protected paths are
refused before anything is touched, and re-apply is idempotent.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from wintune_next import journal as J


class SimulatedCrash(BaseException):
    """Power loss / kill: deliberately NOT an Exception, so no
    rollback handler runs -- exactly like a real crash."""


def changes(*pairs):
    return [{"path": p, "after": v} for p, v in pairs]


class JournalConstructionTests(unittest.TestCase):
    def test_entry_records_intent_prior_and_undo(self):
        entry = J.make_entry("power.plan", "balanced", "high-performance")
        self.assertEqual(entry["kind"], "update")
        self.assertEqual(entry["before"], "balanced")
        self.assertEqual(entry["after"], "high-performance")
        self.assertEqual(entry["undo"], {
            "path": "power.plan", "value": "balanced", "exists": True})
        self.assertEqual(entry["state"], "pending")
        self.assertFalse(entry["landed"])

    def test_create_entry_undo_deletes(self):
        entry = J.make_entry("dns.servers", None, ["1.1.1.1"],
                             before_exists=False)
        self.assertEqual(entry["kind"], "create")
        self.assertFalse(entry["undo"]["exists"])

    def test_illegal_entry_transition_refused(self):
        journal = J.new_journal(changes(("power.plan", "x")))
        with self.assertRaises(J.JournalError):
            J.set_entry_state(journal, 0, "verified")  # never landed
        with self.assertRaises(J.JournalError):
            J.set_entry_state(journal, 0, "undone")

    def test_duplicate_paths_refused(self):
        problems = J.validate_changes(
            changes(("power.plan", "a"), ("power.plan", "b")))
        self.assertTrue(any("duplicate" in p for p in problems))

    def test_journal_paths_are_unique(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {J.new_journal_path(tmp) for _ in range(50)}
        self.assertEqual(len(paths), 50)


class ProtectedRefusalTests(unittest.TestCase):
    PROTECTED = [
        "defender.realtime", "firewall.enabled", "windowsupdate.policy",
        "services.wuauserv.startmode", "network.nagle",
        "network.networkthrottlingindex",
    ]

    def test_protected_paths_detected(self):
        for path in self.PROTECTED:
            self.assertTrue(J.is_protected_path(path), path)
        self.assertFalse(J.is_protected_path("power.plan"))

    def test_apply_refuses_protected_before_touching_state_or_disk(self):
        state = {"power": {"plan": "balanced"}}
        original = copy.deepcopy(state)
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            with self.assertRaises(J.ProtectedPathError):
                J.apply_changes(
                    state,
                    changes(("power.plan", "high-performance"),
                            ("defender.realtime", False)),
                    journal_path=journal_path)
            self.assertFalse(journal_path.exists())
        self.assertEqual(state, original)


class ApplyTests(unittest.TestCase):
    def test_journal_written_before_first_mutation(self):
        """The setter itself inspects the journal file at mutation
        time: it must already exist, say 'applying', and contain the
        before-state of every entry (critique #1)."""
        state = {"power": {"plan": "balanced"}, "gaming": {"gameMode": False}}
        seen = {}

        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"

            def setter(path, value, exists):
                on_disk = json.loads(journal_path.read_text())
                seen.setdefault("status_at_first_mutation", on_disk["status"])
                seen.setdefault("entries_at_first_mutation",
                                copy.deepcopy(on_disk["entries"]))
                J._dict_set(state, path, value, exists)

            journal = J.apply_changes(
                state,
                changes(("power.plan", "high-performance"),
                        ("gaming.gameMode", True)),
                journal_path=journal_path, setter=setter)

            self.assertEqual(seen["status_at_first_mutation"], "applying")
            befores = {e["path"]: e["before"]
                       for e in seen["entries_at_first_mutation"]}
            self.assertEqual(befores, {"power.plan": "balanced",
                                       "gaming.gameMode": False})
            self.assertEqual(journal["status"], "applied")
            on_disk = J.read_journal(journal_path)
            self.assertEqual(on_disk["status"], "applied")
            self.assertTrue(all(e["state"] == "verified"
                                for e in on_disk["entries"]))
        self.assertEqual(state["power"]["plan"], "high-performance")

    def test_prior_state_measured_not_trusted_from_caller(self):
        state = {"power": {"plan": "balanced"}}
        journal = J.apply_changes(state, [{
            "path": "power.plan", "after": "power-saver",
            "before": "caller-lied"}])
        self.assertEqual(journal["entries"][0]["before"], "balanced")

    def test_dry_run_mutates_nothing_and_writes_nothing(self):
        state = {"power": {"plan": "balanced"}}
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            journal = J.apply_changes(
                state, changes(("power.plan", "high-performance")),
                journal_path=journal_path, dry_run=True,
                setter=lambda *a: calls.append(a))
            self.assertFalse(journal_path.exists())
        self.assertEqual(calls, [])
        self.assertEqual(state["power"]["plan"], "balanced")
        self.assertEqual(journal["status"], "planned")
        self.assertEqual(journal["entries"][0]["before"], "balanced")

    def test_idempotent_reapply_is_noop(self):
        state = {"power": {"plan": "balanced"}}
        wanted = changes(("power.plan", "high-performance"))
        J.apply_changes(state, wanted)
        calls = []
        journal = J.apply_changes(
            state, wanted, setter=lambda *a: calls.append(a))
        self.assertEqual(calls, [])
        self.assertEqual(journal["entries"][0]["state"], "skipped-noop")
        self.assertEqual(journal["status"], "applied")
        self.assertEqual(state["power"]["plan"], "high-performance")

    def test_create_then_undo_removes_key(self):
        state = {}
        journal = J.apply_changes(state, changes(("dns.servers", ["9.9.9.9"])))
        self.assertEqual(state, {"dns": {"servers": ["9.9.9.9"]}})
        J.undo_journal(state, journal)
        self.assertEqual(state, {"dns": {}})

    def test_delete_change(self):
        state = {"startup": {"spotify": True}}
        journal = J.apply_changes(state, [{
            "path": "startup.spotify", "after": None,
            "after_exists": False}])
        self.assertEqual(journal["entries"][0]["kind"], "delete")
        self.assertNotIn("spotify", state["startup"])
        J.undo_journal(state, journal)
        self.assertEqual(state["startup"]["spotify"], True)

    def test_setter_failure_rolls_back_landed_entries(self):
        state = {"a": 1, "b": 2, "c": 3}
        original = copy.deepcopy(state)

        def setter(path, value, exists):
            if path == "c":
                raise RuntimeError("disk said no")
            J._dict_set(state, path, value, exists)

        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            with self.assertRaises(RuntimeError):
                J.apply_changes(state, changes(("a", 10), ("b", 20), ("c", 30)),
                                journal_path=journal_path, setter=setter)
            on_disk = J.read_journal(journal_path)
        self.assertEqual(state, original)
        self.assertEqual(on_disk["status"], "rolled-back")
        states = {e["path"]: e["state"] for e in on_disk["entries"]}
        self.assertEqual(states, {"a": "undone", "b": "undone", "c": "undone"})

    def test_partial_setter_failure_is_rolled_back(self):
        """Setter lands the value, then raises: entry must still be
        in rollback scope."""
        state = {"a": 1}

        def setter(path, value, exists):
            J._dict_set(state, path, value, exists)
            raise RuntimeError("died after landing")

        with self.assertRaises(RuntimeError):
            J.apply_changes(state, changes(("a", 99)), setter=setter)
        self.assertEqual(state, {"a": 1})

    def test_verification_failure_rolls_back(self):
        """Setter silently does the wrong thing for the intended
        value; read-back catches it and rollback restores before."""
        state = {"power": {"plan": "balanced"}}

        def lying_setter(path, value, exists):
            if value == "high-performance":
                value = "something-else"
            J._dict_set(state, path, value, exists)

        with self.assertRaises(J.VerificationError):
            J.apply_changes(state, changes(("power.plan", "high-performance")),
                            setter=lying_setter)
        self.assertEqual(state["power"]["plan"], "balanced")

    def test_unverifiable_rollback_never_claims_rolled_back(self):
        """If even rollback cannot restore/verify, the journal must
        stay incomplete (recoverable), not claim success."""
        state = {"power": {"plan": "balanced"}}

        def always_wrong(path, value, exists):
            J._dict_set(state, path, "something-else", exists)

        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            with self.assertRaises(J.JournalError):
                J.apply_changes(
                    state, changes(("power.plan", "high-performance")),
                    journal_path=journal_path, setter=always_wrong)
            on_disk = J.read_journal(journal_path)
        self.assertEqual(on_disk["status"], "undo-failed")
        self.assertTrue(J.is_incomplete(on_disk))


class CrashRecoveryTests(unittest.TestCase):
    def _crash_mid_apply(self, tmp, crash_on):
        state = {"a": 1, "b": 2, "c": 3}
        journal_path = Path(tmp) / "j.json"

        def setter(path, value, exists):
            if path == crash_on:
                raise SimulatedCrash()
            J._dict_set(state, path, value, exists)

        with self.assertRaises(SimulatedCrash):
            J.apply_changes(state, changes(("a", 10), ("b", 20), ("c", 30)),
                            journal_path=journal_path, setter=setter)
        return state, journal_path

    def test_crash_leaves_incomplete_journal_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, journal_path = self._crash_mid_apply(tmp, "c")
            # a and b landed; nothing rolled back (process "died").
            self.assertEqual(state, {"a": 10, "b": 20, "c": 3})
            on_disk = J.read_journal(journal_path)
            self.assertEqual(on_disk["status"], "applying")
            self.assertTrue(J.is_incomplete(on_disk))
            found = J.find_incomplete_journals(tmp)
            self.assertEqual([f["path"] for f in found], [str(journal_path)])

    def test_recovery_rolls_back_to_before_state_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, journal_path = self._crash_mid_apply(tmp, "b")
            result = J.recover_journal(state, journal_path)
            self.assertEqual(result["action"], "rolled-back")
            self.assertEqual(state, {"a": 1, "b": 2, "c": 3})
            on_disk = J.read_journal(journal_path)
            self.assertEqual(on_disk["status"], "rolled-back")
            self.assertFalse(J.is_incomplete(on_disk))
            self.assertEqual(J.find_incomplete_journals(tmp), [])

    def test_recovery_catches_mutation_that_landed_during_crash(self):
        """Crash *inside* the setter after the value landed: entry is
        still 'pending' on disk, but live state differs from before,
        so recovery must restore it."""
        state = {"a": 1, "b": 2}
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"

            def setter(path, value, exists):
                J._dict_set(state, path, value, exists)
                if path == "b":
                    raise SimulatedCrash()

            with self.assertRaises(SimulatedCrash):
                J.apply_changes(state, changes(("a", 10), ("b", 20)),
                                journal_path=journal_path, setter=setter)
            self.assertEqual(state, {"a": 10, "b": 20})
            J.recover_journal(state, journal_path)
            self.assertEqual(state, {"a": 1, "b": 2})

    def test_recovery_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, journal_path = self._crash_mid_apply(tmp, "b")
            result = J.recover_journal(state, journal_path, dry_run=True)
            self.assertEqual(result["action"], "would-roll-back")
            self.assertEqual(state, {"a": 10, "b": 2, "c": 3})
            self.assertEqual(J.read_journal(journal_path)["status"], "applying")

    def test_recovery_of_terminal_journal_is_noop(self):
        state = {"a": 1}
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            J.apply_changes(state, changes(("a", 2)),
                            journal_path=journal_path)
            result = J.recover_journal(state, journal_path)
            self.assertEqual(result["action"], "already-terminal")
            self.assertEqual(state, {"a": 2})

    def test_corrupt_journal_reported_never_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "journal-apply-bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(J.CorruptJournalError):
                J.read_journal(bad)
            found = J.find_incomplete_journals(tmp)
            self.assertEqual(len(found), 1)
            self.assertIsNotNone(found[0]["error"])
            self.assertIsNone(found[0]["journal"])


class UndoTests(unittest.TestCase):
    def test_undo_restores_and_verifies_from_file(self):
        state = {"power": {"plan": "balanced"}, "gaming": {"gameMode": False}}
        original = copy.deepcopy(state)
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "j.json"
            J.apply_changes(
                state,
                changes(("power.plan", "high-performance"),
                        ("gaming.gameMode", True)),
                journal_path=journal_path)
            journal = J.undo_journal(state, journal_path)
            self.assertEqual(journal["status"], "undone")
            self.assertEqual(J.read_journal(journal_path)["status"], "undone")
        self.assertEqual(state, original)

    def test_undo_is_idempotent(self):
        state = {"a": 1}
        journal = J.apply_changes(state, changes(("a", 2)))
        J.undo_journal(state, journal)
        calls = []
        again = J.undo_journal(state, journal,
                               setter=lambda *a: calls.append(a))
        self.assertEqual(calls, [])
        self.assertEqual(again["status"], "undone")
        self.assertEqual(state, {"a": 1})

    def test_undo_dry_run_mutates_nothing(self):
        state = {"a": 1}
        journal = J.apply_changes(state, changes(("a", 2)))
        J.undo_journal(state, journal, dry_run=True)
        self.assertEqual(state, {"a": 2})

    def test_undo_verification_failure_is_loud(self):
        state = {"a": 1}
        journal = J.apply_changes(state, changes(("a", 2)))

        def broken_setter(path, value, exists):
            pass  # silently does nothing: the old undo's failure mode

        with self.assertRaises(J.VerificationError):
            J.undo_journal(state, journal, setter=broken_setter)
        self.assertEqual(journal["status"], "undo-failed")
        self.assertTrue(J.is_incomplete(journal))

    def test_legacy_declarative_journal_is_readable_and_undoable(self):
        """Journals in the older Declarative.ps1 shape
        (path/kind/before/after/landed) must still undo."""
        legacy = {
            "status": "applied", "time": "2026-12-19T00:00:00",
            "entries": [{"path": "power.plan", "kind": "update",
                         "before": "balanced", "after": "high-performance",
                         "landed": True}],
        }
        state = {"power": {"plan": "high-performance"}}
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "legacy.json"
            journal_path.write_text(json.dumps(legacy), encoding="utf-8")
            J.undo_journal(state, journal_path)
        self.assertEqual(state["power"]["plan"], "balanced")


class CallbackStateTests(unittest.TestCase):
    def test_external_getter_setter_round_trip(self):
        backing = {"power.plan": "balanced"}
        journal = J.apply_changes(
            None, changes(("power.plan", "high-performance")),
            getter=lambda p: (p in backing, backing.get(p)),
            setter=lambda p, v, e: backing.__setitem__(p, v) if e
            else backing.pop(p, None))
        self.assertEqual(backing["power.plan"], "high-performance")
        J.undo_journal(
            None, journal,
            getter=lambda p: (p in backing, backing.get(p)),
            setter=lambda p, v, e: backing.__setitem__(p, v) if e
            else backing.pop(p, None))
        self.assertEqual(backing["power.plan"], "balanced")

    def test_summary_counts(self):
        state = {"a": 1, "b": 2}
        journal = J.apply_changes(state, changes(("a", 1), ("b", 20)))
        summary = J.journal_summary(journal)
        self.assertEqual(summary["entries"], 2)
        self.assertEqual(summary["by_state"],
                         {"skipped-noop": 1, "verified": 1})
        self.assertFalse(summary["incomplete"])


if __name__ == "__main__":
    unittest.main()
