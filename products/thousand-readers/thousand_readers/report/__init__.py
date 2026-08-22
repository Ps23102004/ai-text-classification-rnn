"""M7: self-contained HTML report (reliability first, ablation heatmap, objection clusters, manifest) and terminal renderer. See SPEC.md section M7."""
from __future__ import annotations

from thousand_readers.report.html import render_html, write_html
from thousand_readers.report.terminal import render_terminal

__all__ = ["render_html", "write_html", "render_terminal"]
