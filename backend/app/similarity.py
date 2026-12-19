"""
similarity.py
--------------
Detects suspiciously similar pairs of notebook submissions for a given
assignment, WITHOUT using an LLM.

Main entry point:
    find_similar_pairs(
        submissions: list[SubmissionText],
        threshold: float = 0.75
    ) -> list[SimilarityFlag]

Performance design
------------------
Each cell's token list and AST-normalized string are computed ONCE and
cached in a dict. A fast n-gram Jaccard measure is used per cell pair.
The expensive full-text SequenceMatcher is only run when a cheap Jaccard
pre-check says the two notebooks are already alike, so genuinely different
notebooks never pay the quadratic cost.

Algorithm
---------
Each pair of submissions is scored using TWO complementary methods:

1. Token similarity (n-gram Jaccard over tokenize-module tokens)
   - Catches: copy-paste, minor edits, reordering of lines.

2. AST structural similarity
   - Renames every Name node to a canonical placeholder (v0, v1, ...)
   - Catches: renamed-variable plagiarism.

The FINAL score for a pair of cells is max(token_score, ast_score).
"""

from __future__ import annotations

import ast
import io
import logging
import tokenize
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.source_tokenizer import SUPPORTED_TYPES, tokenize_source


logger = logging.getLogger(__name__)


# ── Public data types ─────────────────────────────────────────────────────────

@dataclass
class SubmissionText:
    """
    A single student's notebook, already preprocessed.
    Pass the raw .ipynb path OR pre-extracted code cell texts.
    """
    student_id: int
    submission_id: int
    # List of (cell_index, source_code) for CODE cells only
    code_cells: list[tuple[int, str]] = field(default_factory=list)

    @classmethod
    def from_notebook_result(cls, student_id: int, submission_id: int,
                              notebook_result) -> "SubmissionText":
        """
        Build from a NotebookResult (from notebook_processing.py).
        Extracts only code cells.
        """
        cells = [
            (cell.index, cell.source)
            for cell in notebook_result.processed_cells
            if cell.cell_type == "code"
        ]
        return cls(student_id=student_id, submission_id=submission_id, code_cells=cells)


@dataclass
class CellMatch:
    """A single pair of cells that scored above threshold."""
    cell_index_a: int
    cell_index_b: int
    token_score: float    # 0.0 - 1.0
    ast_score: float      # 0.0 - 1.0
    combined_score: float # max(token, ast)


@dataclass
class SimilarityFlag:
    """
    A flagged pair of submissions with similarity above threshold.
    Passed to the grading pipeline to include in the prompt context.
    """
    student_id_a: int
    student_id_b: int
    submission_id_a: int
    submission_id_b: int
    overall_score: float          # weighted average of matched-cell scores
    matched_cells: list[CellMatch]
    explanation: str              # human-readable summary for admin portal
    advisory: bool = False        # True: for teacher review only, never affects marks


# ── Internal helpers ──────────────────────────────────────────────────────────

def _tokenize_code(source: str) -> list[str]:
    """
    Tokenize Python source using the stdlib `tokenize` module.
    Comments stripped, strings -> 'STR', numbers -> 'NUM'.
    """
    tokens: list[str] = []
    try:
        reader = io.StringIO(source).readline
        for tok in tokenize.generate_tokens(reader):
            tt = tok.type
            tv = tok.string
            if tt in (tokenize.COMMENT, tokenize.ENCODING,
                      tokenize.NEWLINE, tokenize.NL,
                      tokenize.INDENT, tokenize.DEDENT,
                      tokenize.ENDMARKER):
                continue
            if tt == tokenize.STRING:
                tokens.append("STR")
            elif tt == tokenize.NUMBER:
                tokens.append("NUM")
            else:
                tokens.append(tv)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        # Fallback: simple whitespace split if tokenizer fails
        tokens = source.split()
    return tokens


def _ast_normalize(source: str) -> str:
    """
    Parse source code into an AST, rename all variable/argument names to
    canonical placeholders (v0, v1, ...) in first-seen order, then unparse.
    Returns the original source on any parse error (graceful fallback).
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return source  # can't normalize, compare as-is

    name_map: dict[str, str] = {}
    counter = [0]

    class _Renamer(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.Name:
            if node.id not in name_map:
                name_map[node.id] = f"v{counter[0]}"
                counter[0] += 1
            node.id = name_map[node.id]
            return node

        def visit_arg(self, node: ast.arg) -> ast.arg:
            if node.arg not in name_map:
                name_map[node.arg] = f"v{counter[0]}"
                counter[0] += 1
            node.arg = name_map[node.arg]
            return node

    try:
        renamed = _Renamer().visit(tree)
        ast.fix_missing_locations(renamed)
        return ast.unparse(renamed)
    except Exception:
        return source


def _jaccard(set_a: frozenset, set_b: frozenset) -> float:
    """Fast set-intersection Jaccard similarity."""
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def _ngram_shingles(seq: list[str] | str, n: int = 3) -> frozenset:
    """
    Build a frozenset of overlapping n-gram tuples from a sequence.
    O(L) time and space.
    """
    if isinstance(seq, str):
        seq = seq.split()
    if len(seq) < n:
        return frozenset(seq)
    return frozenset(tuple(seq[i:i + n]) for i in range(len(seq) - n + 1))


def _ngram_similarity(shingles_a: frozenset, shingles_b: frozenset) -> float:
    """Jaccard similarity over n-gram shingles."""
    return _jaccard(shingles_a, shingles_b)


# Per-process cache: source -> (tokens, token_shingles, ast_norm, ast_shingles)
_cell_cache: dict[str, tuple[list[str], frozenset, str, frozenset]] = {}


def _get_cell_features(source: str) -> tuple[list[str], frozenset, str, frozenset]:
    """Compute and cache per-cell features (each cell processed once)."""
    if source not in _cell_cache:
        tokens = _tokenize_code(source)
        token_shingles = _ngram_shingles(tokens, n=3)
        norm = _ast_normalize(source)
        ast_shingles = _ngram_shingles(norm.split(), n=3)
        _cell_cache[source] = (tokens, token_shingles, norm, ast_shingles)
    return _cell_cache[source]


def _cell_similarity(source_a: str, source_b: str) -> CellMatch | None:
    """
    Compute similarity between two code cell sources using n-gram Jaccard.
    Returns None if either cell is too short to be meaningful.
    """
    if len(source_a.strip()) < 20 or len(source_b.strip()) < 20:
        return None

    tokens_a, tok_shingles_a, norm_a, ast_shingles_a = _get_cell_features(source_a)
    tokens_b, tok_shingles_b, norm_b, ast_shingles_b = _get_cell_features(source_b)

    if not tokens_a or not tokens_b:
        return None

    token_score = _ngram_similarity(tok_shingles_a, tok_shingles_b)
    ast_score = _ngram_similarity(ast_shingles_a, ast_shingles_b)
    combined = max(token_score, ast_score)

    return CellMatch(
        cell_index_a=0,   # filled in by caller
        cell_index_b=0,
        token_score=round(token_score, 4),
        ast_score=round(ast_score, 4),
        combined_score=round(combined, 4),
    )


def _pair_score(
    cells_a: list[tuple[int, str]],
    cells_b: list[tuple[int, str]],
    cell_threshold: float,
    full_a: str | None = None,
    full_b: str | None = None,
    sh_a: frozenset | None = None,
    sh_b: frozenset | None = None,
) -> tuple[float, list[CellMatch]]:
    """
    Compare all code cells from submission A against all code cells from B.

    For each cell in A, find the best-matching cell in B, weighted by its token
    count. Characters are not used: a copy renamed to longer identifiers would
    score lower. The expensive full-text SequenceMatcher only runs when a cheap
    Jaccard pre-check says the notebooks are already alike.

    Returns (overall_score, matched_cells_above_threshold).
    """
    if not cells_a or not cells_b:
        return 0.0, []

    matched: list[CellMatch] = []
    total_weight = 0.0
    weighted_score = 0.0

    for idx_a, src_a in cells_a:
        best_match: CellMatch | None = None
        best_score = 0.0

        for idx_b, src_b in cells_b:
            cm = _cell_similarity(src_a, src_b)
            if cm is None:
                continue
            if cm.combined_score > best_score:
                best_score = cm.combined_score
                best_match = cm
                best_match.cell_index_a = idx_a
                best_match.cell_index_b = idx_b

        if best_match and best_match.combined_score >= cell_threshold:
            weight = len(_get_cell_features(src_a)[0])
            weighted_score += best_match.combined_score * weight
            total_weight += weight
            matched.append(best_match)

    total_tokens_a = sum(len(_get_cell_features(src)[0]) for _, src in cells_a)
    total_tokens_b = sum(len(_get_cell_features(src)[0]) for _, src in cells_b)
    max_total = max(total_tokens_a, total_tokens_b, 1)

    if full_a is None:
        full_a = "\n\n".join(src.strip() for _, src in cells_a if src.strip())
    if full_b is None:
        full_b = "\n\n".join(src.strip() for _, src in cells_b if src.strip())
    if sh_a is None:
        sh_a = _ngram_shingles(full_a.split(), n=3)
    if sh_b is None:
        sh_b = _ngram_shingles(full_b.split(), n=3)

    # Expensive SequenceMatcher only when a cheap Jaccard check says they are alike
    text_ratio = 0.0
    if _jaccard(sh_a, sh_b) >= 0.35:
        text_ratio = SequenceMatcher(None, full_a, full_b).ratio()

    cell_coverage_score = weighted_score / max_total
    overall = max(cell_coverage_score, text_ratio)

    return round(overall, 4), matched


def _build_explanation(
    flag: SimilarityFlag,
) -> str:
    """Build a human-readable explanation string for the admin portal."""
    pct = round(flag.overall_score * 100, 1)
    n = len(flag.matched_cells)
    cell_refs = ", ".join(
        f"Cell {m.cell_index_a}<->{m.cell_index_b} ({round(m.combined_score*100,1)}%)"
        for m in flag.matched_cells[:5]   # cap at 5 in the explanation
    )
    suffix = " (and more)" if len(flag.matched_cells) > 5 else ""
    return (
        f"Submissions {flag.submission_id_a} and {flag.submission_id_b} "
        f"are {pct}% similar overall. "
        f"{n} cell pair(s) matched above threshold: {cell_refs}{suffix}."
    )


# ── Public API ────────────────────────────────────────────────────────────────

def find_similar_pairs(
    submissions: list[SubmissionText],
    threshold: float = 0.75,
    cell_threshold: float | None = None,
) -> list[SimilarityFlag]:
    """
    Detect suspiciously similar submission pairs for a single assignment.

    Args:
        submissions:     List of SubmissionText objects (one per student).
        threshold:       Minimum pair-level score to include in results (0-1).
        cell_threshold:  Minimum per-cell score to consider a cell "matched".
                         Defaults to max(0.6, threshold - 0.1).

    Returns:
        List of SimilarityFlag objects sorted by score descending.
    """
    if cell_threshold is None:
        cell_threshold = max(0.6, threshold - 0.1)

    # Clear cache from any previous run
    _cell_cache.clear()

    flags: list[SimilarityFlag] = []
    n = len(submissions)

    # Precompute full text and word-trigram shingles ONCE per submission
    pre: dict[int, tuple[str, frozenset]] = {}
    for s in submissions:
        ft = "\n\n".join(src.strip() for _, src in s.code_cells if src.strip())
        pre[s.submission_id] = (ft, _ngram_shingles(ft.split(), n=3))

    for i in range(n):
        for j in range(i + 1, n):
            sub_a = submissions[i]
            sub_b = submissions[j]

            overall, matched_cells = _pair_score(
                sub_a.code_cells,
                sub_b.code_cells,
                cell_threshold,
                pre[sub_a.submission_id][0],
                pre[sub_b.submission_id][0],
                pre[sub_a.submission_id][1],
                pre[sub_b.submission_id][1],
            )

            if overall >= threshold and matched_cells:
                flag = SimilarityFlag(
                    student_id_a=sub_a.student_id,
                    student_id_b=sub_b.student_id,
                    submission_id_a=sub_a.submission_id,
                    submission_id_b=sub_b.submission_id,
                    overall_score=overall,
                    matched_cells=matched_cells,
                    explanation="",  # filled below
                )
                flag.explanation = _build_explanation(flag)
                flags.append(flag)

    # Sort highest similarity first
    flags.sort(key=lambda f: f.overall_score, reverse=True)
    return flags


# ── Source files (.py, .java, .cpp, .c, .js) ─────────────────────────────────

SOURCE_TYPES = SUPPORTED_TYPES | {".py"}

# Files with fewer normalized tokens than this are mostly boilerplate
MIN_SOURCE_TOKENS = 40


def _source_shingles(source: str, file_type: str) -> list[frozenset] | None:
    """
    One shingle set per scoring method, or None if the file is too small to
    compare or cannot be processed.
    """
    try:
        if file_type == ".py":
            tokens, token_shingles, _, ast_shingles = _get_cell_features(source)
            features = [token_shingles, ast_shingles]
        else:
            tokens = tokenize_source(source, file_type)
            features = [_ngram_shingles(tokens, n=3)]
    except Exception as exc:
        logger.warning("Could not tokenize a %s file, leaving it out: %s", file_type, exc)
        return None
    return features if len(tokens) >= MIN_SOURCE_TOKENS else None


def find_similar_source_pairs(
    submissions: list[SubmissionText],
    file_type: str,
    threshold: float = 0.85,
) -> list[SimilarityFlag]:
    """
    Compare whole source files of ONE file type. Each submission holds its file
    as a single code cell. Python files are scored like a notebook cell (tokens
    and AST), the other languages on their normalized tokens.

    The returned flags are advisory. Unsupported types (.html) return nothing.
    """
    if file_type not in SOURCE_TYPES:
        return []

    _cell_cache.clear()
    features = []
    for sub in submissions:
        shingles = _source_shingles("\n".join(src for _, src in sub.code_cells), file_type)
        if shingles:
            features.append((sub, shingles))

    flags: list[SimilarityFlag] = []
    for i, (sub_a, features_a) in enumerate(features):
        for sub_b, features_b in features[i + 1:]:
            scores = [_ngram_similarity(a, b) for a, b in zip(features_a, features_b)]
            score = round(max(scores), 4)
            if score < threshold:
                continue
            flags.append(SimilarityFlag(
                student_id_a=sub_a.student_id,
                student_id_b=sub_b.student_id,
                submission_id_a=sub_a.submission_id,
                submission_id_b=sub_b.submission_id,
                overall_score=score,
                matched_cells=[CellMatch(1, 1, round(scores[0], 4), round(scores[-1], 4), score)],
                explanation=(
                    f"Submissions {sub_a.submission_id} and {sub_b.submission_id} "
                    f"are {score * 100:.1f}% similar."
                ),
                advisory=True,
            ))

    flags.sort(key=lambda f: f.overall_score, reverse=True)
    return flags


def check_single_submission(
    target: SubmissionText,
    others: list[SubmissionText],
    threshold: float = 0.75,
) -> list[SimilarityFlag]:
    """
    Check ONE submission against a list of others.
    Useful for re-checking a late submission without re-running the full batch.
    """
    return find_similar_pairs([target] + others, threshold=threshold)