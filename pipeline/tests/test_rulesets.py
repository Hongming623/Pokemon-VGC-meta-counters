import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import rulesets
from pipeline.rulesets import RulesetError, load_ruleset, save_ruleset

GOOD = {
    "id": "testset",
    "description": "test",
    "regulation_code": "T",
    "regulation_name": "Test Set",
    "game": "Pokemon Champions",
    "pikalytics_format_code": "gen9championsvgc2026regt",
    "pikalytics_format_name": "Test",
    "showdown_format": "[Gen 9 Champions] VGC 2026 Reg T",
    "level": 50,
    "tournament_builds": False,
    "rating_cutoff_note": {"ladder": "a", "tournament": "b", "ingame_ranked": "c"},
}


class RulesetFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(rulesets, "RULESETS_DIR", Path(self.tmp.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def write(self, data, name="testset.json"):
        (Path(self.tmp.name) / name).write_text(json.dumps(data), encoding="utf-8")

    def test_loads_a_valid_ruleset(self):
        self.write(GOOD)
        r = load_ruleset("testset")
        self.assertEqual(r.overview_path, "/ai/pokedex/gen9championsvgc2026regt")
        self.assertFalse(r.tournament_builds)

    def test_missing_field_is_reported(self):
        bad = dict(GOOD)
        del bad["showdown_format"]
        self.write(bad)
        with self.assertRaisesRegex(RulesetError, "showdown_format"):
            load_ruleset("testset")

    def test_id_must_match_file_name(self):
        self.write(GOOD, name="other.json")
        with self.assertRaisesRegex(RulesetError, "must match the file name"):
            load_ruleset("other")

    def test_bad_level_and_flag_are_rejected(self):
        self.write(dict(GOOD, level=0))
        with self.assertRaisesRegex(RulesetError, "level"):
            load_ruleset("testset")
        self.write(dict(GOOD, tournament_builds="yes"))
        with self.assertRaisesRegex(RulesetError, "tournament_builds"):
            load_ruleset("testset")

    def test_save_refuses_to_overwrite(self):
        save_ruleset(GOOD)
        with self.assertRaisesRegex(RulesetError, "already exists"):
            save_ruleset(GOOD)

    def test_unknown_ruleset_lists_known_ones(self):
        self.write(GOOD)
        with self.assertRaisesRegex(RulesetError, "Known: testset"):
            load_ruleset("nope")


class ShippedRulesetTests(unittest.TestCase):
    def test_every_shipped_ruleset_is_valid(self):
        for rid in rulesets.list_rulesets():
            with self.subTest(ruleset=rid):
                load_ruleset(rid)


if __name__ == "__main__":
    unittest.main()
