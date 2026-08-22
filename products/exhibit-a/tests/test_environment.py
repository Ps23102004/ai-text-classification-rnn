"""Environment guarantees the rest of the product relies on."""
from __future__ import annotations

import sqlite3
from pathlib import Path


def test_sqlite_fts5_available() -> None:
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE t USING fts5(body)")
    con.execute("INSERT INTO t (body) VALUES ('black mold on the ceiling')")
    rows = con.execute(
        "SELECT body, bm25(t) FROM t WHERE t MATCH 'mold'").fetchall()
    assert len(rows) == 1
    assert rows[0][1] < 0  # sqlite bm25 is negative-better


def test_required_dependencies_import() -> None:
    import dateutil  # noqa: F401
    import jinja2  # noqa: F401
    import numpy  # noqa: F401
    import rapidfuzz  # noqa: F401
    import reportlab  # noqa: F401


def test_forbidden_dependencies_absent() -> None:
    """This product must run with no model weights installed."""
    import importlib.util
    for name in ("torch", "sentence_transformers"):
        assert importlib.util.find_spec(name) is None, (
            f"{name} must not be installed in this environment")


def test_reportlab_renders_a_pdf(tmp_path: Path) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    out = tmp_path / "smoke.pdf"
    c = canvas.Canvas(str(out), pagesize=letter)
    c.setFont("Courier", 9)
    c.drawString(72, 720, "verbatim body text")
    c.showPage()
    c.save()
    data = out.read_bytes()
    assert data.startswith(b"%PDF-")
    assert data.rstrip().endswith(b"%%EOF")


def test_zoneinfo_has_corpus_timezone() -> None:
    from zoneinfo import ZoneInfo

    ZoneInfo("America/New_York")
