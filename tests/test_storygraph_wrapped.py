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

    @staticmethod
    def _pane(bid: str, title: str, author: str, toggle_text: str, isbn: str = "9789511462972") -> str:
        """One book pane mirroring the real markup: unquoted data-book-id on the tag
        section / toggle span / edition block / action menu, nested separator spans and
        an inline <svg> in the toggle text, and desktop + mobile genre pill divs."""
        pills = (
            '<span class="inline-block text-xs text-teal-700 dark:text-teal-200 mr-2 mt-1">fiction</span>'
            '<span class="inline-block text-xs text-teal-700 dark:text-teal-200 mr-2 mt-1">contemporary</span>'
            '<span class="inline-block text-xs text-teal-700 dark:text-teal-200 mr-2 mt-1">mystery</span>'
            '<span class="inline-block text-xs text-teal-700 dark:text-teal-200 mr-2 mt-1">thriller</span>'
            '<span class="inline-block text-xs text-pink-500 dark:text-pink-200 mr-2 mt-1">dark</span>'
            '<span class="inline-block text-xs text-pink-500 dark:text-pink-200 mr-2 mt-1">mysterious</span>'
            '<span class="inline-block text-xs text-pink-500 dark:text-pink-200 mr-2 mt-1">fast-paced</span>'
        )
        sep = '<span class="text-darkerGrey dark:text-lightGrey"> • </span>'
        return f"""
        <div class="max-w-3xl book-pane break-words" id="book_{bid}" data-book-id={bid}>
          <div class="hidden md:block">
            <div class="book-title-author-and-series">
              <h3 class="font-semibold text-xl"><span class="text-red-700"></span><a href="/books/{bid}">{title} </a>
              <p class="font-body mb-1 mt-1 text-sm font-medium">
                <a class="hover:text-cyan-700, dark:hover:text-cyan-500" href="/authors/1">{author}</a>
              </p>
            </div>
            <p class='text-xs font-light text-darkestGrey mt-1'>
              <span class="toggle-edition-info-link cursor-pointer transition-colors duration-200 group" data-book-id={bid}>{toggle_text}{sep}digital{sep}2022
              <svg class="inline ml-0.5 w-3 h-3 edition-chevron group-hover:text-cyan-700" fill="none" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9 5l7 7-7 7"></path>
              </svg></span><span class="text-darkerGrey"> • </span><a href="/books/{bid}/editions">277 editions</a>
            </p>
            <div class="hidden edition-info mt-3" data-book-id={bid}>
              <p class="text-xs"><span class="font-semibold">ISBN/UID:</span> {isbn}</p>
              <p class="text-xs"><span class="font-semibold">Format:</span> Digital</p>
            </div>
            <div class="book-pane-tag-section my-2" data-book-id={bid}>
              <div class="hidden md:block md:mt-2">{pills}</div>
              <div class="block md:hidden my-1 leading-4 w-[93%]">{pills}</div>
            </div>
            <div class="action-menu pane-action-menu-{bid} on-book-pane mb-4" data-book-id={bid}>
              <button type="button" class="text-darkerGrey hover:text-cyan-700"><span class="text-cyan-700">Remove</span></button>
            </div>
          </div>
        </div>
        """

    def test_parser_extracts_teal_genre_pills_and_ignores_pink(self) -> None:
        html = self._pane("b1", "Kotiapulainen", "Freida McFadden", "378 pages")
        books = scrape._parse_books_page(html)
        self.assertEqual(len(books), 1)
        # Desktop + mobile pill copies collapse (case-insensitively, in order); mood/pace pills ignored.
        self.assertEqual(books[0]["genres"], ["fiction", "contemporary", "mystery", "thriller"])

    def test_parser_reads_pages_from_toggle_span(self) -> None:
        html = (
            self._pane("b1", "Big", "A", "1,204 pages", isbn="1")
            + self._pane("b2", "Small", "B", "224 pages", isbn="2")
            + self._pane("b3", "Audio", "C", "9h 42m", isbn="3")
        )
        books = {b["id"]: b for b in scrape._parse_books_page(html)}
        self.assertEqual(books["b1"]["pages"], 1204)
        self.assertEqual(books["b2"]["pages"], 224)
        # Audiobook: duration only, no "N pages" -> key stays absent (not 0 / None).
        self.assertNotIn("pages", books["b3"])
        self.assertEqual(books["b3"]["genres"], ["fiction", "contemporary", "mystery", "thriller"])

    def test_parser_keeps_existing_fields_with_tag_toggle_and_action_menu(self) -> None:
        # The tag section, toggle span, edition block and action menu all carry
        # data-book-id; none may wipe the pane state the others rely on.
        html = self._pane("b1", "Kotiapulainen", "Freida McFadden", "378 pages") + (
            '<div data-book-id="b1" class="book-pane-mobile">'
            '<h3 class="text-xl"><a href="/books/b1">Kotiapulainen</a></h3>'
            '<p><a href="/authors/1">Freida McFadden</a></p>'
            '<p><span class="toggle-edition-info-link group" data-book-id=b1>999 pages<span> • </span>digital</span></p>'
            '<div class="book-pane-tag-section" data-book-id=b1><div><span class="text-xs text-teal-700">Thriller</span>'
            '<span class="text-xs text-teal-700">Romance</span></div></div>'
            "</div>"
        )
        books = scrape._parse_books_page(html)
        self.assertEqual(len(books), 1)
        b = books[0]
        self.assertEqual(b["title"], "Kotiapulainen")
        self.assertEqual(b["author"], "Freida McFadden")
        self.assertEqual(b["isbn"], "9789511462972")
        self.assertEqual(b["format"], "Digital")
        self.assertEqual(b["pages"], 378)  # first toggle span wins; mobile copy does not override
        self.assertEqual(b["genres"], ["fiction", "contemporary", "mystery", "thriller", "Romance"])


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

    def test_match_output_carries_genres_and_pages(self) -> None:
        scraped = [
            {"id": "1", "title": "Book A", "author": "A", "contributors": [], "isbn": "111", "genres": ["fiction", "mystery"], "pages": 378},
            {"id": "2", "title": "Book B", "author": "B", "contributors": [], "isbn": "222"},
        ]
        rows = [
            {"Title": "Book A", "Authors": "A", "ISBN/UID": "111", "Read Status": "read", "Last Date Read": "2026/01"},
            {"Title": "Book B", "Authors": "B", "ISBN/UID": "222", "Read Status": "read", "Last Date Read": "2026/02"},
        ]
        matched = match.match(scraped, rows, 2026)
        self.assertEqual([m["title"] for m in matched], ["Book A", "Book B"])
        self.assertEqual(matched[0]["genres"], ["fiction", "mystery"])
        self.assertEqual(matched[0]["pages"], 378)
        self.assertIsNot(matched[0]["genres"], scraped[0]["genres"])  # normalised copy, not the source list
        # Scraped book missing both -> consistent schema: empty list and None.
        self.assertEqual(matched[1]["genres"], [])
        self.assertIsNone(matched[1]["pages"])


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


class GenresPagesCardTests(unittest.TestCase):
    @staticmethod
    def _book(bid: str, genres=None, pages=None, title: str = "Book") -> dict:
        book = {"id": bid, "title": title, "author": "Author"}
        if genres is not None:
            book["genres"] = genres
        if pages is not None:
            book["pages"] = pages
        return book

    def test_top_genres_excludes_broad_and_title_cases_labels(self) -> None:
        books = [
            self._book("a", ["fiction", "science fiction", "Mystery"]),
            self._book("b", ["Fiction", "mystery", "self help"]),
            self._book("c", ["nonfiction", "sci-fi"]),  # genre counts once per book
        ]
        self.assertEqual(wall.top_genres(books), [("Mystery", 2), ("Science Fiction", 1), ("Self Help", 1), ("Sci-Fi", 1)])
        self.assertEqual(wall.top_genres(books, include_broad=True)[:1], [("Fiction", 2)])
        self.assertEqual(wall.top_genres(books, limit=2), [("Mystery", 2), ("Science Fiction", 1)])

    def test_top_genres_tie_breaks_on_first_appearance_and_falls_back(self) -> None:
        books = [
            self._book("a", ["romance", "thriller"]),
            self._book("b", ["thriller", "romance"]),
            self._book("c", ["poetry"]),
        ]
        # romance and thriller tie at 2: romance was seen first, poetry trails.
        self.assertEqual(wall.top_genres(books), [("Romance", 2), ("Thriller", 2), ("Poetry", 1)])
        broad_only = [self._book("a", ["fiction"]), self._book("b", ["nonfiction", "fiction"])]
        self.assertEqual(wall.top_genres(broad_only), [("Fiction", 2), ("Nonfiction", 1)])
        self.assertEqual(wall.top_genres([]), [])
        self.assertEqual(wall.top_genres([self._book("a"), self._book("b", [])]), [])

    def test_book_pages_and_total_pages(self) -> None:
        books = [
            self._book("a", pages=378),
            self._book("b", pages="1,204"),
            self._book("c"),  # audiobook: no pages
            self._book("d", pages=None),
            self._book("e", pages=0),
            self._book("f", pages=-12),
            self._book("g", pages="lots"),
        ]
        self.assertEqual(wall.book_pages(books), [378, 1204])
        self.assertEqual(wall.total_pages(books), (1582, 2))
        self.assertEqual(wall.total_pages([self._book("a")]), (0, 0))

    def test_wrap_text_wraps_truncates_and_respects_max_lines(self) -> None:
        draw = wall.ImageDraw.Draw(Image.new("RGB", (8, 8)))
        f = wall.font(60, "heavy")
        two_lines = wall.wrap_text(draw, "Science Fiction", f, 300)
        self.assertEqual(two_lines, ["Science", "Fiction"])
        self.assertLessEqual(draw.textlength(two_lines[0], font=f), 300)

        wide = wall.wrap_text(draw, "Encyclopaedia", f, 200)
        self.assertEqual(len(wide), 1)
        self.assertTrue(wide[0].endswith("…"))
        self.assertNotEqual(wide[0], "Encyclopaedia")
        self.assertLess(len(wide[0]), len("Encyclopaedia"))
        self.assertLessEqual(draw.textlength(wide[0], font=f), 200)

        many = wall.wrap_text(draw, "one two three four five six seven eight", f, 250, max_lines=2)
        self.assertEqual(len(many), 2)
        self.assertEqual(many[0], "one two")
        self.assertTrue(many[1].endswith("…"))
        self.assertEqual(wall.wrap_text(draw, "   ", f, 100), [])
        self.assertEqual(wall.wrap_text(draw, "Science Fiction", f, 10_000), ["Science Fiction"])

    def test_build_genres_and_pages_smoke_in_both_styles(self) -> None:
        books = [
            self._book("g1", ["fiction", "mystery"], 412),
            self._book("g2", ["mystery", "thriller"], 301),
            self._book("g3", ["science fiction", "mystery"], None),  # audiobook
            self._book("g4", pages=155),  # no genres
            self._book("g5", ["Thriller", "historical fiction"], "520"),
            self._book("g6", ["romance"], 620),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for style in ("light", "dark"):
                wall.use_style(style)
                genres_out = Path(tmp) / f"genres_{style}.png"
                pages_out = Path(tmp) / f"pages_{style}.png"
                wall.build_genres(books, 2026, genres_out, profile=None, user="reader")
                wall.build_pages(books, 2026, pages_out, profile=None, user="reader", title="Pages!")
                for out in (genres_out, pages_out):
                    self.assertTrue(out.exists())
                    with Image.open(out) as im:
                        self.assertEqual(im.size, (1080, 1350))

                # Single genre: one 56% bar, still a valid card.
                single = Path(tmp) / f"single_{style}.png"
                wall.build_genres(books[5:], 2026, single, include_broad=True)
                with Image.open(single) as im:
                    self.assertEqual(im.size, (1080, 1350))

                with self.assertRaises(ValueError):
                    wall.build_genres([self._book("x")], 2026, Path(tmp) / "none.png")
                with self.assertRaises(ValueError):
                    wall.build_pages([self._book("x")], 2026, Path(tmp) / "none.png")

    def test_cli_skips_genres_and_pages_without_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            matched = tmp_path / "matched.json"
            matched.write_text(json.dumps([{"id": "x", "title": "Book"}]), encoding="utf-8")
            argv = [
                "wall.py",
                str(matched),
                "--year",
                "2026",
                "--profile",
                str(tmp_path / "missing.json"),
                "--wall",
                str(tmp_path / "w.png"),
                "--count",
                str(tmp_path / "c.png"),
                "--genres",
                str(tmp_path / "genres.png"),
                "--pages",
                str(tmp_path / "pages.png"),
            ]
            with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr") as err:
                wall.main()
            self.assertTrue((tmp_path / "c.png").exists())
            self.assertFalse((tmp_path / "genres.png").exists())
            self.assertFalse((tmp_path / "pages.png").exists())
            warned = "".join(call.args[0] for call in err.write.call_args_list)
            self.assertIn("no genre data", warned)
            self.assertIn("skipping --genres", warned)
            self.assertIn("no page data", warned)

    def test_cli_writes_genres_and_pages_when_data_present(self) -> None:
        books = [
            {"id": "a", "title": "Book A", "genres": ["fiction", "mystery"], "pages": 300},
            {"id": "b", "title": "Book B", "genres": ["mystery"], "pages": 250},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            matched = tmp_path / "matched.json"
            matched.write_text(json.dumps(books), encoding="utf-8")
            argv = [
                "wall.py",
                str(matched),
                "--year",
                "2026",
                "--profile",
                str(tmp_path / "missing.json"),
                "--wall",
                str(tmp_path / "w.png"),
                "--count",
                str(tmp_path / "c.png"),
                "--genres",
                str(tmp_path / "genres.png"),
                "--pages",
                str(tmp_path / "pages.png"),
            ]
            with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr") as err:
                wall.main()
            self.assertEqual(err.write.call_count, 0)
            for name in ("c.png", "genres.png", "pages.png"):
                self.assertTrue((tmp_path / name).exists(), name)
            with Image.open(tmp_path / "genres.png") as im:
                self.assertEqual(im.size, (1080, 1350))

            # --no-genres / --no-pages skip the cards silently.
            for path in (tmp_path / "genres.png", tmp_path / "pages.png"):
                path.unlink()
            argv += ["--no-genres", "--no-pages"]
            with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr") as err:
                wall.main()
            self.assertEqual(err.write.call_count, 0)
            self.assertFalse((tmp_path / "genres.png").exists())
            self.assertFalse((tmp_path / "pages.png").exists())


if __name__ == "__main__":
    unittest.main()
