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
    def run_repo(self, apps, overlays=None):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "v1"))
            os.makedirs(os.path.join(root, "registry"))
            self._write(root, "registry.json", LIBRARY)
            for name, doc in apps.items():
                self._write(root, "v1/%s.json" % name, doc)
            for name, doc in (overlays or {}).items():
                self._write(root, "registry/%s.json" % name, doc)
            return validate.validate(root)[0]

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


if __name__ == "__main__":
    unittest.main()
