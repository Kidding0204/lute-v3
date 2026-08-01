"""TextImage persistence tests."""
# pylint: disable=missing-function-docstring

from sqlalchemy import text as sqltext

from lute.db import db
from lute.models.book import TextImage
from tests.utils import make_book


def test_text_images_are_ordered_and_deleted_with_text(app_context, english):
    book = make_book("Illustrated", "First.\nSecond.", english)
    page = book.texts[0]
    page.images.extend(
        [
            TextImage("second.png", "image/png", 1, 2, "second", "caption 2"),
            TextImage("first.jpg", "image/jpeg", 1, 1, "first", "caption 1"),
        ]
    )
    db.session.add(book)
    db.session.commit()

    assert [image.filename for image in page.images] == ["first.jpg", "second.png"]

    db.session.delete(page)
    db.session.commit()
    count = db.session.execute(sqltext("select count(*) from textimages")).scalar_one()
    assert count == 0


def test_unavailable_image_has_no_filename(app_context, english):
    book = make_book("Illustrated", "Text.", english)
    image = TextImage(None, "image/svg+xml", 0, 0, "cover", "")
    image.unavailable_reason = "unsupported"
    book.texts[0].images.append(image)
    db.session.add(book)
    db.session.commit()

    assert image.filename is None
    assert image.unavailable_reason == "unsupported"
