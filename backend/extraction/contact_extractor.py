"""
Contact info extractor — find emails, phone numbers, addresses, and social links.

Uses regex patterns and HTML tag analysis to extract contact information
from page text and HTML.

PHONE NUMBER STRATEGY:
- Primary: Extract from <a href="tel:..."> links (most reliable, zero false positives)
- Secondary: Regex on visible text ONLY, requiring either:
  - A leading "+" (international format)
  - Or appearing near phone-related keywords ("phone", "call", "tel", etc.)
- Numbers from CSS, image paths, dates, etc. are NOT matched.
"""

import re
import logging
from urllib.parse import urlparse

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


# ── Regex Patterns ───────────────────────────────────────────────────

_EMAIL_RE = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
)

# Phone regex — STRICT: requires "+" prefix for international numbers
# or standard parenthesized area codes like (123) 456-7890
_PHONE_STRICT_RE = re.compile(
    r"""
    (?:
        \+\d{1,3}[\s\-.]?\(?\d{1,4}\)?[\s\-.]?\d{2,4}[\s\-.]?\d{2,5}   # +91 8128780878
        | \(\d{3}\)[\s.\-]?\d{3}[\s.\-]?\d{4}                            # (123) 456-7890
    )
    """,
    re.VERBOSE,
)

# Social media URL patterns
_SOCIAL_PATTERNS: dict[str, re.Pattern] = {
    "twitter":   re.compile(r"https?://(?:www\.)?(?:twitter|x)\.com/(\w+)", re.I),
    "linkedin":  re.compile(r"https?://(?:www\.)?linkedin\.com/(?:company|in)/[\w\-]+", re.I),
    "facebook":  re.compile(r"https?://(?:www\.)?facebook\.com/[\w.\-]+", re.I),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/[\w.\-]+", re.I),
    "youtube":   re.compile(r"https?://(?:www\.)?youtube\.com/(?:c/|channel/|@)[\w\-]+", re.I),
    "github":    re.compile(r"https?://(?:www\.)?github\.com/[\w\-]+", re.I),
    "tiktok":    re.compile(r"https?://(?:www\.)?tiktok\.com/@[\w.\-]+", re.I),
}

# Emails to exclude (common false positives from known junk domains)
_JUNK_EMAIL_DOMAINS = frozenset({
    "example.com", "example.org", "test.com",
    "sentry.io", "wixpress.com", "w3.org",
    "schema.org", "googleapis.com", "gravatar.com",
    "beispiel.de",  # German placeholder domain
})

# Extensions that appear in filename-as-email false positives
# e.g. "logo@2x.webp", "icon@3x.png"
_EMAIL_ASSET_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".svg", ".ico", ".bmp", ".woff", ".woff2",
    ".js", ".css", ".map",
})

# Max TLD length: longest real TLDs are 6 chars (.museum, .travel).
# Anything longer (e.g. "desupport" from "hello@site.desupport") is junk.
_MAX_TLD_LENGTH = 8

# Street type keywords (English + German) for address regex
_STREET_TYPES = (
    r"Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Lane|Ln\.?|"
    r"Drive|Dr\.?|Boulevard|Blvd\.?|Way|Place|Pl\.?|"
    r"Suite|Ste\.?|Floor|Fl\.?|"
    # German
    r"Stra\u00dfe|Str\.?|Weg|Platz|Allee|Gasse"
)

# Plain-text address regex: street number + capitalized name + type keyword
# Stops at sentence-ending punctuation so blog text doesn't get matched
_ADDRESS_RE = re.compile(
    r'(?<!\d)'                              # not preceded by a digit
    r'\b(\d{1,5})\s+'                       # street number: 1-5 digits only
    r'([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})\s+'  # 1-4 capitalized words
    r'(' + _STREET_TYPES + r')\b'          # street type keyword
    r'[^.!?\n]{0,100}',                    # up to 100 chars, stop at sentence end
    re.I
)

# Words that strongly indicate a false-positive address match
_ADDR_FP_WORDS = frozenset({
    "jobs", "stelle", "stellen", "listing", "stand", "data", "analyst",
    "engineer", "developer", "manager", "including", "roles", "companies",
    "erfasste", "anzeigen", "currently", "open", "reported", "since",
    "found", "results", "items", "available", "shows", "indicates",
    "making", "leading", "closing", "accounts",
})


def extract_contact_info(
    html: str,
    raw_text: str = "",
) -> dict:
    """
    Extract all contact information from a page.

    Returns:
        {
            "emails": ["contact@example.com", ...],
            "phones": ["+1-800-000-0000", ...],
            "addresses": ["123 Main St, ...", ...],
            "social_links": {"twitter": "https://...", "linkedin": "https://...", ...},
        }
    """
    result = {
        "emails": [],
        "phones": [],
        "addresses": [],
        "social_links": {},
    }

    soup = None
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        try:
            soup = BeautifulSoup(html, "html.parser")
        except Exception:
            pass

    # ── Emails — from HTML + text ──
    combined_text = f"{raw_text}\n{html}" if raw_text else html
    emails = set()
    for match in _EMAIL_RE.finditer(combined_text):
        email = match.group(0).lower().rstrip(".")
        domain = email.split("@")[1] if "@" in email else ""

        # Skip known junk domains
        if domain in _JUNK_EMAIL_DOMAINS:
            continue

        # F5: Multi-layer email validation
        if not _is_valid_email(email):
            continue

        emails.add(email)
    result["emails"] = sorted(emails)

    # ── Phones — STRICT extraction ──
    phones: set[str] = set()

    # Strategy 1: tel: links (most reliable — site explicitly marks these as phone numbers)
    if soup:
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith("tel:"):
                phone = href[4:].strip()
                # Clean up common tel: link formatting
                phone = phone.replace("%20", " ").replace("%2B", "+")
                digits_only = re.sub(r"\D", "", phone)
                if 7 <= len(digits_only) <= 15:
                    phones.add(phone)

    # Strategy 2: Strict regex on visible text only (not HTML source)
    # Use raw_text (which is cleaned of HTML tags) to avoid matching CSS/JS numbers
    visible_text = raw_text or ""
    if visible_text:
        for match in _PHONE_STRICT_RE.finditer(visible_text):
            phone = match.group(0).strip()
            digits_only = re.sub(r"\D", "", phone)
            if 7 <= len(digits_only) <= 15:
                phones.add(phone)

    result["phones"] = sorted(phones)

    # ── Addresses — from <address> tag + plain-text heuristic ──
    addresses: list[str] = []
    seen_addresses: set[str] = set()

    # Strategy 1: <address> tags (highest confidence)
    if soup:
        for addr_tag in soup.find_all("address"):
            addr_text = addr_tag.get_text(separator=", ", strip=True)
            if addr_text and len(addr_text) > 10:
                normalized = addr_text.strip()
                if normalized not in seen_addresses:
                    seen_addresses.add(normalized)
                    addresses.append(normalized)

    # Strategy 2: F4 — tighter plain-text regex with false-positive guard
    visible_for_addr = raw_text or ""
    if visible_for_addr:
        for match in _ADDRESS_RE.finditer(visible_for_addr):
            addr = match.group(0).strip()
            if _is_valid_address(addr) and addr not in seen_addresses:
                seen_addresses.add(addr)
                addresses.append(addr)

    result["addresses"] = addresses

    # ── Social Links ──
    social: dict[str, str] = {}
    for platform, pattern in _SOCIAL_PATTERNS.items():
        match = pattern.search(html)
        if match:
            social[platform] = match.group(0)
    result["social_links"] = social

    return result


# ── Private validation helpers ─────────────────────────────────────────────────

def _is_valid_email(email: str) -> bool:
    """
    F5: Multi-layer email validation beyond the basic regex.

    Catches false positives from:
    - Image filename @ suffixes ("logo@2x.webp", "icon@3x.png")
    - Truncated/concatenated TLDs ("hello@kariyan.desupport")
    - Single-char local parts ("e@i.mq")
    - Placeholder emails ("name@beispiel.de" caught by domain blocklist)
    """
    if not email or "@" not in email:
        return False

    local, _, domain = email.partition("@")

    # Local part must be at least 2 meaningful chars
    if len(local) < 2:
        return False

    # Domain must have at least one dot
    if "." not in domain:
        return False

    # TLD must be 2–8 chars (longest real TLDs: .museum = 6, .travel = 6)
    tld = domain.rsplit(".", 1)[-1]
    if not (2 <= len(tld) <= _MAX_TLD_LENGTH):
        return False

    # Domain part must be at least 4 chars total (e.g. "x.de" is OK, "@.x" is not)
    if len(domain) < 4:
        return False

    # Reject if the email string ends with an image/asset extension
    # Catches: "logo@2x.webp", "font@1x.woff2"
    for ext in _EMAIL_ASSET_EXTENSIONS:
        if email.endswith(ext):
            return False
        if ext in domain:
            return False

    return True


def _is_valid_address(addr: str) -> bool:
    """
    F4: Validate that a regex-matched string is likely a real physical address.

    Rejects:
    - Too short or too long strings
    - Strings containing job/statistics vocabulary (kariyan.de false positives)
    - Strings that are clearly sentence fragments
    """
    _MIN_LEN = 12
    _MAX_LEN = 200  # addresses beyond 200 chars are almost certainly false positives

    if not (_MIN_LEN <= len(addr) <= _MAX_LEN):
        return False

    # Reject if any false-positive indicator word is present
    words_lower = set(addr.lower().split())
    if words_lower & _ADDR_FP_WORDS:
        return False

    return True
