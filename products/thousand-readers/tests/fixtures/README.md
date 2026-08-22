# Test fixtures

Three realistic single-page documents, each with a ground-truth effects file that the
`SimulatedBackend` (M3) uses as its truth and the recovery tests (SPEC.md section 10) assert
against.

| document          | sentences | planted strong negatives (index, tag)                              | planted positive |
|-------------------|-----------|--------------------------------------------------------------------|------------------|
| cover_letter.txt  | 18        | 4 salary_demand (-0.9), 8 desperation (-0.8), 12 arrogance (-0.7)  | 2 (+0.5)         |
| grant_abstract.txt| 14        | 4 overclaim (-0.9), 9 jargon (-0.7), 11 vague_filler (-0.6)        | 5 (+0.5)         |
| cold_pitch.txt    | 14        | 1 generic_flattery (-0.8), 6 buzzword (-0.7), 9 pushy_cta (-0.7)   | 4 (+0.6)         |

All other sentences sit in the near-zero band (|effect| < 0.15) and must NOT be flagged
significant by a correctly working pipeline (the -0.10 cliche in the cover letter is a
deliberate sub-threshold decoy).

## `<doc>.effects.json` schema

    {
      "document_id": str,
      "title": str,
      "text_sha256": hex sha256 of the raw .txt content (drift guard),
      "scale_note": sign convention documentation,
      "n_sentences": int,
      "sentences": [ {"index", "text", "effect", "tag", "note"}, ... ]
    }

* `effect` is in AUTHORING sign: the sentence's contribution to the composite rubric score
  (1-7 scale) while PRESENT. Positive = helps. The pipeline's measured `mean_z_delta` for a
  hurting sentence is therefore POSITIVE (removal helped). See `thousand_readers/types.py`.
* `tag` names the simulator objection template; only strongly negative sentences carry tags,
  and every tag is in `types.OBJECTION_TAGS`.

## These files are also the normative segmentation

The .txt files were generated FROM the sentence lists (single space between sentences in a
paragraph, blank line between paragraphs, one trailing newline), so `sentences[i].text` is
verbatim what M2's segmenter must produce for sentence i, in order. M2's fixture test loads
both files and asserts exact equality. Deliberate segmentation traps included: "Dear Dr.
Chen," / "Dr. Okafor" / "U.S.," / "e.g. the SUMMIT" / "et al. demonstrated" / "$1.2M" /
"99.9%" / "37.5%" / "0.81 AUC" / "3 p.m. and" / "9 a.m., or" / terminal periods inside
closing quotes / "P.S. Relay" / sign-off blocks spanning an internal newline.

Do not hand-edit the .txt without regenerating the JSON (and vice versa): text_sha256 must
match, and skeleton tests verify it.
