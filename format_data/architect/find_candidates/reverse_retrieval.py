"""Retrieve earlier ideas independently in FRIDA, Qwen and TF-IDF spaces."""

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from format_data.architect.find_candidates.scoring import words


def normalized(values):
    matrix = np.asarray(values, dtype=np.float32)
    if matrix.ndim != 2 or not np.isfinite(matrix).all():
        raise ValueError("Embedding matrix must be finite and two-dimensional")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("Zero-length embedding")
    return matrix / norms


def top_indices(scores, eligible, limit, positive_only=False):
    valid = eligible & np.isfinite(scores)
    if positive_only:
        valid &= scores > 0
    indices = np.flatnonzero(valid)
    # Stable ties follow the input idea order in every channel.
    return indices[np.argsort(-scores[indices], kind="stable")[:limit]]


class IdeaIndex:
    def __init__(self, ideas, qwen_vectors):
        self.ideas = ideas
        self.frida = normalized([row.embedding for row in ideas])
        self.qwen = normalized(qwen_vectors)
        if len(self.qwen) != len(ideas):
            raise ValueError("Qwen vectors and idea rows must have identical order")
        texts = [words(row.suggestion) for row in ideas]
        self.vectorizer = TfidfVectorizer(
            sublinear_tf=True, ngram_range=(1, 2),
            token_pattern=r"(?u)\b\w+\b", dtype=np.float32,
        )
        self.lexical = self.vectorizer.fit_transform(texts) if any(texts) else None

    def retrieve(self, changes, qwen_vectors, top_k):
        """Return one union of idea indices per change; top_k is per channel."""
        if top_k < 1:
            raise ValueError("top_k must be positive")
        frida = normalized([row.embedding for row in changes]) @ self.frida.T
        qwen = normalized(qwen_vectors) @ self.qwen.T
        if len(qwen) != len(changes):
            raise ValueError("Qwen vectors and change rows must have identical order")
        lexical = None
        if self.lexical is not None:
            texts = [words(f"{row.proof} {row.change} {row.scope or ''}") for row in changes]
            lexical = (self.vectorizer.transform(texts) @ self.lexical.T).toarray()
        pools = []
        for i, change in enumerate(changes):
            if change.published_at is None:
                raise ValueError(f"Change {change.id} has no publication date")
            eligible = np.array([
                idea.created_at is not None and idea.created_at < change.published_at
                for idea in self.ideas
            ], dtype=bool)
            channels = [top_indices(frida[i], eligible, top_k),
                        top_indices(qwen[i], eligible, top_k)]
            if lexical is not None:
                channels.append(top_indices(lexical[i], eligible, top_k, positive_only=True))
            pools.append(list(dict.fromkeys(int(j) for channel in channels for j in channel)))
        return pools
