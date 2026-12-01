"""Shared premium FPL VORTEX graphic palette and master artwork contract.

The supplied purple master artwork is the background source for every static
broadcast graphic. Accent colours are deliberately restrained and reused
across renderers for a consistent, high-contrast visual identity.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps, ImageDraw

from .layout import CANVAS, fit_font

# Premium VORTEX palette: deep plum, electric cyan, mint and champagne.
DEEP_PURPLE = (55, 0, 60)          # #37003C
PURPLE = (103, 31, 112)           # #671F70
CYAN = (4, 245, 255)              # #04F5FF
MINT = (0, 255, 135)              # #00FF87
GOLD = (214, 181, 109)            # champagne
WHITE = (248, 246, 250)
MUTED = (190, 184, 199)
BLACK = (10, 7, 14)
CORAL = (255, 105, 120)           # availability / injury semantic accent
PANEL = (12, 8, 18)

REPO_ROOT = Path(__file__).resolve().parents[2]
MASTER_ARTWORK = REPO_ROOT / "assets/branding/file_00000000086c81f9a74e655be7455c0c.png"


def load_master_artwork() -> Image.Image:
    """Load the exact owner-supplied FPL VORTEX artwork; never synthesize a fallback."""
    if not MASTER_ARTWORK.is_file():
        raise FileNotFoundError(f"required FPL VORTEX master artwork is missing: {MASTER_ARTWORK}")
    with Image.open(MASTER_ARTWORK) as source:
        if source.width <= 0 or source.height <= 0:
            raise ValueError(f"invalid FPL VORTEX master artwork: {MASTER_ARTWORK}")
        return ImageOps.fit(
            source.convert("RGB"),
            CANVAS,
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )


def replace_footer_topic(image: Image.Image, topic: str) -> None:
    """Cover only the topic-specific text in the original master footer.
    Keep the lion, borders, CTA, and social handles intact.
    """
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((216, 1982, 1558, 2081), radius=10, fill=(10, 7, 14))
    label = "STAY UPDATED: " + topic
    draw.text((231, 2031), label,
              font=fit_font(draw, label, 1310, max_size=65, min_size=40, role="condensed"),
              anchor="lm", fill=WHITE)
