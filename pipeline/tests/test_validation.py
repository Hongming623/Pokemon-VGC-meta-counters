"""Checks against the local Pokemon Showdown simulator. Skipped if it is not built."""

import unittest
from pathlib import Path

from pipeline import config
from pipeline.rulesets import load_ruleset
from pipeline.validation import ShowdownUnavailable, run_checks

SIM = config.DEFAULT_SHOWDOWN_DIR
FORMAT = load_ruleset("regmd").showdown_format
HAS_SIM = (Path(SIM) / "dist" / "sim" / "index.js").exists()


@unittest.skipUnless(HAS_SIM, "Pokemon Showdown is not built; run setup.sh")
class ShowdownChecksTests(unittest.TestCase):
    def test_mega_name_resolves_with_form_and_dex_number(self):
        out = run_checks(SIM, FORMAT, {"species": ["Floette-Eternal-Mega"]})
        info = out["species"]["Floette-Eternal-Mega"]
        self.assertTrue(info["is_mega"])
        self.assertEqual(info["national_dex"], 670)
        self.assertEqual(info["mega_stone"], "Floettite")
        self.assertEqual(info["team_species"], "Floette-Eternal")
        self.assertTrue(info["aliased"])

    def test_heading_splits_base_and_mega_abilities(self):
        out = run_checks(SIM, FORMAT, {"headings": [
            {"species": "Rillaboom", "text": "Assault Vest Grassy Surge"},
            {"species": "Charizard", "text": "Charizardite Y Drought"},  # Mega Y's ability
        ]})
        self.assertEqual(out["headings"][0]["candidates"], [{"item": "Assault Vest", "ability": "Grassy Surge"}])
        self.assertEqual(out["headings"][1]["candidates"], [{"item": "Charizardite Y", "ability": "Drought"}])

    def test_illegal_move_and_ability_are_flagged(self):
        out = run_checks(SIM, FORMAT, {
            "moves": [{"species": "Rillaboom", "move": "Quiver Dance"}, {"species": "Rillaboom", "move": "Fake Out"}],
            "abilities": [{"species": "Rillaboom", "ability": "Swift Swim"}],
        })
        self.assertFalse(out["moves"][0]["legal"])
        self.assertTrue(out["moves"][1]["legal"])
        self.assertFalse(out["abilities"][0]["legal"])

    def test_missing_simulator_raises(self):
        with self.assertRaises(ShowdownUnavailable):
            run_checks("/nonexistent/showdown", FORMAT, {"species": ["Rillaboom"]})


if __name__ == "__main__":
    unittest.main()
