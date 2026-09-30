"""
Universal content extractor — extract structured text, media, and links from any HTML page.

This module does NOT classify page types or extract domain-specific data.
It extracts the universal content every page has: headings, paragraphs,
lists, tables, images, videos, and links.
"""

import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from backend.core.models import PageData
from backend.discovery.link_extractor import extract_all_links

logger = logging.getLogger(__name__)

# Tags whose text we strip entirely (nav/footer kept — they have useful links)
_STRIP_TAGS = {"script", "style", "noscript", "svg", "path"}

# F3 — SPA loading-shell detection signals
# Any page with very few words AND one of these strings is a JS loading placeholder
_SPA_SHELL_SIGNALS = [
    # Next.js RSC bootstrap marker (present in ALL Next.js 13+ pages)
    "self.__next_f",
    # React root with nothing rendered yet
    '<div id="root"></div>',
    '<div id="__next"></div>',
    # Nuxt.js loading placeholder
    '<div id="__nuxt"></div>',
    # Angular bootstrap element with no content
    "<app-root></app-root>",
    # Gatsby SSR placeholder
    "gatsby-ssr-html-placeholder",
]


class ContentExtractor:
    """
    Extracts universal page content from raw HTML into a PageData object.

    Usage:
        extractor = ContentExtractor()
        page = extractor.extract(html, url="https://example.com/about", depth=1)
    """

    def extract(
        self,
        html: str,
        url: str = "",
        depth: int = 0,
        fetch_stage: str = "",
        markdown_text: str = "",
    ) -> PageData:
        """Extract all content from an HTML page, or from markdown as fallback."""
        page = PageData(url=url, depth=depth, fetch_stage=fetch_stage)

        if not html:
            # Markdown fallback: extract what we can from markdown-only responses
            if markdown_text:
                return self._extract_from_markdown(page, markdown_text, url)
            return page

        try:
            soup = BeautifulSoup(html, "lxml")
        except Exception:
            soup = BeautifulSoup(html, "html.parser")

        # Page title
        title_tag = soup.find("title")
        if title_tag:
            page.page_title = title_tag.get_text(strip=True)

        # Build a "content-only" soup for text extraction
        content_soup = self._get_content_soup(soup)

        # Headings
        page.headings = self._extract_headings(content_soup)

        # Paragraphs
        page.paragraphs = self._extract_paragraphs(content_soup)

        # Lists
        page.lists = self._extract_lists(content_soup)

        # Tables
        page.tables = self._extract_tables(content_soup)

        # Images
        page.images = self._extract_images(soup, url)

        # Videos
        page.videos = self._extract_videos(soup)

        # Links (internal / external) — multi-strategy: HTML + markdown
        page.internal_links, page.external_links = extract_all_links(html, url, markdown_text)

        # Raw text + word count
        page.raw_text = self._extract_raw_text(content_soup)
        page.word_count = len(page.raw_text.split())

        logger.debug(
            f"[extract] {url} → {page.word_count} words, "
            f"{len(page.headings.get('h1', []))} h1, "
            f"{len(page.images)} images, "
            f"{len(page.internal_links)} int links"
        )

        return page

    def _extract_from_markdown(
        self,
        page: PageData,
        md: str,
        url: str = "",
    ) -> PageData:
        """
        Parse headings, paragraphs, lists, and links from markdown text.

        F6: Also parses Jina Reader's metadata header block:
            Title: <page title>
            URL Source: <url>
            Published Time: <date>
            Description: <desc>
            ---

        Used as a fallback when HTML is not available.
        Tables, images, and videos are left empty (Jina strips images by default).
        """
        headings: dict[str, list[str]] = {}
        paragraphs: list[str] = []
        current_list: list[str] = []
        all_lists: list[list[str]] = []

        # F6: Parse Jina Reader / r.jina.ai metadata header.
        # Jina prefixes its markdown responses with key: value lines
        # followed by a "---" separator before the actual page content.
        in_header = True  # assume we're in the header until we hit "---"

        for line in md.splitlines():
            stripped = line.strip()

            # "---" ends the Jina header block
            if in_header and stripped == "---":
                in_header = False
                continue

            # Parse Jina header key: value pairs
            if in_header and ":" in stripped:
                key, _, value = stripped.partition(":")
                key_lower = key.strip().lower()
                value = value.strip()
                if key_lower == "title" and value and not page.page_title:
                    page.page_title = value
                elif key_lower == "description" and value and not page.meta_description:
                    page.meta_description = value
                # Skip other header fields (URL Source, Published Time, etc.)
                continue
            else:
                # Any non-kv line also ends the header if we haven't hit "---"
                in_header = False

            # Headings: # H1, ## H2, etc.
            heading_match = re.match(r'^(#{1,6})\s+(.+)$', stripped)
            if heading_match:
                level = len(heading_match.group(1))
                text = re.sub(r" {2,}", " ", heading_match.group(2)).strip()
                if text:
                    key = f"h{min(level, 6)}"
                    headings.setdefault(key, []).append(text)
                # Flush any pending list
                if current_list:
                    all_lists.append(current_list)
                    current_list = []
                continue

            # List items: lines starting with - or *
            if stripped.startswith(("-", "*")) and len(stripped) > 2:
                item = stripped.lstrip("-* ").strip()
                if item:
                    current_list.append(item)
                continue

            # Flush list on non-list line
            if current_list:
                all_lists.append(current_list)
                current_list = []

            # Paragraphs: non-empty lines not starting with #, -, *, >, |
            if stripped and not stripped.startswith(("#", ">", "|")):
                if len(stripped) > 20:
                    paragraphs.append(stripped)

        # Flush last list
        if current_list:
            all_lists.append(current_list)

        page.headings = headings
        page.paragraphs = paragraphs
        page.lists = [lst for lst in all_lists if len(lst) >= 2]

        # Links from markdown — reuse multi-strategy extractor
        page.internal_links, page.external_links = extract_all_links("", url, md)

        # Raw text + word count.
        # Exclude the Jina header section from word count to avoid inflating it.
        body_start = md.find("\n---\n")
        body_md = md[body_start + 5:] if body_start != -1 else md
        page.raw_text = body_md
        page.word_count = len(body_md.split())

        logger.debug(
            f"[extract/md] {url} → {page.word_count} words from markdown fallback "
            f"(title={bool(page.page_title)})"
        )

        return page

    # ── Private helpers ──────────────────────────────────────────────

    @staticmethod
    def _get_content_soup(soup: BeautifulSoup) -> BeautifulSoup:
        """
        Return a copy with script/style/noscript/svg removed.
        Keeps nav and footer (they contain useful text/links).
        """
        clone = BeautifulSoup(str(soup), "lxml")
        for tag in clone.find_all(_STRIP_TAGS):
            tag.decompose()
        return clone

    @staticmethod
    def _extract_headings(soup: BeautifulSoup) -> dict[str, list[str]]:
        """Extract h1–h6 headings.

        F2: Uses separator=" " so sibling inline elements (React/Vue/Angular
        component boundaries) don't merge into concatenated words like
        "WhyArcbizz?" instead of "Why Arcbizz?".
        """
        headings: dict[str, list[str]] = {}
        for level in range(1, 7):
            tag_name = f"h{level}"
            found = []
            for h in soup.find_all(tag_name):
                # separator=" " prevents sibling-node text concatenation
                text = h.get_text(separator=" ", strip=True)
                # Collapse any double-spaces that separator injection creates
                text = re.sub(r" {2,}", " ", text).strip()
                if text:
                    found.append(text)
            if found:
                headings[tag_name] = found
        return headings

    @staticmethod
    def _extract_paragraphs(soup: BeautifulSoup) -> list[str]:
        """Extract non-empty paragraph text.

        F2: Uses separator=" " for the same reason as _extract_headings.
        """
        paragraphs = []
        for p in soup.find_all("p"):
            text = p.get_text(separator=" ", strip=True)
            text = re.sub(r" {2,}", " ", text).strip()
            if text and len(text) > 20:  # skip tiny fragments
                paragraphs.append(text)
        return paragraphs

    @staticmethod
    def _extract_lists(soup: BeautifulSoup) -> list[list[str]]:
        """Extract ordered and unordered lists."""
        all_lists = []
        for ul_ol in soup.find_all(["ul", "ol"]):
            # Skip if this is a nested list (will be captured by parent)
            if ul_ol.parent and ul_ol.parent.name in ("li",):
                continue

            items = []
            for li in ul_ol.find_all("li", recursive=False):
                text = li.get_text(strip=True)
                if text:
                    items.append(text)

            if items and len(items) >= 2:  # skip single-item lists
                all_lists.append(items)

        return all_lists

    @staticmethod
    def _extract_tables(soup: BeautifulSoup) -> list[dict]:
        """Extract tables as {headers: [...], rows: [[...]]}."""
        tables = []

        for table in soup.find_all("table"):
            headers = []
            rows = []

            # Headers from <thead> or first <tr> with <th>
            thead = table.find("thead")
            if thead:
                for th in thead.find_all("th"):
                    headers.append(th.get_text(strip=True))
            else:
                first_tr = table.find("tr")
                if first_tr:
                    ths = first_tr.find_all("th")
                    if ths:
                        headers = [th.get_text(strip=True) for th in ths]

            # Data rows
            tbody = table.find("tbody") or table
            for tr in tbody.find_all("tr"):
                cells = tr.find_all(["td", "th"])
                row = [cell.get_text(strip=True) for cell in cells]
                if row and any(row):  # skip empty rows
                    rows.append(row)

            if headers or rows:
                tables.append({"headers": headers, "rows": rows})

        return tables

    @staticmethod
    def _extract_images(soup: BeautifulSoup, page_url: str) -> list[dict]:
        """Extract image metadata."""
        images = []
        seen_srcs: set[str] = set()

        for img in soup.find_all("img"):
            src = img.get("src", "").strip()
            if not src:
                src = img.get("data-src", "").strip()  # lazy-loaded
            if not src:
                continue

            # Resolve relative URLs
            absolute_src = urljoin(page_url, src) if page_url else src

            # Deduplicate
            if absolute_src in seen_srcs:
                continue
            seen_srcs.add(absolute_src)

            # Skip tiny tracking pixels / icons
            width = img.get("width", "")
            height = img.get("height", "")
            if width and height:
                try:
                    if int(width) <= 2 or int(height) <= 2:
                        continue
                except (ValueError, TypeError):
                    pass

            images.append({
                "src": absolute_src,
                "alt": img.get("alt", "").strip(),
                "title": img.get("title", "").strip(),
            })

        return images

    @staticmethod
    def _extract_videos(soup: BeautifulSoup) -> list[str]:
        """Extract video embed URLs (YouTube, Vimeo, <video> tags)."""
        videos: list[str] = []
        seen: set[str] = set()

        # <iframe> embeds (YouTube, Vimeo, etc.)
        for iframe in soup.find_all("iframe", src=True):
            src = iframe["src"]
            if any(vp in src for vp in ("youtube", "vimeo", "dailymotion", "wistia")):
                if src not in seen:
                    seen.add(src)
                    videos.append(src)

        # <video> tags
        for video in soup.find_all("video"):
            src = video.get("src", "")
            if src and src not in seen:
                seen.add(src)
                videos.append(src)
            for source in video.find_all("source"):
                src = source.get("src", "")
                if src and src not in seen:
                    seen.add(src)
                    videos.append(src)

        return videos

    @staticmethod
    def _extract_raw_text(soup: BeautifulSoup) -> str:
        """Extract clean visible text from the page.

        F2: Uses separator=" " so inline elements on React/Vue/Angular sites
        don't merge adjacent text nodes into concatenated words.
        """
        # separator=" " prevents word merging across sibling elements
        text = soup.get_text(separator=" ", strip=True)
        # Collapse multiple spaces (artifacts of the separator) to single space
        text = re.sub(r"[ \t]{2,}", " ", text)
        # Collapse multiple blank lines
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return "\n".join(lines)

    @staticmethod
    def is_spa_shell(html: str, word_count: int) -> bool:
        """F3: Detect if the HTML is a bare SPA loading shell with no real content.

        Returns True when the page has very few visible words AND contains
        known SPA bootstrap signals — indicating the JS framework hasn't
        hydrated yet (i.e., a non-browser stage fetched the raw server HTML).

        Affected frameworks: Next.js 13+ (App Router), Nuxt 3, Angular,
        Create React App, Gatsby.
        """
        if word_count > 80:
            # Enough words present — not a bare shell
            return False
        html_lower = (html or "").lower()
        return any(signal.lower() in html_lower for signal in _SPA_SHELL_SIGNALS)
