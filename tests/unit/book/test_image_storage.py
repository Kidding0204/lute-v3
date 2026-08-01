"""EPUB image staging tests."""
# pylint: disable=missing-function-docstring

from io import BytesIO
import zipfile

import pytest
from PIL import Image

from lute.book.image_storage import BookImageStorage, ImageImportLimitError


def image_bytes(image_format):
    output = BytesIO()
    Image.new("RGB", (4, 3), "red").save(output, format=image_format)
    return output.getvalue()


def archive_with(tmp_path, entries):
    archive_path = tmp_path / "images.epub"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return zipfile.ZipFile(archive_path)


@pytest.mark.parametrize(
    "archive_name,image_format,media_type,extension",
    [
        ("image.bin", "JPEG", "image/jpeg", ".jpg"),
        ("image.bin", "PNG", "image/png", ".png"),
        ("image.bin", "GIF", "image/gif", ".gif"),
        ("image.bin", "WEBP", "image/webp", ".webp"),
    ],
)
def test_stage_detects_content_not_extension(
    tmp_path, archive_name, image_format, media_type, extension
):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {archive_name: image_bytes(image_format)}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, archive_name)
            assert result.media_type == media_type
            assert result.filename.endswith(extension)
            assert (staging.path / result.filename).is_file()


def test_stage_deduplicates_archive_resource(tmp_path):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            first = staging.stage_archive_entry(archive, "image.png")
            second = staging.stage_archive_entry(archive, "image.png")
            assert first == second
            assert len(list(staging.path.iterdir())) == 1


def test_stage_deduplicates_normalized_archive_paths(tmp_path):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"images/image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            first = staging.stage_archive_entry(archive, "images/image.png")
            second = staging.stage_archive_entry(archive, "images/./image.png")
            assert first == second


@pytest.mark.parametrize(
    "name,content,reason",
    [
        ("cover.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "unsupported"),
        ("broken.png", b"not an image", "invalid"),
    ],
)
def test_stage_returns_unavailable_resource(tmp_path, name, content, reason):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {name: content}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, name)
            assert result.filename is None
            assert result.unavailable_reason == reason


def test_individual_size_limit_returns_oversized_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_IMAGE_BYTES", 5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "oversized"


def test_total_limit_is_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_TOTAL_BYTES", 5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            with pytest.raises(ImageImportLimitError, match="total image data"):
                staging.stage_archive_entry(archive, "image.png")


def test_resource_count_limit_is_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_IMAGE_COUNT", 0)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            with pytest.raises(ImageImportLimitError, match="image resource count"):
                staging.stage_archive_entry(archive, "image.png")


def test_compression_ratio_limit_returns_invalid_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr("lute.book.image_storage.MAX_COMPRESSION_RATIO", 0.5)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "invalid"


def test_decompression_bomb_returns_invalid_placeholder(tmp_path, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1)
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            result = staging.stage_archive_entry(archive, "image.png")
            assert result.unavailable_reason == "invalid"


def test_uncommitted_install_is_removed(tmp_path):
    final_root = tmp_path / "final"
    storage = BookImageStorage(final_root, tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            staging.stage_archive_entry(archive, "image.png")
            staging.install(42)
        assert not (final_root / "42").exists()


def test_committed_install_survives_context_exit(tmp_path):
    final_root = tmp_path / "final"
    storage = BookImageStorage(final_root, tmp_path / "temp")
    with archive_with(tmp_path, {"image.png": image_bytes("PNG")}) as archive:
        with storage.staging() as staging:
            staged = staging.stage_archive_entry(archive, "image.png")
            staging.install(42)
            staging.mark_committed()
        assert (final_root / "42" / staged.filename).is_file()


def test_remove_missing_book_is_a_noop(tmp_path):
    storage = BookImageStorage(tmp_path / "final", tmp_path / "temp")
    storage.remove_book(42)
