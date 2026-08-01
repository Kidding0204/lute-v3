"""Validation and transactional storage for images imported from EPUB files."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from io import BytesIO
import logging
import os
from pathlib import Path
import posixpath
import shutil
import tempfile
import uuid
import warnings
import zipfile

from PIL import Image


logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_IMAGE_COUNT = 5000
MAX_COMPRESSION_RATIO = 200

FORMAT_DATA = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "GIF": ("image/gif", ".gif"),
    "WEBP": ("image/webp", ".webp"),
}


@dataclass(frozen=True)
class StagedImage:
    """The stored filename and media type, or a stable unavailability reason."""

    filename: str = None
    media_type: str = None
    unavailable_reason: str = None


class ImageImportLimitError(Exception):
    """A fatal EPUB extraction limit was exceeded."""


class BookImageStorage:
    """Manage per-book image directories and temporary import staging."""

    def __init__(self, root, temp_root):
        self.root = Path(root)
        self.temp_root = Path(temp_root)

    def staging(self):
        return ImageStaging(self.root, self.temp_root)

    def remove_book(self, book_id):
        """Remove all imported images owned by a book, if present."""
        book_path = self.root / str(book_id)
        if book_path.exists():
            shutil.rmtree(book_path)


class ImageStaging(AbstractContextManager):
    """Stage validated archive images until their database rows are committed."""

    def __init__(self, root, temp_root):
        self.root = root
        self.temp_root = temp_root
        self.path = None
        self._installed_path = None
        self._committed = False
        self._results = {}
        self._total_bytes = 0

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix="lute-epub-", dir=self.temp_root))
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.path is not None and self.path.exists():
            shutil.rmtree(self.path)
        if not self._committed and self._installed_path is not None:
            if self._installed_path.exists():
                shutil.rmtree(self._installed_path)
        return False

    @staticmethod
    def _normalize_archive_path(archive_path):
        return posixpath.normpath(str(archive_path).replace("\\", "/")).lstrip("/")

    @staticmethod
    def _looks_like_svg(path, data):
        if path.lower().endswith(".svg"):
            return True
        prefix = data[:1024].lstrip().lower()
        return prefix.startswith(b"<svg") or (
            prefix.startswith(b"<?xml") and b"<svg" in prefix
        )

    def _unavailable(self, path, reason, error=None):
        if error is None:
            logger.warning("Skipping EPUB image %s: %s", path, reason)
        else:
            logger.warning("Skipping EPUB image %s: %s", path, reason, exc_info=error)
        return StagedImage(unavailable_reason=reason)

    def stage_archive_entry(self, archive, archive_path):
        """Validate and stage one ZIP resource, deduplicating repeated references."""
        path = self._normalize_archive_path(archive_path)
        if path in self._results:
            return self._results[path]

        if len(self._results) >= MAX_IMAGE_COUNT:
            raise ImageImportLimitError("EPUB image resource count limit exceeded")

        try:
            info = archive.getinfo(path)
        except KeyError:
            result = self._unavailable(path, "missing")
            self._results[path] = result
            return result

        self._total_bytes += info.file_size
        if self._total_bytes > MAX_TOTAL_BYTES:
            raise ImageImportLimitError("EPUB total image data limit exceeded")

        if info.file_size > MAX_IMAGE_BYTES:
            result = self._unavailable(path, "oversized")
            self._results[path] = result
            return result

        if info.flag_bits & 0x1:
            result = self._unavailable(path, "invalid")
            self._results[path] = result
            return result

        compressed_size = info.compress_size
        if (
            compressed_size == 0
            or info.file_size / compressed_size > MAX_COMPRESSION_RATIO
        ):
            result = self._unavailable(path, "invalid")
            self._results[path] = result
            return result

        try:
            data = archive.read(info)
            if self._looks_like_svg(path, data):
                result = self._unavailable(path, "unsupported")
            else:
                result = self._validate_and_write(path, data)
        except (
            OSError,
            RuntimeError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
        ) as error:
            result = self._unavailable(path, "invalid", error)

        self._results[path] = result
        return result

    def _validate_and_write(self, path, data):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(data)) as image:
                    image.verify()
                    format_data = FORMAT_DATA.get(image.format)
            if format_data is None:
                return self._unavailable(path, "unsupported")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            return self._unavailable(path, "invalid", error)
        except Image.DecompressionBombWarning as error:
            return self._unavailable(path, "invalid", error)

        media_type, extension = format_data
        filename = f"{uuid.uuid4().hex}{extension}"
        (self.path / filename).write_bytes(data)
        return StagedImage(filename=filename, media_type=media_type)

    def install(self, book_id):
        """Atomically move staged files into their permanent per-book directory."""
        destination = self.root / str(book_id)
        if destination.exists():
            shutil.rmtree(destination)
        os.replace(self.path, destination)
        self._installed_path = destination
        self.path = None

    def mark_committed(self):
        """Keep the installed directory when leaving this context."""
        self._committed = True
