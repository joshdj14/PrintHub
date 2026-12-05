"""Turn scanned JPEG pages into one PDF, for copying. Uses Pillow, which is already installed."""

from __future__ import annotations

import io

from PIL import Image

from .errors import BadRequest


def pages_to_pdf(pages: list[bytes]) -> bytes:
    if not pages:
        raise BadRequest("There are no pages to make a PDF from.")
    images = []
    for data in pages:
        image = Image.open(io.BytesIO(data))
        images.append(image.convert("RGB") if image.mode not in ("RGB", "L") else image)
    out = io.BytesIO()
    images[0].save(out, format="PDF", save_all=True, append_images=images[1:], resolution=300)
    return out.getvalue()
