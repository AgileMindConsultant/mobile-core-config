#!/usr/bin/env python3
"""Unit tests for tools/validate.py (per-app registry overlay)."""
import importlib.util
import json
import os
import tempfile
import unittest

_spec = importlib.util.spec_from_file_location(
    "validate", os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate.py"))
validate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validate)

LIBRARY = {"schema_version": 1, "keys": {
    "ads.interstitial_daily_cap": {"type": "NUMBER", "default": 8, "min": 1, "max": 50}}}
OVERLAY = {"schema_version": 1, "keys": {
    "game.booster.shuffle_cost": {"type": "NUMBER", "default": 100, "min": 10, "max": 1000},
    "game.shop.starter_pack_enabled": {"type": "BOOL", "default": True}}}


def values(**kv):
    return {"schema_version": 1, "config_version": 1, "values": kv}


class ValidateTest(unittest.TestCase):
    def run_repo(self, apps, overlays=None, full=False):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "v1"))
            os.makedirs(os.path.join(root, "registry"))
            self._write(root, "registry.json", LIBRARY)
            for name, doc in apps.items():
                self._write(root, "v1/%s.json" % name, doc)
            for name, doc in (overlays or {}).items():
                self._write(root, "registry/%s.json" % name, doc)
            result = validate.validate(root)
            return result if full else result[0]

    @staticmethod
    def _write(root, rel, doc):
        with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))

    def assertFails(self, problems, fragment):
        self.assertTrue(any(fragment in p for p in problems), "%r not in %r" % (fragment, problems))

    def test_library_only_app_passes(self):
        self.assertEqual(self.run_repo({"a": values(**{"ads.interstitial_daily_cap": 8})}), [])

    def test_game_keys_with_overlay_pass(self):
        doc = values(**{"ads.interstitial_daily_cap": 8, "game.booster.shuffle_cost": 120,
                        "game.shop.starter_pack_enabled": False})
        self.assertEqual(self.run_repo({"ballsort": doc}, {"ballsort": OVERLAY}), [])

    def test_game_key_without_overlay_fails(self):
        p = self.run_repo({"ballsort": values(**{"game.booster.shuffle_cost": 120})})
        self.assertFails(p, "no valid registry/ballsort.json overlay")

    def test_overlay_is_per_app_not_global(self):
        p = self.run_repo({"other": values(**{"game.booster.shuffle_cost": 120})},
                          {"ballsort": OVERLAY})
        self.assertFails(p, "other.json: game key 'game.booster.shuffle_cost'")

    def test_game_value_range_and_type_checked(self):
        p = self.run_repo({"ballsort": values(**{"game.booster.shuffle_cost": 5000,
                                                 "game.shop.starter_pack_enabled": 1})},
                          {"ballsort": OVERLAY})
        self.assertFails(p, "game.booster.shuffle_cost=5000 outside [10, 1000]")
        self.assertFails(p, "game.shop.starter_pack_enabled must be a bool")

    def test_secret_scan_applies_to_game_keys(self):
        overlay = {"schema_version": 1, "keys": {"game.x": {"type": "BOOL", "default": True}}}
        doc = values(**{"game.x": True})
        doc["values"]["game.y"] = "ca-app-pub-123"
        self.assertFails(self.run_repo({"g": doc}, {"g": overlay}), "secret-shaped string")

    def test_overlay_key_without_game_prefix_fails_r1(self):
        bad = {"schema_version": 1, "keys": {"shop.cost": {"type": "BOOL", "default": True}}}
        self.assertFails(self.run_repo({"g": values()}, {"g": bad}), "(R1)")

    def test_overlay_redeclaring_library_key_fails_r2(self):
        bad = {"schema_version": 1, "keys": {"ads.interstitial_daily_cap": LIBRARY["keys"]["ads.interstitial_daily_cap"]}}
        self.assertFails(self.run_repo({"g": values()}, {"g": bad}), "(R2)")

    def test_overlay_number_without_bounds_fails_r4(self):
        bad = {"schema_version": 1, "keys": {"game.x": {"type": "NUMBER", "default": 1}}}
        self.assertFails(self.run_repo({"g": values()}, {"g": bad}), "(R4)")

    def test_overlay_default_outside_bounds_fails_r4(self):
        bad = {"schema_version": 1, "keys": {"game.x": {"type": "NUMBER", "default": 9, "min": 1, "max": 5}}}
        self.assertFails(self.run_repo({"g": values()}, {"g": bad}), "(R4)")

    def test_overlay_string_key_fails_r5(self):
        bad = {"schema_version": 1, "keys": {"game.x": {"type": "STRING", "default": "a"}}}
        self.assertFails(self.run_repo({"g": values()}, {"g": bad}), "(R5)")

    def test_overlay_over_64_keys_fails_r6(self):
        keys = {"game.k%d" % i: {"type": "BOOL", "default": True} for i in range(65)}
        self.assertFails(self.run_repo({"g": values()}, {"g": {"schema_version": 1, "keys": keys}}), "(R6)")

    def test_invalid_overlay_is_dropped_whole(self):
        bad = {"schema_version": 1, "keys": {
            "game.ok": {"type": "BOOL", "default": True},
            "game.bad": {"type": "STRING", "default": "a"}}}
        p = self.run_repo({"g": values(**{"game.ok": True})}, {"g": bad})
        self.assertFails(p, "no valid registry/g.json overlay")

    def test_overlay_bad_json_fails(self):
        self.assertFails(self.run_repo({"g": values()}, {"g": "{"}), "invalid JSON")


    # --- experiments (gap 4 spec, AGIAAAA-4130) ---

    def exp_doc(self, exp=None, arms=None, **kv):
        doc = values(**(kv or {"ads.interstitial_daily_cap": 8}))
        if exp is not None:
            doc["experiment"] = exp
        if arms is not None:
            doc["arm_values"] = arms
        return doc

    def test_valid_experiment_passes(self):
        doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]},
                           {"b": {"ads.interstitial_daily_cap": 12}})
        self.assertEqual(self.run_repo({"a": doc}), [])

    def test_enrolment_only_experiment_passes(self):
        doc = self.exp_doc({"name": "price_test_v1", "arms": ["a", "b"]})
        self.assertEqual(self.run_repo({"a": doc}), [])

    def test_game_key_arm_with_overlay_passes(self):
        doc = self.exp_doc({"name": "shuffle_cost_v1", "arms": ["a", "b", "c"]},
                           {"b": {"game.booster.shuffle_cost": 150}, "c": {"game.booster.shuffle_cost": 200}},
                           **{"game.booster.shuffle_cost": 100})
        self.assertEqual(self.run_repo({"ballsort": doc}, {"ballsort": OVERLAY}), [])

    def test_unknown_root_field_still_fails(self):
        doc = values(**{"ads.interstitial_daily_cap": 8})
        doc["experiments"] = []
        self.assertFails(self.run_repo({"a": doc}), "root must have")

    def test_arm_values_without_experiment_fails_e6(self):
        doc = self.exp_doc(None, {"b": {"ads.interstitial_daily_cap": 12}})
        self.assertFails(self.run_repo({"a": doc}), "(E6)")

    def test_experiment_list_fails_e1(self):
        self.assertFails(self.run_repo({"a": self.exp_doc([{"name": "x_v1", "arms": ["a", "b"]}])}), "(E1)")

    def test_bad_names_fail(self):
        for name in ["cap_test", "Cap_v1", "cap test_v1", "x_" * 20 + "v1", 7]:
            p = self.run_repo({"a": self.exp_doc({"name": name, "arms": ["a", "b"]})})
            self.assertFails(p, "_v<n>")

    def test_arms_must_be_prefix_e2(self):
        for arms in [["a"], ["b", "a"], ["a", "c"], ["control", "treatment"], list("abcdefghi"), "ab"]:
            p = self.run_repo({"a": self.exp_doc({"name": "cap_test_v1", "arms": arms})})
            self.assertFails(p, "(E2)")

    def test_undeclared_arm_fails_e5(self):
        doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]}, {"c": {"ads.interstitial_daily_cap": 12}})
        self.assertFails(self.run_repo({"a": doc}), "(E5)")

    def test_arm_key_without_baseline_fails_e4(self):
        doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]},
                           {"b": {"ads.interstitial_daily_cap": 12}}, **{"ads.interstitial_cooldown_s": 60})
        self.assertFails(self.run_repo({"a": doc}), "(E4)")

    def test_arm_value_range_type_and_secret_checked(self):
        doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b", "c"]},
                           {"b": {"ads.interstitial_daily_cap": 99}, "c": {"ads.interstitial_daily_cap": "ca-app-pub-1"}})
        p = self.run_repo({"a": doc})
        self.assertFails(p, "arm_values.b.ads.interstitial_daily_cap=99 outside [1, 50]")
        self.assertFails(p, "arm_values.c.ads.interstitial_daily_cap must be a number")
        self.assertFails(p, "secret-shaped string")

    def test_arm_count_change_is_advisory_e10(self):
        import subprocess
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "v1"))
            self._write(root, "registry.json", LIBRARY)
            git = lambda *a: subprocess.run(["git", "-C", root] + list(a), check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "ci@example.invalid")
            git("config", "user.name", "ci")
            self._write(root, "v1/a.json", self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]}))
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            self._write(root, "v1/a.json", self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b", "c"]}))
            files = [os.path.join(root, "v1", "a.json")]
            notes = validate.advisories(root, files, "HEAD")
            self.assertTrue(any("(E10)" in n for n in notes), notes)
            self.assertEqual(validate.validate(root)[0], [])  # advisory, not a failure
            self._write(root, "v1/a.json", self.exp_doc({"name": "cap_test_v2", "arms": ["a", "b", "c"]}))
            self.assertEqual(validate.advisories(root, files, "HEAD"), [])

    def test_arm_a_block_is_advisory_e11(self):
        doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]},
                           {"a": {"ads.interstitial_daily_cap": 20}, "b": {"ads.interstitial_daily_cap": 30}})
        problems, _, warnings = self.run_repo({"a": doc}, full=True)
        self.assertEqual(problems, [])  # advisory, not a failure
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("(E11)", warnings[0])
        self.assertIn("ads.interstitial_daily_cap (arm a reads 20; a pre-gap-4 client reads 8)", warnings[0])

    def test_no_arm_a_block_no_warning(self):
        for arms in [{"b": {"ads.interstitial_daily_cap": 12}}, {"a": {}, "b": {"ads.interstitial_daily_cap": 12}}, None]:
            doc = self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]}, arms)
            self.assertEqual(self.run_repo({"a": doc}, full=True)[2], [])

    def test_unresolvable_base_ref_warns_but_new_file_does_not(self):
        import subprocess
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "v1"))
            git = lambda *a: subprocess.run(["git", "-C", root] + list(a), check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "ci@example.invalid")
            git("config", "user.name", "ci")
            self._write(root, "registry.json", LIBRARY)
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            self._write(root, "v1/a.json", self.exp_doc({"name": "cap_test_v1", "arms": ["a", "b"]}))
            files = [os.path.join(root, "v1", "a.json")]
            self.assertEqual(validate.advisories(root, files, "HEAD"), [])  # new in this PR: silent
            notes = validate.advisories(root, files, "origin/main")
            self.assertEqual(len(notes), 1, notes)
            self.assertIn("'origin/main' does not resolve", notes[0])


if __name__ == "__main__":
    unittest.main()
