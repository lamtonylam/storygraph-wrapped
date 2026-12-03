"""Match scraped StoryGraph books to the StoryGraph CSV export and keep
only the ones finished in a given year.

Matching is by ISBN/UID first (normalised: hyphens/spaces stripped,
ISBN-10 converted to ISBN-13), with a normalised-title fallback for rows
that lack an ISBN (e.g. borrowed/duplicate entries).

Usage:
    uv run match.py books.json <export.csv> --year 2026 [--out matched.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from pathlib import Path


def norm_isbn(value: str) -> str:
    v = re.sub(r"[^0-9A-Za-z]", "", value or "").upper()
    if len(v) == 10 and v[:9].isdigit():
        # ISBN-10 -> ISBN-13 (Bookland 978 prefix)
        core = "978" + v[:9]
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(core))
        return core + str((10 - total % 10) % 10)
    return v


def norm_title(value: str) -> str:
    # Drop subtitle after ':' and bracketed series markers, fold accents,
    # lowercase, collapse whitespace.
    t = re.split(r"\s*[:：]\s*", value or "", maxsplit=1)[0]
    t = re.sub(r"\s*\([^)]*\)\s*$", "", t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-z0-9]+", " ", t.lower())
    return t.strip()


def date_key(value: str) -> str:
    """'2026/08' / '2026/08/07' -> sortable zero-padded key."""
    parts = [p.zfill(2) for p in (value or "").split("/") if p]
    return "/".join(parts) if parts else ""


def matches_year(value: str | None, year: int) -> bool:
    """True when `value` (e.g. '2026', '2026/08', '2026/08/07') belongs to `year`."""
    s = (value or "").strip()
    y = str(year)
    return s == y or s.startswith(f"{y}/")


def _is_year_read(row: dict, year: int) -> bool:
    return row.get("Read Status") == "read" and matches_year(row.get("Last Date Read"), year)


def load_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _pick_candidate(cands: list[dict], year: int) -> dict | None:
    if not cands:
        return None
    return next((c for c in cands if _is_year_read(c, year)), None) or next(
        (c for c in cands if matches_year(c.get("Last Date Read"), year)), None
    ) or cands[0]


def match(scraped: list[dict], rows: list[dict], year: int) -> list[dict]:
    by_isbn: dict[str, list[dict]] = {}
    by_title: dict[str, list[dict]] = {}
    for r in rows:
        isbn = norm_isbn(r.get("ISBN/UID", ""))
        if isbn:
            by_isbn.setdefault(isbn, []).append(r)
        title_key = norm_title(r.get("Title", ""))
        if title_key:
            by_title.setdefault(title_key, []).append(r)

    out = []
    for b in scraped:
        row = _pick_candidate(by_isbn.get(norm_isbn(b.get("isbn", "")), []), year)
        how = "isbn"
        if row is None:
            row = _pick_candidate(by_title.get(norm_title(b.get("title", "")), []), year)
            how = "title"
        if row is None:
            print(f"  !! no CSV row for scraped book: {b.get('title', '')!r}", file=sys.stderr)
            continue

        if not _is_year_read(row, year):
            continue

        last_read = row.get("Last Date Read") or ""
        csv_authors = row.get("Authors", "")
        author = b.get("author", "")
        contributors = list(b.get("contributors", []))
        genres = list(b.get("genres", []))
        pages = b.get("pages")
        if csv_authors:
            primary_csv = csv_authors.split(",")[0].strip()
            if not author:
                author = primary_csv
            elif primary_csv and primary_csv.lower() != author.lower():
                idx = next((i for i, c in enumerate(contributors) if c.lower() == primary_csv.lower()), None)
                if idx is not None:
                    contributors.pop(idx)
                    contributors.insert(0, author)
                    author = primary_csv

        out.append(
            {
                **b,
                "author": author,
                "contributors": contributors,
                # Normalised so older books.json files get the same schema.
                "genres": genres,
                "pages": pages,
                "csv_title": row.get("Title", ""),
                "csv_authors": csv_authors,
                "read_status": row.get("Read Status", ""),
                "last_date_read": last_read,
                "dates_read": row.get("Dates Read", ""),
                "rating": row.get("Star Rating", ""),
                "format": row.get("Format") or b.get("format", ""),
                "matched_by": how,
                "_sort": date_key(last_read),
            }
        )

    out.sort(key=lambda x: x["_sort"])
    for o in out:
        o.pop("_sort")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("books", help="books.json from scrape.py")
    ap.add_argument("csv", help="StoryGraph CSV export")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--out", default="matched.json")
    args = ap.parse_args()

    scraped = json.loads(Path(args.books).read_text(encoding="utf-8"))
    rows = load_csv(Path(args.csv))
    year_rows = [r for r in rows if _is_year_read(r, args.year)]
    print(f"scraped: {len(scraped)}  csv: {len(rows)}  csv read in {args.year}: {len(year_rows)}")

    matched = match(scraped, rows, args.year)
    if len(matched) < len(year_rows):
        matched_keys = {(norm_isbn(m.get("isbn", "")), norm_title(m.get("csv_title", ""))) for m in matched}
        for r in year_rows:
            if (norm_isbn(r.get("ISBN/UID", "")), norm_title(r.get("Title", ""))) not in matched_keys:
                print(
                    f"  !! CSV book read in {args.year} not in scraped list: {r.get('Title', '')!r}",
                    file=sys.stderr,
                )

    Path(args.out).write_text(json.dumps(matched, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"matched {len(matched)} books read in {args.year} -> {args.out}")
    for m in matched:
        print(f"  {m['last_date_read']:>10}  [{m['matched_by']:>5}]  {m['title'][:55]}  ({m['rating'] or '-'}★)")


if __name__ == "__main__":
    main()
