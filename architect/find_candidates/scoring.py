import re
import time

import numpy as np
from sentence_transformers import CrossEncoder
from sklearn.feature_extraction.text import TfidfVectorizer

import constants
from helpers.logger import internal_logger as logger

CYR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
       "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
       "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "",
       "э": "e", "ю": "iu", "я": "ia"}


def words(s: str) -> str:
    out = []
    for w in re.findall(r"[а-яa-z0-9][а-яa-z0-9-]*", (s or "").lower().replace("ё", "е")):
        w = "".join(CYR.get(c, c) for c in w)
        out.extend(p if p.isdigit() else p[:5] for p in re.findall(r"\d+|[a-z]+", w))
    return " ".join(out)


def fit_words(patchnotes):
    vectorizer = TfidfVectorizer(sublinear_tf=True, analyzer="word", ngram_range=(1, 2))
    matrix = vectorizer.fit_transform([words(f"{p.proof} {p.change} {p.scope}") for p in patchnotes])
    return vectorizer, matrix


def word_scores(word_index, suggestions: list[str]) -> np.ndarray:
    vectorizer, matrix = word_index
    return (vectorizer.transform([words(s) for s in suggestions]) @ matrix.T).toarray()


def fit_embeddings(patchnotes) -> np.ndarray:
    return normalize(np.array([p.embedding for p in patchnotes], dtype=np.float32))


def emb_scores(pat_matrix: np.ndarray, suggestion_embeddings) -> np.ndarray:
    return normalize(np.array(suggestion_embeddings, dtype=np.float32)) @ pat_matrix.T


def normalize(m: np.ndarray) -> np.ndarray:
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def load_reranker() -> CrossEncoder:
    t0 = time.perf_counter()
    model = CrossEncoder(constants.CAND_RERANK_MODEL, max_length=constants.CAND_RERANK_MAX_LEN, device="cuda")
    logger.info(f"{constants.CAND_RERANK_MODEL} loaded in {time.perf_counter() - t0:.1f} s")
    return model


def rerank(model: CrossEncoder, suggestion: str, patchnotes) -> list[float]:
    if not patchnotes:
        return []
    scores = model.predict(
        [(suggestion, f"{p.patchnote} ({p.proof})") for p in patchnotes],
        batch_size=constants.CAND_RERANK_GPU_BATCH,
        show_progress_bar=False,
    )
    return [float(x) for x in scores]
