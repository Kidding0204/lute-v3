"""
Book service tests.
"""
# pylint: disable=missing-function-docstring

import os
from collections import OrderedDict
from contextlib import ExitStack
from pathlib import Path

import pytest
from flask import get_flashed_messages

from lute.db import db
from lute.models.book import Book as DBBook, TextImage
from lute.models.repositories import BookRepository
from lute.book.model import Book
from lute.book.service import BookImportException, Service
from tests.epub_utils import image_bytes, write_epub


def get_test_files():
    "Return test files pair."
    thisdir = os.path.dirname(os.path.realpath(__file__))
    sample_files = os.path.join(thisdir, "..", "..", "acceptance", "sample_files")
    text_path = os.path.join(sample_files, "hola.txt")
    mp3_path = os.path.join(sample_files, "fake.mp3")
    with open(text_path, "r", encoding="utf-8") as fp:
        assert fp.read().strip() == "Tengo un amigo.", "Sanity check only."
    with open(mp3_path, "r", encoding="utf-8") as fp:
        assert fp.read().strip() == "fake mp3 file", "Sanity check only."
    return (text_path, mp3_path)


def test_create_book_from_file_paths(app, app_context, spanish):
    "Create a book using the DTO, to be populated by the form."
    text_path, mp3_path = get_test_files()

    b = Book()
    b.title = "Hola"
    b.language_id = spanish.id
    b.text_source_path = text_path
    b.audio_source_path = mp3_path

    svc = Service()
    svc.import_book(b, db.session)

    repo = BookRepository(db.session)
    book = repo.find_by_title("Hola", spanish.id)
    assert book.title == "Hola", "title"
    assert book.texts[0].text == "Tengo un amigo.", "Got content"

    assert book.audio_filename is not None, "Have audio file"
    assert book.audio_filename.endswith("mp3"), "still an mp3"
    useraudiopath = app.env_config.useraudiopath
    full_audio_path = os.path.join(useraudiopath, book.audio_filename)
    assert os.path.exists(full_audio_path), "file saved"

    with open(full_audio_path, "r", encoding="utf-8") as fp:
        assert fp.read().strip() == "fake mp3 file", "correct content copied."


def test_create_book_from_streams(app, app_context, spanish):
    "Create a book using streams, as given by the form."
    text_path, mp3_path = get_test_files()

    b = Book()
    b.title = "Hola"
    b.language_id = spanish.id
    with ExitStack() as stack:
        b.text_stream = stack.enter_context(open(text_path, mode="rb"))
        b.text_stream_filename = "blah.txt"
        b.audio_stream = stack.enter_context(open(mp3_path, mode="rb"))
        b.audio_stream_filename = "blah.mp3"
        svc = Service()
        svc.import_book(b, db.session)

    repo = BookRepository(db.session)
    book = repo.find_by_title("Hola", spanish.id)
    assert book.title == "Hola", "title"
    assert book.texts[0].text == "Tengo un amigo.", "Got content"

    assert book.audio_filename is not None, "Have audio file"
    assert book.audio_filename.endswith("mp3"), "still an mp3"
    useraudiopath = app.env_config.useraudiopath
    full_audio_path = os.path.join(useraudiopath, book.audio_filename)
    assert os.path.exists(full_audio_path), "file saved"
    with open(full_audio_path, "r", encoding="utf-8") as fp:
        assert fp.read().strip() == "fake mp3 file", "correct content copied."


def test_import_epub_persists_text_images_and_files(
    tmp_path, app, app_context, spanish
):
    epub_path = write_epub(
        tmp_path / "illustrated.epub",
        OrderedDict(
            [
                (
                    "chapter.xhtml",
                    "<p>Antes.</p><img src='images/red.png' alt='red'/><p>Despues.</p>",
                )
            ]
        ),
        {"images/red.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Illustrated"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    imported = Service().import_book(book, db.session)

    assert imported.texts[0].text == "Antes.\n\nDespues."
    image = imported.texts[0].images[0]
    assert image.paragraph_index == 1
    assert image.media_type == "image/png"
    assert os.path.isfile(
        os.path.join(app.env_config.bookimagespath, str(imported.id), image.filename)
    )


def test_import_epub_summarizes_unavailable_images(tmp_path, app, app_context, spanish):
    epub_path = write_epub(
        tmp_path / "partial.epub",
        OrderedDict(
            [
                (
                    "chapter.xhtml",
                    "<p>Texto.</p><img src='cover.svg'/><img src='https://example.com/a.png'/>",
                )
            ]
        ),
        {"cover.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>"},
    )
    book = Book()
    book.title = "Partial"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    with app.test_request_context():
        imported = Service().import_book(book, db.session)
        reasons = [image.unavailable_reason for image in imported.texts[0].images]
        assert reasons == ["unsupported", "external"]
        messages = [
            message for _, message in get_flashed_messages(with_categories=True)
        ]
        assert messages == [
            "EPUB imported with unavailable images: 1 external, 1 unsupported."
        ]


def test_import_epub_commit_failure_rolls_back_database_and_files(
    tmp_path, app, app_context, spanish, monkeypatch
):
    bookimages_path = tmp_path / "bookimages"
    temp_path = tmp_path / "temp"
    bookimages_path.mkdir()
    temp_path.mkdir()
    monkeypatch.setattr(app.env_config, "bookimagespath", str(bookimages_path))
    monkeypatch.setattr(app.env_config, "temppath", str(temp_path))

    epub_path = write_epub(
        tmp_path / "rollback.epub",
        OrderedDict([("chapter.xhtml", "<p>Texto.</p><img src='image.png'/>")]),
        {"image.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Rollback"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    def fail_commit(_repository):
        raise RuntimeError("forced commit failure")

    monkeypatch.setattr("lute.book.model.Repository.commit", fail_commit)
    with pytest.raises(RuntimeError, match="forced commit failure"):
        Service().import_book(book, db.session)

    assert db.session.query(DBBook).filter_by(title="Rollback").count() == 0
    assert db.session.query(TextImage).count() == 0
    assert not any(
        path.name.isdigit() for path in bookimages_path.iterdir() if path.is_dir()
    )
    assert not any(path.name.startswith("lute-epub-") for path in temp_path.iterdir())


def test_text_only_epub_keeps_existing_text(app_context, spanish):
    sample = (
        Path(__file__).resolve().parents[2]
        / "acceptance"
        / "sample_files"
        / "Hola.epub"
    )
    book = Book()
    book.title = "Text only"
    book.language_id = spanish.id
    book.text_source_path = str(sample)

    imported = Service().import_book(book, db.session)

    assert [text.text for text in imported.texts] == ["Tengo un amigo."]
    assert imported.texts[0].images == []


def test_image_only_epub_remains_empty_book_error(tmp_path, app_context, spanish):
    epub_path = write_epub(
        tmp_path / "image-only.epub",
        OrderedDict([("image.xhtml", "<img src='image.png'/>")]),
        {"image.png": image_bytes("PNG")},
    )
    book = Book()
    book.title = "Image only"
    book.language_id = spanish.id
    book.text_source_path = str(epub_path)

    with pytest.raises(BookImportException, match="is empty"):
        Service().import_book(book, db.session)
