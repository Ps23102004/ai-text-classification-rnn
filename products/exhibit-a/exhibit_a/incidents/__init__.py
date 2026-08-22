"""M6 -- incident clustering and the coverage report.

Two independent pieces live here:

* :mod:`exhibit_a.incidents.segment` turns a flat list of selected events
  into chronological clusters (:class:`~exhibit_a.types.Incident`) by a
  time-gap rule, and offers a model the narrow, clearly-marked job of
  proposing a heading for each cluster.
* :mod:`exhibit_a.incidents.coverage` reports what the ingested archive
  spans and where it has gaps, so that a threshold and a recall number are
  never mistaken for a claim that nothing was missed.
"""
from exhibit_a.incidents.coverage import build_coverage
from exhibit_a.incidents.segment import (
    DEFAULT_GAP_HOURS,
    format_incident_heading,
    propose_incident_labels,
    segment_incidents,
)

__all__ = [
    "DEFAULT_GAP_HOURS",
    "build_coverage",
    "format_incident_heading",
    "propose_incident_labels",
    "segment_incidents",
]
