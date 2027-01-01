"""Bounded hybrid retrieval on top of the existing SQLite and FTS5 indexes."""

from math import isfinite
import re
import unicodedata

import numpy as np


def identifiers(text):
    """Keep ordered identifiers even when FTS5 splits on dashes and dots."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for token in re.findall(r"[a-z0-9]+(?:[./:_-][a-z0-9]+)*", normalized):
        if not token.isdigit() and any(c.isdigit() for c in token):
            yield token


def semantic_ranks(rows, query, is_e5, pool):
    # The SQL query filters model, dimension and project first. Compute dot
    # products in bounded batches, without a separate NumPy call per chunk.
    values = []
    while batch := rows.fetchmany(512):
        matrix = np.frombuffer(b"".join(r[1] for r in batch), dtype=np.float32).reshape(len(batch), -1)
        cosines = np.einsum("ij,j->i", matrix, query)
        for row, similarity in zip(batch, cosines.tolist()):
            # Short greetings can be highly similar to unrelated E5 queries.
            if not isfinite(similarity) or (is_e5 and row[2] < 10 and similarity < 0.90):
                continue
            values.append((similarity, row[0]))
    if not values:
        return
    best = max(values)[0]
    threshold = 0.80 if is_e5 else 0.45
    # Across languages the whole distribution can shift down. Only relax the
    # floor for a clear standout in a sufficiently populated search scope.
    if is_e5 and best < threshold and len(values) >= 8:
        threshold = max(0.78, float(np.median([v for v, _ in values])) + 0.05)
    if best < threshold:
        return
    matches = [item for item in values if item[0] >= max(threshold, best - 0.035)]
    for rank, (score, chunk_id) in enumerate(sorted(matches, reverse=True)[:pool]):
        # A strong semantic-only hit can outrank a weak single-word match.
        weight = 1.1 if is_e5 and score >= 0.84 else 1.0
        yield chunk_id, weight / (5 + rank)


def _duplicate(a, b):
    # Ignore cosmetic layout and short wrappers around a repeated passage.
    # Do not discard two almost-identical paragraphs with different facts.
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= max(30, 0.85 * len(long)) and short in long


def select(rows, scores, codes, limit):
    candidates = []
    # SQL IN does not preserve the ranking. Prefer the earlier FTS hit when
    # fusion scores tie, regardless of document import order.
    order = {key: rank for rank, key in enumerate(scores)}
    for row in sorted(rows, key=lambda item: order[item[0]]):
        chunk_id, doc_id, name, excerpt = row
        score = scores[chunk_id]
        if codes:
            exact = codes.intersection(identifiers(excerpt))
            title = codes.intersection(identifiers(name)) - exact
            score += (0.4 * len(exact) + 0.2 * len(title)) / len(codes)
        candidates.append((score, doc_id, name, excerpt))
    # Give alternative documents a chance while still allowing more than
    # one passage from the same document when it dominates the evidence.
    results, used, passages = [], set(), []
    while candidates and len(results) < limit:
        index = max(range(len(candidates)), key=lambda i: candidates[i][0] *
                    (0.85 if candidates[i][1] in used else 1.0))
        _, doc_id, name, excerpt = candidates.pop(index)
        text = "".join(unicodedata.normalize("NFKC", excerpt).split())
        if any(_duplicate(text, other) for other in passages):
            continue
        passages.append(text)
        used.add(doc_id)
        results.append(dict(id=doc_id, name=name, excerpt=excerpt, ordinal=len(results) + 1))
    return results
