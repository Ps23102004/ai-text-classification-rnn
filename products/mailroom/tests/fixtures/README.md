# Letter fixtures

Every fixture is a pair: `<name>.txt` (the letter, synthetic but written with
real notice codes and real phrasing) and `<name>.expected.json` (the expected
extractions). All names, SSNs, case numbers, and non-registry phone numbers are
invented; registry phone numbers and addresses follow real agency patterns.

Authoring rules (enforced by tests/test_fixtures.py):

- ASCII only, single spaces between words, no tabs, no trailing whitespace.
  This makes `mailroom.testing.page_from_text` round-trip the file exactly:
  the canonical `OcrPage.text` equals the file content minus the final newline.
- Blank lines separate blocks; block segmentation (SPEC M4) relies on them.
- Sentences wrap across lines like real letters. Phrase-level extractors must
  therefore match words separated by `\s+` (space or newline), never a literal
  space. `must_contain` strings in sidecars are checked against the document
  text with newlines replaced by spaces.

Sidecar schema: see SPEC.md, section "Fixtures". `scam_signals`, `identifiers`,
`phones`, and `urls` are MINIMUM sets -- engines may find more. `deadline` is
the primary (earliest) deadline; `other_deadlines` lists any further ones that
must also be found.

Load fixtures in tests via `mailroom.testing.load_fixture("irs_cp2000")` --
never by re-implementing text-to-page conversion.
