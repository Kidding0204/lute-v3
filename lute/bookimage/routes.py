"""Protected routes for images owned by imported books."""

import os

from flask import Blueprint, abort, current_app, send_file

from lute.db import db
from lute.models.book import Text, TextImage


bp = Blueprint("bookimages", __name__, url_prefix="/bookimages")


@bp.route("/<int:bookid>/<string:filename>", methods=["GET"])
def get_image(bookid, filename):
    """Serve a stored image only when its database ownership matches."""
    if (
        "/" in filename
        or "\\" in filename
        or filename != os.path.basename(filename)
    ):
        abort(404)

    image = (
        db.session.query(TextImage)
        .join(TextImage.text)
        .filter(Text.bk_id == bookid, TextImage.filename == filename)
        .first()
    )
    if image is None:
        abort(404)

    full_path = os.path.join(
        current_app.env_config.bookimagespath, str(bookid), filename
    )
    if not os.path.isfile(full_path):
        abort(404)

    response = send_file(
        full_path,
        mimetype=image.media_type,
        as_attachment=False,
        max_age=86400,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response
