from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import match
import scrape
import wall


class ScrapeTests(unittest.TestCase):
    def test_parser_handles_nested_div_inline_tags_and_mobile_copy(self) -> None:
        html = """
        <span class="search-results-count">1 book</span>
        <div data-book-id="b1" class="book-pane">
          <img src="https://cdn.thestorygraph.com/cover1" alt="Salt &amp; Pepper by Jane Doe">
          <h3 class="text-xl font-bold">
            <a href="/books/b1">Salt <em>&amp;</em> Pepper</a>
          </h3>
          <p><a href="/authors/1">Jane <span>Doe</span></a></p>
          <div class="edition-info">
            <div class="nested-wrapper">
              <span class="font-semibold">ISBN/UID:</span>
              <p>0140449132</p>
            </div>
            <span class="font-semibold">Format:</span>
            <p>Paperback</p>
          </div>
        </div>
        <div data-book-id="b1" class="book-pane-mobile">
          <h3 class="text-xl"><a href="/books/b1">Salt &amp; Pepper</a></h3>
          <p><a href="/authors/1">Jane Doe</a></p>
        </div>
        """
        books = scrape._parse_books_page(html)
        self.assertEqual(len(books), 1)
        b = books[0]
        self.assertEqual(b["id"], "b1")
        self.assertEqual(b["title"], "Salt & Pepper")
        self.assertEqual(b["author"], "Jane Doe")
        self.assertEqual(b["contributors"], [])
        self.assertEqual(b["isbn"], "0140449132")
        self.assertEqual(b["format"], "Paperback")
        self.assertEqual(scrape.parse_total(html), 1)

    def test_parse_avatar_requires_alt_and_unescapes(self) -> None:
        html = (
            '<img title="not a profile picture" src="https://cdn.thestorygraph.com/wrong">'
            '<img alt="einesruoka profile picture" src="https://cdn.thestorygraph.com/avatar?a=1&amp;b=2">'
        )
        self.assertEqual(scrape.parse_avatar(html), "https://cdn.thestorygraph.com/avatar?a=1&b=2")

    def test_scrape_paginates_past_100(self) -> None:
        page1 = (
            '<span class="search-results-count">2 books</span>'
            '<div data-book-id="b1"><h3 class="text-xl"><a href="/books/b1">Book One</a></h3></div>'
        )
        page2 = (
            '<div data-book-id="b2"><h3 class="text-xl"><a href="/books/b2">Book Two</a></h3></div>'
        )

        with mock.patch.object(scrape, "fetch", side_effect=[page1, page2]) as mocked:
            books = scrape.scrape("user")
        self.assertEqual([b["id"] for b in books], ["b1", "b2"])
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(mocked.call_args_list[1].args[0].endswith("&page=2"))


class MatchTests(unittest.TestCase):
    def test_norm_isbn_converts_isbn10_with_x(self) -> None:
        self.assertEqual(match.norm_isbn("0-8044-2957-X"), "9780804429573")
        self.assertEqual(match.norm_isbn("B01H97OQY2"), "B01H97OQY2")

    def test_matches_year_avoids_substring_false_positives(self) -> None:
        self.assertTrue(match.matches_year("2026", 2026))
        self.assertTrue(match.matches_year("2026/05/01", 2026))
        self.assertFalse(match.matches_year("2025/12/31", 2026))
        self.assertFalse(match.matches_year("2026/05", 20))

    def test_duplicate_isbn_prefers_target_year_and_fixes_author_order(self) -> None:
        scraped = [
            {
                "id": "1",
                "title": "The Simple Path to Wealth",
                "author": "Mr. Money Mustache",
                "contributors": ["JL Collins"],
                "isbn": "B01H97OQY2",
                "format": "Digital",
            }
        ]
        rows = [
            {
                "Title": "The Simple Path to Wealth",
                "Authors": "JL Collins, Mr. Money Mustache",
                "ISBN/UID": "B01H97OQY2",
                "Format": "digital",
                "Read Status": "read",
                "Last Date Read": "2026/05",
                "Dates Read": "2026/05",
                "Star Rating": "4.0",
            },
            {
                "Title": "The Simple Path to Wealth",
                "Authors": "JL Collins, Mr. Money Mustache",
                "ISBN/UID": "B01H97OQY2",
                "Format": "digital",
                "Read Status": "to-read",
                "Last Date Read": "",
                "Dates Read": "",
                "Star Rating": "",
            },
        ]
        matched = match.match(scraped, rows, 2026)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["author"], "JL Collins")
        self.assertEqual(matched[0]["contributors"], ["Mr. Money Mustache"])

    def test_load_csv_handles_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "export.csv"
            p.write_bytes("\ufeffTitle,Authors\nHello,World\n".encode("utf-8"))
            rows = match.load_csv(p)
            self.assertEqual(rows, [{"Title": "Hello", "Authors": "World"}])


class WallTests(unittest.TestCase):
    def test_best_grid_positive_tiles_for_large_count(self) -> None:
        cols, rows, tw, th = wall.best_grid(250, (2160, 3840), 40, 32, reserve_y=900)
        self.assertGreater(cols, 0)
        self.assertGreater(rows, 0)
        self.assertGreater(tw, 0)
        self.assertGreater(th, 0)

    def test_render_smoke_with_missing_cover_narrow_cols_and_long_title(self) -> None:
        books = [
            {
                "id": "missing-cover-id",
                "title": "A Very Long Book Title That Should Truncate Cleanly",
                "author": "Author Name",
                "rating": "4.5",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wall_out = tmp_path / "wall.png"
            count_out = tmp_path / "count.png"
            story_out = tmp_path / "story.png"

            for style in ("light", "dark"):
                wall.use_style(style)
                if style == "light":
                    wall.build_card(
                        books,
                        2026,
                        cols=1,
                        title="An Extraordinarily Long Custom Headline",
                        captions=True,
                        out=wall_out,
                        profile=None,
                        user="very_long_username_for_banner_test",
                    )
                else:
                    wall.build_wall(
                        books,
                        2026,
                        cols=1,
                        title="An Extraordinarily Long Custom Headline",
                        captions=True,
                        out=wall_out,
                    )
                wall.build_count(books, 2026, count_out, profile=None, user="very_long_username")
                wall.build_story(books, 2026, story_out, profile=None, user="very_long_username", title="Custom")

                for out in (wall_out, count_out, story_out):
                    self.assertTrue(out.exists())
                    with Image.open(out) as im:
                        self.assertGreater(im.width, 0)
                        self.assertGreater(im.height, 0)

    def test_cli_rejects_invalid_cols_and_handles_non_dict_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            matched = tmp_path / "matched.json"
            profile = tmp_path / "profile.json"
            matched.write_text(json.dumps([{"id": "x", "title": "Book"}]), encoding="utf-8")
            profile.write_text("[]", encoding="utf-8")

            with mock.patch.object(sys, "argv", ["wall.py", str(matched), "--year", "2026", "--cols", "0"]):
                with self.assertRaises(SystemExit) as ctx:
                    wall.main()
                self.assertEqual(ctx.exception.code, 2)

            with mock.patch.object(
                sys,
                "argv",
                [
                    "wall.py",
                    str(matched),
                    "--year",
                    "2026",
                    "--profile",
                    str(profile),
                    "--wall",
                    str(tmp_path / "w.png"),
                    "--count",
                    str(tmp_path / "c.png"),
                ],
            ):
                wall.main()
                self.assertTrue((tmp_path / "w.png").exists())
                self.assertTrue((tmp_path / "c.png").exists())


if __name__ == "__main__":
    unittest.main()
