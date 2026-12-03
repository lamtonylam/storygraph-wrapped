"""Scrape the "Read" books list from a public StoryGraph profile.

StoryGraph's books-read page has a "per page" selector whose "100 / page"
option is served as `?per_page=100`, which renders the whole list (cover
image URL, title, author, ISBN, format) in one HTML response, so no
headless browser / infinite scrolling is needed.

Usage:
    uv run scrape.py <username> [--out books.json]

Example:
    uv run scrape.py einesruoka
"""
from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent
HOST = "app.thestorygraph.com"
CDN_HOST = "cdn.thestorygraph.com"
BASE_URL = f"https://{HOST}/books-read/{{username}}?per_page=100"
PROFILE_URL = f"https://{HOST}/profile/{{username}}"
AVATAR_DIR = ROOT / "avatars"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
)
MAX_REDIRECTS = 5
MAX_PAGES = 50
PAGES_RE = re.compile(r"(\d[\d,]*)\s+pages?\b", re.IGNORECASE)


class BookPaneParser(HTMLParser):
    """Pull one record per `data-book-id` pane from the read-books list.

    StoryGraph renders a desktop and a mobile copy of each pane; we key on
    the book id so each book is only emitted once.
    """

    def __init__(self) -> None:
        super().__init__()
        self.books: dict[str, dict] = {}
        self._cur: dict | None = None
        self._field: str | None = None
        self._edition_depth = 0  # inside the "edition-info" block
        self._in_edition_label = False
        self._tag_title = ""
        self._in_title_h3 = False
        self._title_parts: list[str] = []
        self._author_parts: list[str] = []
        self._tag_section_depth = 0  # inside div.book-pane-tag-section (genre pills)
        self._in_genre_span = False
        self._genre_parts: list[str] = []
        self._toggle_info_depth = 0  # inside span.toggle-edition-info-link ("N pages ...")
        self._toggle_info_parts: list[str] = []

    def _reset_transient(self) -> None:
        """Drop every in-flight flag/buffer (title, author, edition, tags, toggle info)."""
        self._field = None
        self._edition_depth = 0
        self._in_edition_label = False
        self._tag_title = ""
        self._in_title_h3 = False
        self._title_parts.clear()
        self._author_parts.clear()
        self._tag_section_depth = 0
        self._in_genre_span = False
        self._genre_parts.clear()
        self._toggle_info_depth = 0
        self._toggle_info_parts.clear()

    def _flush_title(self) -> None:
        if self._cur is not None and self._title_parts and "title" not in self._cur:
            title = "".join(self._title_parts).strip()
            if title:
                self._cur["title"] = title
        self._title_parts.clear()
        self._in_title_h3 = False
        if self._field == "title":
            self._field = None

    def _flush_author(self) -> None:
        if self._cur is not None and self._author_parts:
            name = "".join(self._author_parts).strip()
            if name:
                self._cur["contributors"].append(name)
        self._author_parts.clear()
        if self._field == "author":
            self._field = None

    def _flush_genre(self) -> None:
        self._in_genre_span = False
        text = "".join(self._genre_parts).strip()
        self._genre_parts.clear()
        if text and self._cur is not None:
            self._cur.setdefault("genres", []).append(text)

    def _flush_toggle_info(self) -> None:
        self._toggle_info_depth = 0
        text = "".join(self._toggle_info_parts)
        self._toggle_info_parts.clear()
        if self._cur is None or "pages" in self._cur:
            return
        m = PAGES_RE.search(text)
        if m:
            self._cur["pages"] = int(m.group(1).replace(",", ""))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        bid = a.get("data-book-id") or ""
        cls = a.get("class") or ""
        src = a.get("src") or ""
        alt = a.get("alt") or ""

        # Any element carrying data-book-id belongs to that book's pane.
        if bid:
            if bid not in self.books:
                self._flush_title()
                self._flush_author()
                self._reset_transient()
                self.books[bid] = {"id": bid, "contributors": []}
            elif self.books[bid] is not self._cur:
                # Re-entering the same book (mobile copy): nothing else carries over.
                self._flush_title()
                self._flush_author()
                self._reset_transient()
            self._cur = self.books[bid]

        if self._cur is None:
            return

        # Genre pills: <div class="book-pane-tag-section ..."> holds a desktop and a
        # mobile <div>, each with the same <span class="... text-teal-700 ...">genre</span>
        # pills (mood/pace pills are text-pink-500 and must be ignored). Match on exact
        # class tokens: "hover:text-cyan-700" etc. must not count.
        if tag == "div" and ("book-pane-tag-section" in cls.split() or self._tag_section_depth):
            self._tag_section_depth += 1
        elif self._tag_section_depth and tag == "span" and "text-teal-700" in cls.split():
            self._in_genre_span = True
            self._genre_parts.clear()

        # Page count: the outer <span class="toggle-edition-info-link ..."> holds the
        # text "378 pages • digital • 2022" with nested separator <span>s and an <svg>.
        if tag == "span" and "toggle-edition-info-link" in cls.split():
            self._toggle_info_depth = 1
            self._toggle_info_parts.clear()
        elif self._toggle_info_depth and tag == "span":
            self._toggle_info_depth += 1

        if tag == "p" and self._in_title_h3:
            # StoryGraph leaves the <h3> open around the author <p>; a browser
            # implicitly closes it, so mirror that here.
            self._flush_title()

        if tag == "div" and ("edition-info" in cls.split() or self._edition_depth):
            self._edition_depth += 1
        elif self._edition_depth:
            if tag == "span" and "font-semibold" in cls.split():
                self._in_edition_label = True
            elif tag == "p" and self._field is None:
                self._field = "edition_pending"

        # Cover image: <img class="..." alt="Title  by Author" src="https://cdn...">
        is_cover = tag == "img" and src.startswith(f"https://{CDN_HOST}/") and " by " in alt
        if is_cover and not self._cur.get("cover_url"):
            self._cur["cover_url"] = src
            self._cur["cover_alt"] = alt

        if tag == "h3" and "text-xl" in cls.split():
            self._in_title_h3 = True
            self._title_parts.clear()
            self._field = "title"
        elif tag == "a" and "/authors/" in (a.get("href") or ""):
            # Author link; may be preceded by "(Translator)"/"(Narrator)" text.
            self._author_parts.clear()
            self._field = "author"

    def handle_endtag(self, tag):
        if self._cur is None:
            return
        if tag == "div" and self._edition_depth:
            self._edition_depth -= 1
            if not self._edition_depth:
                self._field = None
                self._in_edition_label = False
                self._tag_title = ""
        if tag == "span" and self._in_edition_label:
            self._in_edition_label = False
        if tag == "h3" and self._in_title_h3:
            self._flush_title()
        if tag == "a" and self._field == "author":
            self._flush_author()
        if tag == "span" and self._in_genre_span:
            self._flush_genre()
        if tag == "div" and self._tag_section_depth:
            self._tag_section_depth -= 1
            if not self._tag_section_depth:
                self._in_genre_span = False
        if tag == "span" and self._toggle_info_depth:
            self._toggle_info_depth -= 1
            if not self._toggle_info_depth:
                self._flush_toggle_info()

    def handle_data(self, data):
        if self._cur is None:
            return

        # Buffer tag/toggle text first so the title/author early returns can't starve it.
        if self._toggle_info_depth:
            self._toggle_info_parts.append(data)
        if self._in_genre_span:
            self._genre_parts.append(data)

        if self._in_title_h3 and self._field == "title":
            if "title" not in self._cur:
                self._title_parts.append(data)
            return

        if self._field == "author":
            self._author_parts.append(data)
            return

        d = data.strip()
        if not d:
            return

        if self._edition_depth:
            if self._in_edition_label:
                self._tag_title = d.rstrip(":").lower()
            elif self._field == "edition_pending" and self._tag_title:
                key = {
                    "isbn/uid": "isbn",
                    "format": "format",
                    "language": "language",
                    "original pub year": "pub_year",
                    "edition pub date": "pub_date",
                    "publisher": "publisher",
                }.get(self._tag_title)
                if key:
                    self._cur[key] = d
                self._tag_title = ""

    def close(self) -> None:
        self._flush_title()
        self._flush_author()
        self._flush_genre()
        self._flush_toggle_info()
        super().close()


def _http_get(url: str, allowed_host: str, accept: str | None = None) -> bytes:
    """GET an HTTPS URL restricted to `allowed_host`, following same-host redirects."""
    prefix = f"https://{allowed_host}/"
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept

    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not current.startswith(prefix):
            raise ValueError(f"refusing to fetch non-{allowed_host} URL: {current}")
        parts = urlsplit(current)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        conn = http.client.HTTPSConnection(allowed_host, timeout=30)
        try:
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                resp.read()
                if not loc:
                    raise RuntimeError(f"HTTP {resp.status} without Location for {current}")
                current = urljoin(current, loc)
                continue
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} for {current}")
            return resp.read()
        finally:
            conn.close()
    raise RuntimeError(f"too many redirects for {url}")


def fetch(url: str) -> str:
    """GET a StoryGraph URL over TLS (HTTPSConnection is https-only by construction)."""
    return _http_get(url, HOST, accept="text/html").decode("utf-8", "replace")


def parse_total(html: str) -> int | None:
    m = re.search(r"search-results-count[^>]*>\s*(\d+)\s+book", html)
    return int(m.group(1)) if m else None


def parse_avatar(html: str) -> str | None:
    """Profile picture URL from a profile page: the <img> whose alt ends with
    "profile picture" (the page renders it twice; first wins)."""
    for m in re.finditer(r"<img\b[^>]*>", html):
        tag = m.group(0)
        if not re.search(r'\balt=(["\'])[^"\']*profile picture[^"\']*\1', tag):
            continue
        src = re.search(rf'\bsrc=(["\'])(https://{re.escape(CDN_HOST)}/[^"\']+)\1', tag)
        if src:
            return unescape(src.group(2))
    return None


def fetch_bytes(url: str) -> bytes:
    """GET a cover/avatar asset from the StoryGraph CDN (https-only)."""
    return _http_get(url, CDN_HOST)


def _stored_avatar_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def scrape_profile(username: str, previous: dict | None = None) -> dict:
    """Username + cached avatar for the card header.

    Best effort, and cumulative: whatever the previous profile.json recorded is
    kept unless it can actually be improved, so a transient fetch error never
    downgrades the header to initials. A re-download only happens when the
    profile page reports a different picture."""
    profile = dict(previous or {})
    profile["username"] = username
    profile.setdefault("avatar_url", None)
    profile.setdefault("avatar_path", None)

    try:
        avatar_url = parse_avatar(fetch(PROFILE_URL.format(username=quote(username, safe=""))))
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"warning: could not read profile page ({exc}); keeping the cached avatar", file=sys.stderr)
        return profile
    if not avatar_url:
        print("warning: no profile picture found; header will use initials", file=sys.stderr)
        return profile

    profile["avatar_url"] = avatar_url
    path = AVATAR_DIR / f"{avatar_slug(username)}.img"  # raw bytes; Pillow detects the format
    stored = _stored_avatar_path(path)
    if path.exists() and profile["avatar_url"] == (previous or {}).get("avatar_url"):
        profile["avatar_path"] = stored
        return profile  # already cached
    try:
        AVATAR_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(fetch_bytes(avatar_url))
        profile["avatar_path"] = stored
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"warning: could not download avatar ({exc})", file=sys.stderr)
        if path.exists():
            profile["avatar_path"] = stored
    return profile


def avatar_slug(username: str) -> str:
    """Filename-safe form of a username (it arrives from argv)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", username) or "profile"


def read_profile(path: Path) -> dict | None:
    """Previous profile.json, if it is there and usable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _parse_books_page(html: str) -> list[dict]:
    p = BookPaneParser()
    p.feed(html)
    p.close()

    books = []
    for b in p.books.values():
        # First author link is the primary author; the rest are contributors.
        # Each pane is rendered twice (desktop + mobile), so de-duplicate in order.
        contribs: list[str] = []
        seen: set[str] = set()
        for c in b.get("contributors", []):
            if c and c.lower() not in seen:
                seen.add(c.lower())
                contribs.append(c)
        b["author"] = contribs[0] if contribs else ""
        b["contributors"] = contribs[1:]
        if "title" not in b:
            # Fall back to alt text: "Title  by Author"
            alt = b.get("cover_alt") or ""
            b["title"] = re.split(r"\s+by\s+", alt)[0].strip()
        b.pop("cover_alt", None)
        b["title"] = unescape(b["title"]).strip()
        # Genres are rendered twice per pane (desktop + mobile pills): de-duplicate in
        # order. Always emit a list; `pages` stays absent when unknown.
        genres: list[str] = []
        seen_genres: set[str] = set()
        for g in b.get("genres", []):
            g = unescape(g).strip()
            if g and g.lower() not in seen_genres:
                seen_genres.add(g.lower())
                genres.append(g)
        b["genres"] = genres
        books.append(b)
    return books


def scrape(username: str) -> list[dict]:
    base_url = BASE_URL.format(username=quote(username, safe=""))
    books_by_id: dict[str, dict] = {}
    total: int | None = None

    for page in range(1, MAX_PAGES + 1):
        url = base_url if page == 1 else f"{base_url}&page={page}"
        html = fetch(url)
        if page == 1:
            total = parse_total(html)
        page_books = _parse_books_page(html)
        added = 0
        for b in page_books:
            if b["id"] not in books_by_id:
                books_by_id[b["id"]] = b
                added += 1
        if total is None or len(books_by_id) >= total or added == 0:
            break

    books = list(books_by_id.values())
    if total is not None and total != len(books):
        print(f"warning: page says {total} books but parsed {len(books)}", file=sys.stderr)
    return books


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("username", help="StoryGraph username (profile URL slug)")
    ap.add_argument("--out", default="books.json", help="output JSON path")
    ap.add_argument("--profile-out", default="profile.json", help="output JSON path for username + avatar")
    args = ap.parse_args()

    books = scrape(args.username)
    Path(args.out).write_text(json.dumps(books, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"saved {len(books)} books to {args.out}")
    profile = scrape_profile(args.username, read_profile(Path(args.profile_out)))
    Path(args.profile_out).write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"saved profile to {args.profile_out} (avatar: {profile['avatar_path'] or 'none'})")
    for b in books:
        print(f"  {b.get('isbn', '?'):>16}  {b['title'][:60]}")


if __name__ == "__main__":
    main()
