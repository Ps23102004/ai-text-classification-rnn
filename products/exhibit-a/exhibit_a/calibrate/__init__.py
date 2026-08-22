"""Calibration (M5): stratified sampling, hand labeling, and the honest
statistics that turn about forty labels into a threshold the user picked
themselves, with intervals and an estimate of what it missed.

No model is involved anywhere in this package.
"""
from exhibit_a.calibrate.curve import (
    CurvePoint,
    curve_points,
    format_labeling_prompt,
    render_calibration_text,
    render_curve_rows,
    render_missed_estimate,
    render_pr_curve,
    render_sweep_table,
)
from exhibit_a.calibrate.sample import (
    DEFAULT_N_BINS,
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_SEED,
    StratifiedSample,
    bin_index_for_score,
    stratified_sample,
)
from exhibit_a.calibrate.session import LabelingSession
from exhibit_a.calibrate.stats import (
    DEFAULT_TARGET_RECALL,
    MISSED_ESTIMATE_BASIS,
    RECALL_FIRST_RATIONALE,
    Z_95,
    CalibrationSummary,
    MissedEstimate,
    WeightedConfusion,
    WeightedLabel,
    calibrate,
    choose_threshold,
    confusion_at,
    default_thresholds,
    effective_sample_size,
    estimate_missed_relevant,
    summarize_calibration,
    sweep,
    sweep_unweighted,
    weighted_labels,
    wilson_interval,
)

__all__ = [
    "CalibrationSummary",
    "CurvePoint",
    "DEFAULT_N_BINS",
    "DEFAULT_SAMPLE_SIZE",
    "DEFAULT_SEED",
    "DEFAULT_TARGET_RECALL",
    "LabelingSession",
    "MISSED_ESTIMATE_BASIS",
    "MissedEstimate",
    "RECALL_FIRST_RATIONALE",
    "StratifiedSample",
    "WeightedConfusion",
    "WeightedLabel",
    "Z_95",
    "bin_index_for_score",
    "calibrate",
    "choose_threshold",
    "confusion_at",
    "curve_points",
    "default_thresholds",
    "effective_sample_size",
    "estimate_missed_relevant",
    "format_labeling_prompt",
    "render_calibration_text",
    "render_curve_rows",
    "render_missed_estimate",
    "render_pr_curve",
    "render_sweep_table",
    "stratified_sample",
    "summarize_calibration",
    "sweep",
    "sweep_unweighted",
    "weighted_labels",
    "wilson_interval",
]
