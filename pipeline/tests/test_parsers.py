import unittest

from pipeline import parsers

OVERVIEW = """# Pokemon Champions VGC 2026 Reg M-D - Best Pokemon
- **Format Code**: `gen9championsvgc2026regmd`
- **Data Updated**: 2026-12-18

## Best 50 Pokemon by Usage

| Rank | Pokemon | Usage % | Win Rate | Record | Web Page | AI Data |
|------|---------|---------|----------|--------|----------|----------|
| 1 | **Rillaboom** | 52.49% | 49.935% | 31340-31422 | [View](https://www.pikalytics.com/pokemon/rillaboom) | [AI](https://www.pikalytics.com/ai/pokemon/rillaboom) |
| 2 | **Floette-Eternal** | 15.28% | 49.661% | 9071-9195 | [View](https://www.pikalytics.com/pokemon/floette-eternal) | [AI](https://www.pikalytics.com/ai/pokemon/floette-eternal) |

## Quick Access - Best 10

| Pokemon | For Users (Web) | For AI (Markdown) |
"""

LADDER = """# Rillaboom - Best Builds, Moves and Teams in Pokemon Champions VGC 2026 Reg M-D

| **Format** | Pokemon Champions VGC 2026 Reg M-D (`gen9championsvgc2026regmd`) |

**Top on ladder**: Adamant nature (89.3%), 32 HP / 32 Atk / 2 Spe SP spread (7.2%), from in-game ranked data captured 2026-12-18.

## Most Common Rillaboom Build

### Build 1: 2393 of 4086 teams (58.6%)

- **Item**: Assault Vest
- **Paired With**: Heatran 57.7%, Sneasler 55.8%, Primarina 33.5%

### Build 2: 937 of 4086 teams (22.9%)

- **Paired With**: Heatran 54.5%, Primarina 42.5%

## Common Moves
- **Grassy Glide**: 98.596%
- **Fake Out**: 98.148%

## Common Abilities
- **Grassy Surge**: 99.400%

## Common Items
- **Assault Vest**: 83.206%

## Common Teammates
- **Sneasler**: 52.186%

## FAQ for Rillaboom
- **Not a ladder entry**: 1.0%
"""

BUILDS = """# Rillaboom Builds - Reg M-D

16 observed tournament builds (12 standard, 4 niche outliers) across 4,086 tournament teams.

## Build 1: Assault Vest Grassy Surge (58.6%)

- **Moves**: Grassy Glide / Fake Out / Wood Hammer / High Horsepower
- **Tournament Record**: 6024-5909 (50.5%, +1.3% vs avg)
- **Top Finish**: 1st (12-0) by lorcylovesyou at Covert Cloak Champions #1

## Outlier 1: Miracle Seed Grassy Surge (0.3%)

- **Moves**: Grassy Glide / Fake Out / Wood Hammer / Protect
- **Tournament Record**: 10-2 (83.3%, +32.8% vs avg)
"""


class ParseOverviewTests(unittest.TestCase):
    def test_rows_keep_published_precision(self):
        data = parsers.parse_overview(OVERVIEW, "gen9championsvgc2026regmd")
        self.assertEqual(data["data_updated"], "2026-12-18")
        first = data["rows"][0]
        self.assertEqual(first["name"], "Rillaboom")
        self.assertEqual(first["usage_percent"], 52.49)
        self.assertEqual(first["win_rate_percent"], 49.935)
        self.assertEqual(first["record"], {"wins": 31340, "losses": 31422})
        self.assertEqual(first["ai_url"], "https://www.pikalytics.com/ai/pokemon/rillaboom")
        self.assertEqual(len(data["rows"]), 2)

    def test_wrong_format_is_rejected(self):
        with self.assertRaises(parsers.ParseError):
            parsers.parse_overview(OVERVIEW.replace("gen9championsvgc2026regmd`", "gen9ou`"), "gen9championsvgc2026regmd")


class ParseLadderDetailTests(unittest.TestCase):
    def test_sections_and_in_game_ranked_are_separate(self):
        page = parsers.parse_ladder_detail(LADDER, "gen9championsvgc2026regmd")
        self.assertEqual(page["page_name"], "Rillaboom")
        self.assertEqual(page["showdown_ladder"]["moves"][0], {"name": "Grassy Glide", "percent": 98.596})
        self.assertEqual(page["showdown_ladder"]["abilities"], [{"name": "Grassy Surge", "percent": 99.4}])
        self.assertEqual(page["showdown_ladder"]["teammates"], [{"name": "Sneasler", "percent": 52.186}])
        ranked = page["ingame_ranked"]
        self.assertEqual(ranked["captured"], "2026-12-18")
        self.assertEqual(ranked["top_nature"], {"name": "Adamant", "percent": 89.3})
        self.assertEqual(
            ranked["top_stat_points"],
            {"spread": "32 HP / 32 Atk / 2 Spe", "stats": {"hp": 32, "atk": 32, "spe": 2}, "percent": 7.2},
        )

    def test_paired_teammates_keyed_by_build_share(self):
        page = parsers.parse_ladder_detail(LADDER, "gen9championsvgc2026regmd")
        self.assertEqual(
            page["paired_teammates"][58.6],
            [
                {"name": "Heatran", "percent": 57.7},
                {"name": "Sneasler", "percent": 55.8},
                {"name": "Primarina", "percent": 33.5},
            ],
        )
        self.assertEqual(
            [p["name"] for p in page["paired_teammates"][22.9]], ["Heatran", "Primarina"]
        )

    def test_faq_is_not_read_as_ladder_data(self):
        page = parsers.parse_ladder_detail(LADDER, "gen9championsvgc2026regmd")
        names = [m["name"] for m in page["showdown_ladder"]["moves"]]
        self.assertNotIn("Not a ladder entry", names)

    def test_missing_ranked_line_gives_null(self):
        page = parsers.parse_ladder_detail(LADDER.replace("**Top on ladder**", "Top"), "gen9championsvgc2026regmd")
        self.assertIsNone(page["ingame_ranked"])


class ParseBuildsTests(unittest.TestCase):
    def test_standard_and_outlier_builds(self):
        page = parsers.parse_builds_page(BUILDS)
        self.assertEqual(page["page_name"], "Rillaboom")
        self.assertEqual(page["tournament_teams"], 4086)
        standard, outlier = page["builds"]
        self.assertEqual(standard["category"], "standard")
        self.assertEqual(standard["heading_text"], "Assault Vest Grassy Surge")
        self.assertEqual(standard["share_percent"], 58.6)
        self.assertEqual(standard["moves"], ["Grassy Glide", "Fake Out", "Wood Hammer", "High Horsepower"])
        self.assertEqual(standard["record"], {"wins": 6024, "losses": 5909})
        self.assertEqual(standard["win_rate_percent"], 50.5)
        self.assertEqual(outlier["category"], "niche_outlier")
        self.assertEqual(outlier["share_percent"], 0.3)


class SitemapTests(unittest.TestCase):
    def test_slugs_for_builds_only(self):
        xml = (
            "<urlset><url><loc>https://www.pikalytics.com/ai/builds/rillaboom</loc></url>"
            "<url><loc>https://www.pikalytics.com/ai/pokemon/rillaboom</loc></url>"
            "<url><loc>https://www.pikalytics.com/ai/builds/raichu</loc></url></urlset>"
        )
        self.assertEqual(parsers.sitemap_slugs(xml, "ai/builds"), ["raichu", "rillaboom"])


if __name__ == "__main__":
    unittest.main()
