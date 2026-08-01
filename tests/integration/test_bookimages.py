"""Owned EPUB image delivery and reading-page integration tests."""
# pylint: disable=missing-function-docstring

import logging
from pathlib import Path

from bs4 import BeautifulSoup

from lute.db import db
from lute.book.image_storage import BookImageStorage
from lute.models.book import Book, TextImage
from tests.epub_utils import image_bytes
from tests.utils import make_book


def make_illustrated_book(app, language, filename="image.png"):
    book = make_book("Illustrated", "First.\nSecond.", language)
    db.session.add(book)
    db.session.flush()
    book_dir = Path(app.env_config.bookimagespath) / str(book.id)
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / filename).write_bytes(image_bytes("PNG"))
    image = TextImage(filename, "image/png", 1, 0, "red <square>", "caption")
    book.texts[0].images.append(image)
    db.session.commit()
    return book, image


def test_serves_owned_image_and_renders_it_in_order(
    app, app_context, client, english
):
    book, image = make_illustrated_book(app, english)
    response = client.get(f"/bookimages/{book.id}/{image.filename}")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "private, max-age=86400"

    html = client.get(f"/read/start_reading/{book.id}/1").data.decode("utf-8")
    soup = BeautifulSoup(html, "html.parser")
    children = [node.name for node in soup.find_all(["p", "figure"], recursive=False)]
    assert children == ["p", "figure", "p"]
    assert soup.select_one("figure.epub-image img")["alt"] == "red <square>"
    assert soup.select_one("figure.epub-image figcaption").text == "caption"


def test_route_rejects_unowned_missing_and_path_names(
    app, app_context, client, english
):
    owner, image = make_illustrated_book(app, english, "owned.png")
    other = make_book("Other", "Other.", english)
    db.session.add(other)
    db.session.commit()

    assert client.get(f"/bookimages/{other.id}/{image.filename}").status_code == 404
    image_path = Path(app.env_config.bookimagespath) / str(owner.id) / image.filename
    image_path.unlink()
    assert client.get(f"/bookimages/{owner.id}/{image.filename}").status_code == 404
    assert client.get(f"/bookimages/{owner.id}/..%2Fsecret.png").status_code == 404
    assert client.get(f"/bookimages/{owner.id}/..%5Csecret.png").status_code == 404


def test_unavailable_image_is_noninteractive(app_context, client, english):
    book = make_book("Placeholder", "Text.", english)
    image = TextImage(None, "image/svg+xml", 1, 0, "vector", "caption")
    image.unavailable_reason = "unsupported"
    book.texts[0].images.append(image)
    db.session.add(book)
    db.session.commit()

    soup = BeautifulSoup(
        client.get(f"/read/start_reading/{book.id}/1").data, "html.parser"
    )
    figure = soup.select_one("figure.epub-image-unavailable")
    assert figure.select_one("a") is None
    assert figure.select_one(".epub-image-unavailable-label").text.strip() == (
        "Image unavailable"
    )
    assert "vector" in figure.get_text()
    assert "caption" in figure.get_text()


def test_refresh_page_preserves_figures(app, app_context, client, english):
    book, _ = make_illustrated_book(app, english)
    html = client.get(f"/read/refresh_page/{book.id}/1").data
    assert BeautifulSoup(html, "html.parser").select_one("figure.epub-image")


def test_delete_book_removes_rows_and_image_directory(
    app, app_context, client, english
):
    book, image = make_illustrated_book(app, english, "delete-me.png")
    book_id = book.id
    filename = image.filename
    book_dir = Path(app.env_config.bookimagespath) / str(book_id)
    assert book_dir.is_dir()

    response = client.post(f"/book/delete/{book_id}")

    assert response.status_code == 302
    assert db.session.get(Book, book_id) is None
    assert db.session.query(TextImage).filter_by(filename=filename).count() == 0
    assert not book_dir.exists()


def test_delete_book_cleanup_failure_is_nonfatal(
    app, app_context, client, english, monkeypatch, caplog
):
    book, _ = make_illustrated_book(app, english, "undeletable.png")
    book_id = book.id

    def fail_remove(_storage, _book_id):
        raise OSError("permission denied")

    monkeypatch.setattr(BookImageStorage, "remove_book", fail_remove)
    with caplog.at_level(logging.WARNING):
        response = client.post(f"/book/delete/{book_id}", follow_redirects=True)

    assert response.status_code == 200
    assert db.session.get(Book, book_id) is None
    assert (
        b"book was deleted, but its imported images could not be removed"
        in response.data.lower()
    )
    assert "Could not remove imported images for deleted book" in caplog.text


def test_deleting_page_keeps_shared_file_until_book_deletion(
    app, app_context, english
):
    book = make_book("Shared", ["First.", "Second."], english)
    db.session.add(book)
    db.session.flush()
    filename = "shared.png"
    book_dir = Path(app.env_config.bookimagespath) / str(book.id)
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / filename).write_bytes(image_bytes("PNG"))
    book.texts[0].images.append(TextImage(filename, "image/png", 1, 0))
    book.texts[1].images.append(TextImage(filename, "image/png", 1, 0))
    db.session.commit()

    db.session.delete(book.texts[0])
    db.session.commit()

    assert (book_dir / filename).is_file()
    assert db.session.query(TextImage).filter_by(filename=filename).count() == 1
