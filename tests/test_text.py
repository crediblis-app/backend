from app.core.text import plain_text, sanitize_html, slugify, unique_slug


def test_slugify() -> None:
    assert slugify("Malaria & Typhoid: What to Know") == "malaria-typhoid-what-to-know"
    assert slugify("  Ọ̀ṣun State  ") == "osun-state"
    assert slugify("!!!") == "item"
    assert slugify("a" * 300, max_length=10) == "a" * 10


async def test_unique_slug_adds_a_counter() -> None:
    taken = {"checkup", "checkup-2"}

    async def exists(slug: str) -> bool:
        return slug in taken

    assert await unique_slug("checkup", exists) == "checkup-3"
    assert await unique_slug("free", exists) == "free"


def test_sanitize_html_removes_scripts_and_handlers() -> None:
    dirty = (
        '<p onclick="steal()">Hi<script>alert(1)</script></p>'
        '<a href="javascript:alert(1)">bad</a><a href="https://who.int">good</a>'
        '<iframe src="https://evil.example"></iframe><img src="https://x/y.png" onerror="z()">'
    )
    clean = sanitize_html(dirty)
    for forbidden in ("script", "onclick", "javascript:", "iframe", "onerror"):
        assert forbidden not in clean
    assert '<a href="https://who.int" rel="noopener noreferrer nofollow">good</a>' in clean
    assert '<img src="https://x/y.png">' in clean


def test_plain_text_keeps_paragraphs_apart() -> None:
    assert plain_text("<h2>Title</h2><p>One &amp; two.</p><p>Three</p>") == "Title One & two. Three"
