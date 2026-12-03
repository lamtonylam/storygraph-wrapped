# StoryGraph Wrapped

A Spotify-Wrapped-style recap of the books you read this year, built from your
public StoryGraph profile and your StoryGraph CSV export.

```text
wrapped_wall.png    the year as a cover wall      (light: white card, avatar header)
wrapped_count.png   35 / BOOKS / read in 2026     (1080×1350, 4:5)
wrapped_story.png   the same wall as an IG Story  (2160×3840, 9:16, with --story)
```

Two looks, chosen with `--style`:

| style | look |
| --- | --- |
| `light` (default) | white page, pale-cyan rounded header banner with your StoryGraph avatar, `@you's` over `2026 Reads`, then a plain cover grid. A cover count sits on the right of the banner; the StoryGraph mark anchors the bottom-right corner. |
| `dark` | the original editorial poster: teal gradient, oversized two-tone headline (`35 books`), tighter cover grid. |

The light card takes its geometry from a reference share card (4.1% page
margin, 15.3% banner height, 8.5% mark at its four-column density). Everything
except the mark is expressed relative to the **cover width**, not the page, so
a denser grid keeps the banner-to-cover relationship and yields a tighter
card: the default six columns render the banner at ~10% of the page.

## How it works

1. **`scrape.py`** — fetches `app.thestorygraph.com/books-read/<user>?per_page=100`.
   That is the URL behind the page's *"100 / page"* option, so the whole
   read list (cover image URL, title, author, ISBN, format) arrives in one
   HTML response — no infinite scrolling needed. Verified against the page's
   own "N books" counter. It also reads the profile page for your profile
   picture, caches it under `avatars/`, and writes `profile.json`.
2. **`match.py`** — joins scraped books to the CSV export by ISBN
   (normalised, ISBN-10 → 13), falling back to a normalised title when a CSV
   row has no ISBN. Keeps rows with `Read Status = read` and the target year
   in `Last Date Read`, sorted by finish date.
3. **`wall.py`** — downloads covers (cached in `covers/`) and renders the
   wall, the count image and optionally the Story.

## Usage

```bash
# all-in-one
./run.sh <username> ~/Downloads/<export>.csv 2026 [style] [cols]

# or step by step
uv run scrape.py einesruoka --out books.json
uv run match.py books.json export.csv --year 2026 --out matched.json
uv run wall.py matched.json --year 2026 --style light --story
```

Options for `wall.py`:

| flag | meaning |
| --- | --- |
| `--style light\|dark` | which look to render (default `light`) |
| `--cols N` | grid columns (light: square-ish by default — 6×6 for 35 books; dark: 7) |
| `--title` | banner line 2 / headline (default `<year> Reads` light, `<N> books` dark) |
| `--captions` | title + author under each cover |
| `--story` | also render `wrapped_story.png` (9:16) |
| `--profile`, `--user` | where to read the username/avatar, or override the name |
| `--no-logo` | omit the StoryGraph mark from the footer |
| `--wall` / `--count` | output paths |

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/); `uv run`
installs Pillow automatically.

## Assets

- `fonts/` — Poppins (SIL OFL), The StoryGraph's typeface; see `fonts/OFL.txt`.
- `brand/logo-no-text.png` — the StoryGraph mark, from
  `assets.thestorygraph.com`. Its alpha is used as a stamp, tinted to each
  theme's ink colour, so one file works on white and on teal.
