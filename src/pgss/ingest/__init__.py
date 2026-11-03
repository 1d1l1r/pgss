"""Input discovery and parsers."""

from .discovery import preview_multi_sector, preview_single_sector
from .parsers import parse_spectrum

__all__ = ["parse_spectrum", "preview_multi_sector", "preview_single_sector"]
