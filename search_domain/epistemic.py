"""Domain-neutral epistemic primitives shared by the v4.1 kernel.

The module contains no subject vocabulary.  It provides:

* language-agnostic structural tokenisation (camel/snake/hyphen/CJK/numeric),
* a lazily derived in-memory IDF over reviewed receipts,
* the monotonic structural-witness predicate,
* the append-only outcome-blocking predicate used by all three retry gates,
* the unified relation-type and score-key constants.
"""
from __future__ import annotations

from collections import Counter
import math
import re
import unicodedata


# Strictly closed-class grammatical tokens.  Content words such as
# ``state``, ``rate``, ``time``, ``space``, ``level``, ``network`` or ``model``
# are deliberately absent: they identify subject matter, not syntax.
CLOSED_FUNCTION_WORDS = frozenset({
    # English articles, prepositions, conjunctions, pronouns and copulas.
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "from", "by",
    "with", "without", "within", "into", "onto", "over", "under", "between",
    "among", "through", "during", "after", "before", "above", "below",
    "about", "against", "across", "along", "around", "behind", "beyond",
    "near", "upon", "per", "via", "and", "or", "but", "nor", "so", "yet",
    "if", "then", "than", "as", "because", "although", "though", "while",
    "where", "when", "which", "who", "whom", "whose", "what", "that", "this",
    "these", "those", "there", "here", "it", "its", "they", "them", "their",
    "we", "us", "our", "you", "your", "he", "him", "his", "she", "her", "i",
    "me", "my", "is", "are", "was", "were", "be", "been", "being", "am",
    "do", "does", "did", "have", "has", "had", "can", "could", "may",
    "might", "must", "shall", "should", "will", "would",
    # CJK closed-class particles and light connectives.
    "的", "了", "在", "是", "与", "及", "或", "被", "把", "将", "应当",
    "可以", "并且", "而且", "以及", "对于", "关于", "由于", "因为", "所以",
    "如果", "那么", "这个", "那个", "这些", "那些", "其", "之", "于", "和",
    "跟", "同", "以", "为", "而", "则", "就", "都", "也", "很", "更",
    "最", "一个", "一种", "通过", "根据", "按照", "其中", "由此", "因此",
})

STRUCTURAL_LINK_TYPES = (
    "representation_isomorphism",
    "conjugate_duality",
    "shared_invariant",
    "transferable_mechanism",
    "none",
)
SCORE_KEYS = (
    "mechanism_correspondence",
    "invariant_preservation",
    "transfer_feasibility",
    "evidence_grounding",
)
# Historical v3 link vocabulary is accepted on load and normalized to the
# single v4.1 relation algebra.  It is never written back to new checkpoints.
LEGACY_LINK_ALIASES = {
    "equation_isomorphism": "representation_isomorphism",
    "operator_duality": "conjugate_duality",
    "shared_invariant": "shared_invariant",
    "transferable_solver": "transferable_mechanism",
    "none": "none",
}

_CJK_RANGES = (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
    (0x3040, 0x30FF), (0xAC00, 0xD7AF),
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_HYPHEN_OR_UNDERSCORE = re.compile(r"[-_]+")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NUMERIC_UNIT = re.compile(r"^[+-]?\d+(?:[.,]\d+)?(?:[a-z%°]+)?$")


def is_cjk_char(char: str) -> bool:
    point = ord(char)
    return any(low <= point <= high for low, high in _CJK_RANGES)


def contains_cjk(text: str) -> bool:
    return any(is_cjk_char(char) for char in str(text or ""))


def cjk_runs(text: str) -> list[str]:
    """Maximal contiguous CJK runs inside ``text``."""
    runs, current = [], []
    for char in str(text or ""):
        if is_cjk_char(char):
            current.append(char)
        elif current:
            runs.append("".join(current))
            current = []
    if current:
        runs.append("".join(current))
    return runs


def _single_cjk(token: str) -> bool:
    return len(token) == 1 and is_cjk_char(token)


def _weighted_token(token: str, weights: dict[str, float]) -> None:
    if not token:
        return
    if _single_cjk(token):
        weights[token] = max(weights.get(token, 0.0), 0.5)
        return
    if any(is_cjk_char(char) for char in token):
        # Mixed-script identifiers: keep the full token plus CJK singles and
        # 2-grams so Chinese clauses remain searchable without a dictionary.
        weights[token] = max(weights.get(token, 0.0), 1.0)
        run = "".join(char for char in token if is_cjk_char(char))
        for char in run:
            weights[char] = max(weights.get(char, 0.0), 0.5)
        for index in range(len(run) - 1):
            gram = run[index:index + 2]
            weights[gram] = max(weights.get(gram, 0.0), 1.0)
        return
    if len(token) >= 2:
        weights[token] = max(weights.get(token, 0.0), 1.0)


def structural_tokens(text: str) -> dict[str, float]:
    """Return ``token -> weight`` for language-agnostic structural matching.

    NFKC normalization and case folding happen before identifier splitting so
    ``camelCase``, ``PascalCase``, ``snake_case`` and hyphenated names collapse
    to the same vocabulary.  Non-CJK tokens shorter than two characters are
    dropped; CJK single characters carry weight 0.5 and CJK 2-grams weight 1.0.
    Numeric values with an attached unit are retained verbatim.
    """
    folded = unicodedata.normalize("NFKC", str(text or ""))
    folded = _HYPHEN_OR_UNDERSCORE.sub(" ", folded)
    folded = _CAMEL_BOUNDARY.sub(" ", folded)
    weights: dict[str, float] = {}
    for raw in _WORD.findall(folded):
        token = raw.casefold()
        if not token:
            continue
        if _NUMERIC_UNIT.match(token) and any(char.isdigit() for char in token):
            weights[token] = max(weights.get(token, 0.0), 1.0)
            continue
        if any(is_cjk_char(char) for char in token):
            # Split a mixed token into its CJK and non-CJK segments.
            for segment in re.findall(r"[^\W_]+", token, re.UNICODE):
                if any(is_cjk_char(char) for char in segment):
                    _weighted_token(segment, weights)
                elif len(segment) >= 2:
                    weights[segment] = max(weights.get(segment, 0.0), 1.0)
            continue
        _weighted_token(token, weights)
    return weights


def non_function_tokens(text: str) -> set[str]:
    return {token for token in structural_tokens(text)
            if token not in CLOSED_FUNCTION_WORDS and not _single_cjk(token)}


def count_distinct_non_function_tokens(text: str) -> int:
    return len(non_function_tokens(text))


def review_access_state(review: dict) -> str | None:
    """Project ``access_state`` for v4.1 reviews and read-only v3 archives."""
    value = (review or {}).get("access_state")
    if value is not None:
        return value
    level = (review or {}).get("evidence_level")
    if level == "access_blocked":
        return "blocked"
    if level in {"full_text", "technical_document"}:
        return "complete"
    if level in {"abstract", "page_summary"}:
        return "partial"
    return None


def review_mechanism_exposed(review: dict) -> bool:
    """Project ``mechanism_exposed`` for v4.1 reviews and v3 archives."""
    value = (review or {}).get("mechanism_exposed")
    if value is not None:
        return bool(value)
    review = review or {}
    return (review.get("decision") == "relevant"
            and review.get("evidence_level") not in {None, "access_blocked", "page_summary"}
            and bool(review.get("source_excerpt")))


def is_structural_witness(review: dict) -> bool:
    """Monotonic O(1) witness gate shared by origin and horizon pools."""
    review = review or {}
    return (
        review.get("decision") == "relevant"
        and review_access_state(review) not in {None, "blocked"}
        and bool(review_mechanism_exposed(review))
        and count_distinct_non_function_tokens(review.get("source_excerpt", "")) >= 3
    )


class CorpusIDF:
    """Lazy in-memory smoothed IDF over non-blocked reviewed receipts.

    ``df`` is derived from review excerpts only; nothing is written to SQLite.
    The cache is invalidated when the number of reviews changes or the caller
    supplies a new receipt hash.
    """

    def __init__(self, reviews: dict | None = None, read_hash: str | None = None):
        self._signature: tuple[int, str | None] | None = None
        self._df: Counter[str] = Counter()
        self._documents = 0
        self._read_hash = read_hash
        self.update(reviews or {}, read_hash)

    def update(self, reviews: dict, read_hash: str | None = None) -> "CorpusIDF":
        signature = (len(reviews or {}), read_hash)
        if signature == self._signature:
            return self
        self._read_hash = read_hash
        self._df = Counter()
        self._documents = 0
        for review in (reviews or {}).values():
            if review_access_state(review) == "blocked":
                continue
            self._documents += 1
            for token in structural_tokens((review or {}).get("source_excerpt", "")):
                self._df[token] += 1
        self._signature = signature
        return self

    @property
    def documents(self) -> int:
        return self._documents

    def df(self, token: str) -> int:
        return self._df.get(token, 0)

    def idf(self, token: str) -> float:
        df0 = 12.0 if token in CLOSED_FUNCTION_WORDS else 0.0
        return math.log(1.0 + (self._documents + 12.0) / (self.df(token) + df0 + 1.0))


def default_idf(token: str) -> float:
    """Neutral IDF when no corpus is available (all tokens weigh equally)."""
    return 1.0


def cosine_idf(left: dict[str, float], right: dict[str, float],
               idf_fn=None) -> float:
    """IDF-weighted cosine over structural token weights."""
    if not left or not right:
        return 0.0
    idf_fn = idf_fn or default_idf
    shared = left.keys() & right.keys()
    numerator = sum(left[token] * right[token] * idf_fn(token) ** 2 for token in shared)
    left_norm = math.sqrt(sum((weight * idf_fn(token)) ** 2 for token, weight in left.items()))
    right_norm = math.sqrt(sum((weight * idf_fn(token)) ** 2 for token, weight in right.items()))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return numerator / (left_norm * right_norm)


def weighted_jaccard(left: dict[str, float], right: dict[str, float]) -> float:
    keys = left.keys() | right.keys()
    if not keys:
        return 0.0
    intersection = sum(min(left.get(key, 0.0), right.get(key, 0.0)) for key in keys)
    union = sum(max(left.get(key, 0.0), right.get(key, 0.0)) for key in keys)
    return intersection / union if union else 0.0


def _entry_text(entry) -> str:
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return ""
    values = [entry.get(key) for key in ("query", "fp", "external_domain", "title")]
    return " ".join(str(value) for value in values if value)


def outcome_blocked(title: str, query: str, state: dict,
                    *, threshold: float = 0.60) -> bool:
    """Append-only retry gate: one negative bridge or two near-duplicate probes.

    Uses the IDF-free weighted Jaccard over structural tokens.  ``state`` is
    the runtime state dictionary holding ``negative_bridges`` and
    ``probe_ledger``; both collections are append-only.
    """
    state = state or {}
    fingerprint = structural_tokens(f"{title or ''} {query or ''}")
    if not fingerprint:
        return False
    for entry in state.get("negative_bridges") or []:
        if weighted_jaccard(fingerprint, structural_tokens(_entry_text(entry))) >= threshold:
            return True
    blocked = 0
    for entry in state.get("probe_ledger") or []:
        if weighted_jaccard(fingerprint, structural_tokens(_entry_text(entry))) >= threshold:
            blocked += 1
            if blocked >= 2:
                return True
    return False


def normalize_link_type(value: str) -> str:
    """Normalize a v3 alias or v4.1 link type; unknown values become ``none``."""
    text = str(value or "none").strip().lower()
    if text in STRUCTURAL_LINK_TYPES:
        return text
    return LEGACY_LINK_ALIASES.get(text, "none")
