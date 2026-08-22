"""M2 sender: the bundled registry, identification, and the scam rules engine.

THE MODEL READS. THE CODE DECIDES. Nothing in this package calls a model, makes
a network request, or reads the clock. Sender identity comes from regexes and a
registry lookup; the scam verdict comes from a fixed rule table with published
severity weights and thresholds; every signal carries evidence quoted from the
letter so the reader can check the machine.

Public API (SPEC M2)::

    load_registry(path=None) -> list[Sender]
    identify_sender(doc, registry) -> SenderMatch | None
    assess_scam(doc, facts, match, registry) -> ScamAssessment

Two things worth knowing before using this package:

* A :class:`~mailroom.types.SenderMatch` means "the letter CLAIMS to be from
  this sender and its letterhead matches". It is not a legitimacy verdict. The
  gift-card scam fixture identifies as ``us-irs`` with confidence 0.95 and is
  still LIKELY_SCAM.
* The default verdict is UNVERIFIED, never LIKELY_LEGITIMATE. A letter is only
  called legitimate when a sender was positively identified (confidence >= 0.8)
  and essentially nothing fired. Unknown senders land in UNVERIFIED by design.

Honest gaps in this build:

* The registry holds 49 US senders. Anything outside it identifies as ``None``
  and yields UNVERIFIED -- correct, but it means a real letter from, say, an
  Iowa agency cannot be confirmed here.
* ``official_return_zips`` is populated only where the ZIPs are verified, and
  ``phone_numbers`` only where the number is nationally published. Empty fields
  disable the matching rule for that sender on purpose; see
  :mod:`mailroom.sender.registry` for why an invented value is worse.
* Look-alike detection compares against registry brands only. A perfect
  imitation of a sender that is not in the registry will not be flagged as a
  look-alike (though its unknown sender, threats, or payment demands still are).
* Hosts under ``.gov``, ``.mil``, and ``.edu`` are exempt from the look-alike
  rule because registration there is verified. That is deliberate, and it means
  a compromised page on a real government host would not be flagged.
"""

from __future__ import annotations

from mailroom.sender.identify import (
    ALIAS_CONFIDENCE,
    CONFIDENCE_CAP,
    FUZZY_STRONG_CONFIDENCE,
    FUZZY_STRONG_RATIO,
    FUZZY_WEAK_CONFIDENCE,
    FUZZY_WEAK_RATIO,
    HEADER_ZONE_LINES,
    LETTERHEAD_CONFIDENCE,
    MIN_CONFIDENCE,
    PHONE_BOOST,
    ZIP_BOOST,
    header_zone,
    identify_sender,
)
from mailroom.sender.registry import (
    ALIAS_TOKEN_STOPWORDS,
    RESTRICTED_TLDS,
    alias_squashed,
    alias_tokens,
    brand_label,
    digits_only,
    homoglyph_skeleton,
    host_labels,
    host_tld,
    host_tokens,
    is_official_domain,
    iter_official_domains,
    load_registry,
    normalize_host,
    normalize_phone,
    official_owners,
    zip_prefix_matches,
)
from mailroom.sender.scam import (
    CONTENT_SIGNALS,
    LEGITIMATE_MAX_SCORE,
    LEGITIMATE_MIN_CONFIDENCE,
    LIKELY_SCAM_SCORE,
    REGISTRY_COVERAGE_SIGNALS,
    SUSPICIOUS_TLDS,
    ZIP_HEADER_LINES,
    LookalikeFinding,
    analyze_host,
    assess_scam,
    detect_payment_demands,
)

__all__ = [
    # registry
    "load_registry",
    "normalize_host",
    "host_labels",
    "host_tokens",
    "host_tld",
    "brand_label",
    "is_official_domain",
    "official_owners",
    "iter_official_domains",
    "alias_tokens",
    "alias_squashed",
    "digits_only",
    "normalize_phone",
    "zip_prefix_matches",
    "homoglyph_skeleton",
    "ALIAS_TOKEN_STOPWORDS",
    "RESTRICTED_TLDS",
    # identification
    "identify_sender",
    "header_zone",
    "HEADER_ZONE_LINES",
    "LETTERHEAD_CONFIDENCE",
    "ALIAS_CONFIDENCE",
    "FUZZY_STRONG_CONFIDENCE",
    "FUZZY_WEAK_CONFIDENCE",
    "FUZZY_STRONG_RATIO",
    "FUZZY_WEAK_RATIO",
    "PHONE_BOOST",
    "ZIP_BOOST",
    "CONFIDENCE_CAP",
    "MIN_CONFIDENCE",
    # scam engine
    "assess_scam",
    "analyze_host",
    "detect_payment_demands",
    "LookalikeFinding",
    "LIKELY_SCAM_SCORE",
    "LEGITIMATE_MAX_SCORE",
    "LEGITIMATE_MIN_CONFIDENCE",
    "CONTENT_SIGNALS",
    "REGISTRY_COVERAGE_SIGNALS",
    "SUSPICIOUS_TLDS",
    "ZIP_HEADER_LINES",
]
