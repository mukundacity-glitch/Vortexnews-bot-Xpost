"""Required caption validation for every Vortex X post."""
import re

MIN_CHARS = 270
MAX_CHARS = 280
HASHTAG_COUNT = 3
HASHTAG = re.compile(r"(?<![\w#])#([A-Za-z0-9_]+)\b")

def validate_caption(caption: str) -> int:
    """Return Unicode character count; raise ValueError on an invalid caption.

    The copy must also be editorially checked for topic-relevant SEO tags and
    X's weighted length (especially URLs, emojis and non-Latin characters).
    """
    if not isinstance(caption, str):
        raise ValueError("caption must be text")
    count = len(caption)
    if not MIN_CHARS <= count <= MAX_CHARS:
        raise ValueError(f"caption has {count} characters; expected 270–280")
    tags = HASHTAG.findall(caption)
    if len(tags) != HASHTAG_COUNT or caption.count("#") != HASHTAG_COUNT:
        raise ValueError("caption must have exactly three hashtags")
    normalized = {tag.casefold() for tag in tags}
    if len(normalized) != HASHTAG_COUNT:
        raise ValueError("SEO hashtags must be distinct")
    if "fpl" not in normalized:
        raise ValueError("include #FPL")
    return count
