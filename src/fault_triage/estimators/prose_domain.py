"""prose 域：自由文本错误描述的措辞重复度。

分词 + 停用词过滤后计算短语二元组 Jaccard 相似度，聚类后按簇大小算冗余分。
与 log 域的差别：不依赖行前缀，靠句子结构相似度。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from ..estimators import DomainResult, register_estimator

__all__ = ["DEFAULT_PROSE_THRESHOLD", "tokenize", "bigrams", "jaccard", "estimate_prose"]

#: 缺省聚类相似度阈值；由调用方传入并写进路由决定记录。
DEFAULT_PROSE_THRESHOLD = 0.85

_STOPWORDS = frozenset(
    {
        "the", "a", "an", "of", "to", "in", "and", "or", "is", "are", "was", "were",
        "be", "been", "for", "with", "on", "at", "by", "from", "as", "it", "this",
        "that", "then", "after", "before", "error", "failed", "failure",
        "的", "了", "和", "在", "是", "有", "与", "为", "对", "中", "个", "这", "那",
        "后", "时", "从", "到", "被", "把", "及", "等", "错误", "失败", "异常",
    }
)
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[\u4e00-\u9fff]")
_ID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}\b")


def tokenize(text: str) -> list[str]:
    """分词：标识串归一，数字归一为 <NUM>，停用词过滤。"""
    value = _ID_RE.sub("<NUM>", text or "")
    tokens: list[str] = []
    for token in _WORD_RE.findall(value):
        if token[0].isdigit():
            tokens.append("<NUM>")
            continue
        lowered = token.lower()
        if lowered in _STOPWORDS:
            continue
        tokens.append(lowered)
    return tokens


def bigrams(tokens: Sequence[str]) -> frozenset[tuple[str, str]]:
    if len(tokens) < 2:
        return frozenset((("<SHORT>", t) for t in tokens)) if tokens else frozenset()
    return frozenset(zip(tokens, tokens[1:]))


def jaccard(left: frozenset, right: frozenset) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _text_of(item: Any) -> str:
    if isinstance(item, str):
        return item
    if hasattr(item, "error_message"):
        return item.error_message or item.raw_text or ""
    if isinstance(item, Mapping):
        return str(item.get("error_message") or item.get("text") or item.get("raw_text") or "")
    return str(item)


@register_estimator("prose")
def estimate_prose(
    items: Sequence[Any], threshold: float = DEFAULT_PROSE_THRESHOLD
) -> DomainResult:
    """措辞聚类冗余分 = 1 - 簇数/样本数；阈值越高合并越少（单调）。"""
    rows = list(items)
    texts = [_text_of(item) for item in rows]
    grams = [bigrams(tokenize(text)) for text in texts]
    representatives: list[frozenset] = []
    cluster_sizes: list[int] = []

    for text, gram in zip(texts, grams):
        # 短句（<5 字）特征稀疏，不参与跨样本合并，避免误判高冗余
        if len(text.strip()) < 5 or len(gram) < 2:
            cluster_sizes.append(1)
            representatives.append(gram)
            continue
        placed = False
        for idx, rep in enumerate(representatives):
            if rep and jaccard(gram, rep) >= threshold:
                cluster_sizes[idx] += 1
                placed = True
                break
        if not placed:
            representatives.append(gram)
            cluster_sizes.append(1)

    total = len(rows)
    clusters = len(cluster_sizes)
    score = 1.0 - clusters / total if total else 0.0
    return DomainResult(
        score=score,
        detail={
            "threshold": threshold,
            "clusters": clusters,
            "rows": total,
            "largest_cluster": max(cluster_sizes) if cluster_sizes else 0,
            "cluster_sizes": sorted(cluster_sizes, reverse=True),
        },
    )
