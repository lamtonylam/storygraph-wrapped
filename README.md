# StoryGraph Wrapped

Generate Spotify-Wrapped-style yearly reading recap images from your public StoryGraph profile and CSV export.

## Outputs

- `wrapped_wall.png` — cover grid in finish order
- `wrapped_count.png` — standalone book count card (`1080×1350`, 4:5)
- `wrapped_story.png` — Instagram Story layout (`2160×3840`, 9:16, with `--story`)

## Requirements

- Python 3.10+
- [`uv`](https://docs.astral.sh/uv/) (installs Pillow automatically)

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
| `--cols N` | Grid columns (`light`: auto square-ish; `dark`: 7) |
| `--title TEXT` | Custom headline |
| `--captions` | Show title and author under each cover |
| `--story [PATH]` | Render 9:16 Story image (default `wrapped_story.png`) |
| `--profile PATH` | Profile JSON path (default `profile.json`) |
| `--user NAME` | Override username in header |
| `--no-logo` | Omit StoryGraph mark from footer |
| `--wall PATH` | Wall output path (default `wrapped_wall.png`) |
| `--count PATH` | Count output path (default `wrapped_count.png`) |

## Assets

- `fonts/` — Poppins (SIL OFL, see [`fonts/OFL.txt`](fonts/OFL.txt))
- `brand/logo-no-text.png` — StoryGraph mark
