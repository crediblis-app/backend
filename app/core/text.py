"""Text helpers shared by content modules: URL slugs and safe rich-text HTML."""

import html as html_lib
import re
import unicodedata
from collections.abc import Awaitable, Callable

import nh3

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
SLUG_MAX_LENGTH = 200


def slugify(value: str, max_length: int = SLUG_MAX_LENGTH) -> str:
    """Turn a title into a URL slug, e.g. "Malaria & Typhoid" -> "malaria-typhoid"."""
    ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:max_length].rstrip("-") or "item"


async def unique_slug(
    base: str, exists: Callable[[str], Awaitable[bool]], max_length: int = SLUG_MAX_LENGTH
) -> str:
    """Return `base`, or `base-2`, `base-3`, ... whichever is not taken yet."""
    candidate, n = base, 1
    while await exists(candidate):
        n += 1
        suffix = f"-{n}"
        candidate = base[: max_length - len(suffix)].rstrip("-") + suffix
    return candidate


# Tags a rich-text editor needs for articles. No scripts, styles, iframes or event handlers.
_ALLOWED_TAGS = {
    "p", "br", "hr", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s", "sub", "sup",
    "blockquote", "code", "pre", "ul", "ol", "li", "a", "img", "figure", "figcaption",
    "table", "thead", "tbody", "tr", "th", "td",
}  # fmt: skip
_ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
}


def sanitize_html(html: str) -> str:
    """Strip anything that could run script in a reader's browser (XSS)."""
    return nh3.clean(
        html,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer nofollow",
    )


_BLOCK_TAG = re.compile(
    r"</?(?:p|br|hr|h[1-6]|li|blockquote|pre|tr|td|th|figcaption)\b[^>]*>", re.I
)


def plain_text(html: str) -> str:
    """Text content of sanitised HTML, whitespace collapsed (for excerpts and validation)."""
    spaced = _BLOCK_TAG.sub(r" \g<0>", html)  # keep words in separate paragraphs apart
    text = html_lib.unescape(nh3.clean(spaced, tags=set()))
    return re.sub(r"\s+", " ", text).strip()
