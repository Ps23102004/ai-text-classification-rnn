# AI-Generated Text Classification (RNN)

Course project for CSCI 460 (Artificial Intelligence) — a bidirectional GRU built in PyTorch that:
1. Classifies text as AI- or human-written
2. Predicts which model (Claude, GPT-4, Gemini) generated it, when AI-written

Includes a leakage-safe train/validation/test split, class-weighted loss, early stopping on macro-F1, and a bias/validity audit (split overlap, class balance, per-class recall vs. majority-class baseline).

**Tools:** Python, PyTorch, pandas, NumPy, matplotlib

**Note:** the course-provided dataset (`AuthentiText_X_2026_AI_vs_Human_Detection_1K.csv`) and helper script (`data_processor.py`) are intentionally omitted — they're the professor's materials, not mine to redistribute. This repo is private for the same reason.

This is a private repository (kept out of search/discovery) in line with academic integrity norms for current coursework.
