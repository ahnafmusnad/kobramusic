"""Local library: metadata extraction, scanning and querying."""

from __future__ import annotations

from kobramusic.library.metadata import MetadataReader, MetadataWriter, extract_artwork
from kobramusic.library.scanner import LibraryScanner, ScanResult
from kobramusic.library.service import LibraryService

__all__ = [
    "LibraryScanner",
    "LibraryService",
    "MetadataReader",
    "MetadataWriter",
    "ScanResult",
    "extract_artwork",
]
