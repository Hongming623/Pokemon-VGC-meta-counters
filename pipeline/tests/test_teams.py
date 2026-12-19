import random
import unittest

from pipeline import teams


def team(*species):
    return [{"species": s} for s in species]


class TeamRunTests(unittest.TestCase):
    def test_same_pokemon_keeps_higher_winrate_only(self):
        ts = [team("A", "B", "C", "D"), team("D", "C", "B", "A"), team("A", "B", "C", "E")]
        record = [
            {"winrate": 0.6, "wins": 6}, {"winrate": 0.9, "wins": 9}, {"winrate": 0.7, "wins": 7},
        ]
        top, distinct = teams.dedupe_and_rank(ts, record, keep=5)
        self.assertEqual(distinct, 2)  # {A,B,C,D} and {A,B,C,E}
        self.assertEqual(top, [1, 2])  # team 1 beats team 0 for the same Pokemon

    def test_keep_limits_output_and_sorts_by_winrate(self):
        ts = [team(x, "Z") for x in "ABCDE"]
        record = [{"winrate": w, "wins": int(w * 10)} for w in (0.2, 0.9, 0.5, 0.7, 0.1)]
        top, _ = teams.dedupe_and_rank(ts, record, keep=3)
        self.assertEqual(top, [1, 3, 2])

    def test_each_team_plays_its_own_battles_against_distinct_opponents(self):
        battles = teams.make_battles(10, 4, random.Random(3))
        self.assertEqual(len(battles), 40)
        for i in range(10):
            opponents = [b["p2"] for b in battles if b["p1"] == i]
            self.assertEqual(len(opponents), 4)
            self.assertEqual(len(set(opponents)), 4)
            self.assertNotIn(i, opponents)

    def test_score_counts_only_the_teams_own_battles(self):
        ts = [team("A"), team("B")]
        battles = [{"id": 0, "p1": 0, "p2": 1}, {"id": 1, "p1": 0, "p2": 1}]
        results = [{"id": 0, "winner": "p1"}, {"id": 1, "winner": "p2"}]
        record = teams.score_teams(ts, battles, results)
        self.assertEqual((record[0]["wins"], record[0]["losses"]), (1, 1))
        self.assertEqual(record[0]["winrate"], 0.5)
        self.assertIsNone(record[1]["winrate"])  # team 1 started no battles of its own


if __name__ == "__main__":
    unittest.main()
