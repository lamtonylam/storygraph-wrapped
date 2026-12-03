# StoryGraph Wrapped

Generate Spotify-Wrapped-style yearly reading recap images from your public StoryGraph profile and CSV export.

## Outputs

- `wrapped_wall.png` — cover grid in finish order (`2160×2700`, 4:5)
- `wrapped_count.png` — standalone book count card (`1080×1350`, 4:5)
- `wrapped_story.png` — Instagram Story layout (`2160×3840`, 9:16, with `--story`)
- `wrapped_genres.png` — top 5 most-read genres card (`1080×1350`, 4:5; needs genres from a fresh `scrape.py` run)
- `wrapped_pages.png` — total pages read card (`1080×1350`, 4:5; needs page counts from a fresh `scrape.py` run)

## Requirements

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/) (installs Pillow automatically)

## Get your CSV export

At [app.thestorygraph.com](https://app.thestorygraph.com): menu → **Manage Account** → **Manage Your Data** → **Export StoryGraph Library**. The download link arrives by email.

Put the CSV anywhere and pass its path:

```bash
./run.sh <username> export.csv 2026            # or ~/Downloads/export.csv
```

`<username>` is the name in your profile URL: `app.thestorygraph.com/users/<username>`.

## Usage

```bash
# All-in-one
./run.sh <username> <export.csv> <year> [style] [cols]

# Step by step
uv run scrape.py <username> --out books.json --profile-out profile.json
uv run match.py books.json <export.csv> --year 2026 --out matched.json
uv run wall.py matched.json --year 2026 --style light --story
```

### `wall.py` Options

| Flag | Description |
| --- | --- |
| `--style light\|dark` | Theme (`light` default, or `dark`) |
| `--cols N` | Grid columns (auto-fitted to the 4:5 wall by default) |
| `--title TEXT` | Custom headline |
| `--captions` | Show title and author under each cover |
| `--story [PATH]` | Render 9:16 Story image (default `wrapped_story.png`) |
| `--profile PATH` | Profile JSON path (default `profile.json`; unused in the header) |
| `--user NAME` | Username (unused in the header) |
| `--no-logo` | Omit StoryGraph mark from footer |
| `--wall PATH` | Wall output path (default `wrapped_wall.png`) |
| `--count PATH` | Count output path (default `wrapped_count.png`) |
| `--genres PATH` | Top-genres card output path (default `wrapped_genres.png`) |
| `--no-genres` | Skip the top-genres card |
| `--include-broad-genres` | Let `fiction` / `nonfiction` count as genres (excluded by default) |
| `--pages PATH` | Total-pages card output path (default `wrapped_pages.png`) |
| `--no-pages` | Skip the total-pages card |

If `matched.json` has no genre or page data (an older scrape), `wall.py` warns and skips the corresponding card — re-run `scrape.py` to populate them.

## Assets

- `fonts/` — Poppins (SIL OFL, see [`fonts/OFL.txt`](fonts/OFL.txt))
- `brand/logo-no-text.png` — StoryGraph mark
