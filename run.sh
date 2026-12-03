#!/usr/bin/env bash
# StoryGraph Wrapped — end to end.
#
#   ./run.sh <storygraph-username> <export.csv> <year> [style] [cols]
#
# Example:
#   ./run.sh einesruoka ~/Downloads/xxxx.csv 2026
#   ./run.sh einesruoka ~/Downloads/xxxx.csv 2026 dark 7
set -euo pipefail

USER_NAME="${1:?usage: run.sh <username> <export.csv> <year> [style] [cols]}"
CSV="${2:?usage: run.sh <username> <export.csv> <year> [style] [cols]}"
YEAR="${3:?usage: run.sh <username> <export.csv> <year> [style] [cols]}"
STYLE="${4:-light}"
COLS="${5:-}"

case "$CSV" in
  /*) ;;
  *) CSV="$PWD/$CSV" ;;
esac

cd "$(dirname "$0")"

# 1. Scrape the "Read" list at 100 / page (all books in one request) plus the
#    profile picture for the card header.
uv run scrape.py "$USER_NAME" --out books.json --profile-out profile.json

# 2. Match to the CSV export and keep only books finished in $YEAR.
uv run match.py books.json "$CSV" --year "$YEAR" --out matched.json

# 3. Download covers and render the photo wall, the count image, the story,
#    the top-genres card and the total-pages card. (Genres/pages need a fresh
#    scrape; older matched.json files are skipped with a warning.)
if [ -n "$COLS" ]; then
  uv run wall.py matched.json --year "$YEAR" --style "$STYLE" --story --cols "$COLS"
else
  uv run wall.py matched.json --year "$YEAR" --style "$STYLE" --story
fi

echo
echo "Done -> wrapped_wall.png, wrapped_count.png, wrapped_story.png, wrapped_genres.png and wrapped_pages.png ($STYLE)"
