"""Best-effort deskew for scanned letter photos.

Honest gap disclosure: this container has no ``opencv-python`` installed (it
is not in ``pyproject.toml`` -- not an approved dependency for this build),
so :func:`deskew_image` is, in practice, ALWAYS a no-op here: it detects the
missing import and returns the input image unchanged. The real branch below
is a standard minAreaRect-based deskew and is written to actually work when
``cv2``/``numpy`` are available in some other environment, but it cannot be
exercised or verified in *this* container, and the test suite only exercises
the no-op path (which is exactly the honest, guaranteed-deterministic
behavior offline). Do not present this as "images get straightened" in any
user-facing copy for this build.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image


def deskew_available() -> bool:
    """True if a real (non-no-op) deskew can run in this environment."""
    try:
        import cv2  # noqa: F401
        import numpy as np  # noqa: F401
    except ImportError:
        return False
    return True


def deskew_image(image: "Image.Image") -> "Image.Image":
    """Return a deskewed copy of ``image``, or ``image`` unchanged.

    When ``cv2``/``numpy`` are not importable (the normal case in this
    container) this is a documented no-op: the exact input object is
    returned. Callers must not assume rotation happened; this function never
    raises for the "unavailable" case, it degrades silently and predictably.
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return image

    # Real path (untestable in this container; see module docstring).
    gray = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    # Text is dark on light paper: invert + threshold so text pixels are
    # the foreground for minAreaRect.
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    coords = cv2.findNonZero(thresh)
    if coords is None:
        return image
    angle = cv2.minAreaRect(coords)[-1]
    # cv2.minAreaRect returns an angle in (-90, 0]; normalize to the small
    # rotation actually needed to straighten the page.
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle
    if abs(angle) < 0.1:
        return image
    return image.rotate(angle, expand=True, fillcolor="white")


__all__ = ["deskew_available", "deskew_image"]
