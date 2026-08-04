"""Reading and writing audio tags with mutagen.

mutagen's API differs per container, so this module normalises everything into
:class:`~kobramusic.models.track.Track` on the way in and back into
format-specific frames on the way out.  Every operation is defensive: a single
corrupt file must never abort a 100k-file scan.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutagen import File as MutagenFile
from mutagen import MutagenError
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from kobramusic.errors import MetadataError, MetadataWriteError
from kobramusic.models.enums import TrackSource
from kobramusic.models.track import Track, TrackMetadata
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import normalize_whitespace

_log = get_logger("library.metadata")

#: Canonical field → per-format tag keys.
_VORBIS_KEYS = {
    "title": ("title",),
    "artist": ("artist",),
    "album": ("album",),
    "album_artist": ("albumartist", "album artist"),
    "genre": ("genre",),
    "year": ("date", "year", "originaldate"),
    "track_number": ("tracknumber",),
    "track_total": ("tracktotal", "totaltracks"),
    "disc_number": ("discnumber",),
    "disc_total": ("disctotal", "totaldiscs"),
    "composer": ("composer",),
    "comment": ("comment", "description"),
}

_ID3_KEYS = {
    "title": ("TIT2",),
    "artist": ("TPE1",),
    "album": ("TALB",),
    "album_artist": ("TPE2",),
    "genre": ("TCON",),
    "year": ("TDRC", "TYER", "TDOR"),
    "track_number": ("TRCK",),
    "disc_number": ("TPOS",),
    "composer": ("TCOM",),
    "comment": ("COMM::eng", "COMM"),
}

_MP4_KEYS = {
    "title": ("\xa9nam",),
    "artist": ("\xa9ART",),
    "album": ("\xa9alb",),
    "album_artist": ("aART",),
    "genre": ("\xa9gen",),
    "year": ("\xa9day",),
    "composer": ("\xa9wrt",),
    "comment": ("\xa9cmt",),
}


@dataclass(slots=True)
class ArtworkBlob:
    """Embedded cover art extracted from a file."""

    data: bytes
    mime: str = "image/jpeg"

    @property
    def suffix(self) -> str:
        return {
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
        }.get(self.mime.lower(), ".jpg")


class MetadataReader:
    """Extracts tags and stream properties from a file."""

    def read(self, path: Path) -> Track:
        """Build a :class:`Track` from ``path``.

        Falls back to filename-derived tags when the file has no usable
        metadata, because "Unknown Artist — Unknown Title" repeated 4000 times
        is a worse experience than a slightly wrong guess.
        """
        try:
            audio = MutagenFile(str(path))
        except (MutagenError, OSError, ValueError) as exc:
            raise MetadataError(
                f"Could not read {path.name}",
                hint="The file may be corrupt or use an unsupported codec.",
                cause=exc,
                context={"path": str(path)},
            ) from exc

        if audio is None:
            raise MetadataError(
                f"Unsupported audio format: {path.name}",
                hint="Kobramusic reads MP3, FLAC, OGG, OPUS, M4A and WAV.",
                context={"path": str(path)},
            )

        track = Track(source=TrackSource.LOCAL, path=path)
        tags = self._normalise_tags(audio)

        track.title = tags.get("title") or path.stem
        track.artist = tags.get("artist") or "Unknown Artist"
        track.album = tags.get("album") or "Unknown Album"
        track.album_artist = tags.get("album_artist")
        track.genre = tags.get("genre")
        track.composer = tags.get("composer")
        track.comment = tags.get("comment")
        track.year = _parse_year(tags.get("year"))

        track.track_number, track.track_total = _parse_pair(
            tags.get("track_number"), tags.get("track_total")
        )
        track.disc_number, track.disc_total = _parse_pair(
            tags.get("disc_number"), tags.get("disc_total")
        )

        info = getattr(audio, "info", None)
        track.duration = float(getattr(info, "length", 0.0) or 0.0) or None
        track.metadata = self._read_stream_info(audio, path)
        track.has_embedded_artwork = self._has_artwork(audio)

        try:
            stat = path.stat()
            track.file_mtime = stat.st_mtime
            track.metadata.file_size = stat.st_size
        except OSError:
            pass

        # A sidecar .lrc next to the audio file is the most common convention.
        lrc = path.with_suffix(".lrc")
        if lrc.is_file():
            track.lyrics_path = lrc

        return track

    def _normalise_tags(self, audio: Any) -> dict[str, str]:
        tags = getattr(audio, "tags", None)
        if tags is None:
            return {}
        if isinstance(audio, MP4):
            return self._read_mapping(tags, _MP4_KEYS)
        if isinstance(tags, ID3) or isinstance(audio, MP3):
            return self._read_id3(tags)
        return self._read_mapping(tags, _VORBIS_KEYS, lowercase=True)

    @staticmethod
    def _read_mapping(
        tags: Any, mapping: dict[str, tuple[str, ...]], *, lowercase: bool = False
    ) -> dict[str, str]:
        available: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            for key in tags.keys():
                available[key.lower() if lowercase else key] = tags[key]

        out: dict[str, str] = {}
        for field, candidates in mapping.items():
            for candidate in candidates:
                key = candidate.lower() if lowercase else candidate
                if key not in available:
                    continue
                value = available[key]
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else None
                if isinstance(value, bytes):
                    value = value.decode("utf-8", "replace")
                if value is None:
                    continue
                text = normalize_whitespace(str(value))
                if text:
                    out[field] = text
                    break
        return out

    @staticmethod
    def _read_id3(tags: Any) -> dict[str, str]:
        out: dict[str, str] = {}
        if tags is None:
            return out
        for field, frames in _ID3_KEYS.items():
            for frame_id in frames:
                frame = tags.get(frame_id)
                if frame is None:
                    continue
                try:
                    value = frame.text[0] if getattr(frame, "text", None) else str(frame)
                except (IndexError, AttributeError):
                    continue
                text = normalize_whitespace(str(value))
                if text:
                    out[field] = text
                    break
        # ID3 stores "3/12" in a single frame.
        for source, number_key, total_key in (
            ("track_number", "track_number", "track_total"),
            ("disc_number", "disc_number", "disc_total"),
        ):
            raw = out.get(source)
            if raw and "/" in raw:
                head, _, tail = raw.partition("/")
                out[number_key] = head.strip()
                if tail.strip():
                    out[total_key] = tail.strip()
        return out

    @staticmethod
    def _read_stream_info(audio: Any, path: Path) -> TrackMetadata:
        info = getattr(audio, "info", None)
        metadata = TrackMetadata()
        if info is None:
            return metadata
        bitrate = getattr(info, "bitrate", None)
        metadata.bitrate = int(bitrate / 1000) if bitrate else None
        metadata.sample_rate = getattr(info, "sample_rate", None)
        metadata.channels = getattr(info, "channels", None)
        metadata.bit_depth = getattr(info, "bits_per_sample", None) or None
        metadata.lossless = isinstance(audio, FLAC) or path.suffix.lower() in {
            ".flac", ".wav", ".alac", ".ape", ".wv", ".aiff", ".aif",
        }
        codec = getattr(info, "codec", None) or type(info).__name__.replace("Info", "")
        metadata.codec = str(codec).lower() if codec else path.suffix.lstrip(".")
        return metadata

    @staticmethod
    def _has_artwork(audio: Any) -> bool:
        with contextlib.suppress(Exception):
            if isinstance(audio, FLAC):
                return bool(audio.pictures)
            if isinstance(audio, MP4):
                return bool(audio.tags and audio.tags.get("covr"))
            tags = getattr(audio, "tags", None)
            if tags is not None and hasattr(tags, "getall"):
                return bool(tags.getall("APIC"))
            if isinstance(audio, (OggVorbis, OggOpus)):
                return bool(audio.get("metadata_block_picture"))
        return False


def extract_artwork(path: Path) -> ArtworkBlob | None:
    """Return embedded cover art, or ``None``."""
    try:
        audio = MutagenFile(str(path))
    except (MutagenError, OSError, ValueError):
        return None
    if audio is None:
        return None

    with contextlib.suppress(Exception):
        if isinstance(audio, FLAC) and audio.pictures:
            picture = audio.pictures[0]
            return ArtworkBlob(data=picture.data, mime=picture.mime or "image/jpeg")

        if isinstance(audio, MP4):
            covers = audio.tags.get("covr") if audio.tags else None
            if covers:
                cover = covers[0]
                mime = "image/png" if cover.imageformat == MP4Cover.FORMAT_PNG else "image/jpeg"
                return ArtworkBlob(data=bytes(cover), mime=mime)

        tags = getattr(audio, "tags", None)
        if tags is not None and hasattr(tags, "getall"):
            pictures = tags.getall("APIC")
            if pictures:
                return ArtworkBlob(data=pictures[0].data, mime=pictures[0].mime or "image/jpeg")

        if isinstance(audio, (OggVorbis, OggOpus)):
            import base64

            encoded = audio.get("metadata_block_picture")
            if encoded:
                picture = Picture(base64.b64decode(encoded[0]))
                return ArtworkBlob(data=picture.data, mime=picture.mime or "image/jpeg")

    return None


class MetadataWriter:
    """Writes tags back to disk."""

    def write(self, path: Path, fields: dict[str, Any]) -> None:
        """Apply ``fields`` to the file at ``path``.

        Only fields present in the mapping are touched, so partial edits from
        the metadata dialog never clobber tags the user did not see.
        """
        try:
            audio = MutagenFile(str(path))
        except (MutagenError, OSError, ValueError) as exc:
            raise MetadataWriteError(f"Could not open {path.name}", cause=exc) from exc
        if audio is None:
            raise MetadataWriteError(f"Unsupported format: {path.name}")

        try:
            if isinstance(audio, MP4):
                self._write_mp4(audio, fields)
            elif isinstance(audio, MP3) or isinstance(getattr(audio, "tags", None), ID3):
                self._write_id3(path, fields)
            else:
                self._write_vorbis(audio, fields)
            if not isinstance(audio, MP3):
                audio.save()
        except MetadataWriteError:
            raise
        except Exception as exc:
            raise MetadataWriteError(
                f"Could not write tags to {path.name}",
                hint="Check that the file is writable and not in use.",
                cause=exc,
            ) from exc
        _log.info("Wrote metadata to %s", path.name)

    @staticmethod
    def _write_vorbis(audio: Any, fields: dict[str, Any]) -> None:
        if audio.tags is None:
            audio.add_tags()
        mapping = {
            "title": "title", "artist": "artist", "album": "album",
            "album_artist": "albumartist", "genre": "genre", "composer": "composer",
            "comment": "comment", "track_number": "tracknumber",
            "disc_number": "discnumber", "track_total": "tracktotal",
            "disc_total": "disctotal",
        }
        for field, value in fields.items():
            key = mapping.get(field)
            if key is None:
                continue
            if value in (None, ""):
                audio.tags.pop(key, None)
            else:
                audio.tags[key] = [str(value)]
        if "year" in fields:
            year = fields["year"]
            if year:
                audio.tags["date"] = [str(year)]
            else:
                audio.tags.pop("date", None)

    @staticmethod
    def _write_mp4(audio: MP4, fields: dict[str, Any]) -> None:
        if audio.tags is None:
            audio.add_tags()
        for field, key in (
            ("title", "\xa9nam"), ("artist", "\xa9ART"), ("album", "\xa9alb"),
            ("album_artist", "aART"), ("genre", "\xa9gen"),
            ("composer", "\xa9wrt"), ("comment", "\xa9cmt"),
        ):
            if field not in fields:
                continue
            value = fields[field]
            if value in (None, ""):
                audio.tags.pop(key, None)
            else:
                audio.tags[key] = [str(value)]
        if "year" in fields and fields["year"]:
            audio.tags["\xa9day"] = [str(fields["year"])]
        if "track_number" in fields:
            total = int(fields.get("track_total") or 0)
            audio.tags["trkn"] = [(int(fields["track_number"] or 0), total)]
        if "disc_number" in fields:
            total = int(fields.get("disc_total") or 0)
            audio.tags["disk"] = [(int(fields["disc_number"] or 0), total)]

    @staticmethod
    def _write_id3(path: Path, fields: dict[str, Any]) -> None:
        from mutagen.id3 import COMM, TALB, TCOM, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK

        try:
            tags = ID3(str(path))
        except ID3NoHeaderError:
            tags = ID3()

        frames = {
            "title": (TIT2, "TIT2"), "artist": (TPE1, "TPE1"), "album": (TALB, "TALB"),
            "album_artist": (TPE2, "TPE2"), "genre": (TCON, "TCON"),
            "composer": (TCOM, "TCOM"),
        }
        for field, (frame_cls, frame_id) in frames.items():
            if field not in fields:
                continue
            value = fields[field]
            if value in (None, ""):
                tags.delall(frame_id)
            else:
                tags.setall(frame_id, [frame_cls(encoding=3, text=[str(value)])])

        if "year" in fields:
            if fields["year"]:
                tags.setall("TDRC", [TDRC(encoding=3, text=[str(fields["year"])])])
            else:
                tags.delall("TDRC")

        if "track_number" in fields:
            total = fields.get("track_total")
            text = f"{fields['track_number']}/{total}" if total else str(
                fields["track_number"] or ""
            )
            tags.setall("TRCK", [TRCK(encoding=3, text=[text])])

        if "disc_number" in fields:
            total = fields.get("disc_total")
            text = f"{fields['disc_number']}/{total}" if total else str(
                fields["disc_number"] or ""
            )
            tags.setall("TPOS", [TPOS(encoding=3, text=[text])])

        if "comment" in fields:
            tags.delall("COMM")
            if fields["comment"]:
                tags.add(COMM(encoding=3, lang="eng", desc="", text=[str(fields["comment"])]))

        tags.save(str(path), v2_version=3)

    def embed_artwork(self, path: Path, data: bytes, mime: str = "image/jpeg") -> None:
        """Embed cover art into an existing file."""
        try:
            audio = MutagenFile(str(path))
            if audio is None:
                raise MetadataWriteError(f"Unsupported format: {path.name}")

            if isinstance(audio, FLAC):
                picture = Picture()
                picture.data = data
                picture.mime = mime
                picture.type = 3  # front cover
                audio.clear_pictures()
                audio.add_picture(picture)
                audio.save()
                return

            if isinstance(audio, MP4):
                fmt = MP4Cover.FORMAT_PNG if "png" in mime else MP4Cover.FORMAT_JPEG
                if audio.tags is None:
                    audio.add_tags()
                audio.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
                audio.save()
                return

            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
            tags.save(str(path))
        except MetadataWriteError:
            raise
        except Exception as exc:
            raise MetadataWriteError(
                f"Could not embed artwork into {path.name}", cause=exc
            ) from exc


def _parse_year(value: str | None) -> int | None:
    if not value:
        return None
    digits = "".join(ch for ch in str(value)[:10] if ch.isdigit())
    if len(digits) >= 4:
        try:
            year = int(digits[:4])
        except ValueError:
            return None
        return year if 1000 <= year <= 2999 else None
    return None


def _parse_pair(number: Any, total: Any) -> tuple[int | None, int | None]:
    """Parse ``('3/12', None)`` or ``('3', '12')`` into ``(3, 12)``."""
    parsed_number: int | None = None
    parsed_total: int | None = None

    if number is not None:
        text = str(number)
        head, _, tail = text.partition("/")
        with contextlib.suppress(ValueError):
            parsed_number = int(head.strip())
        if tail.strip():
            with contextlib.suppress(ValueError):
                parsed_total = int(tail.strip())

    if total is not None and parsed_total is None:
        with contextlib.suppress(ValueError):
            parsed_total = int(str(total).split("/")[0].strip())

    return parsed_number, parsed_total
