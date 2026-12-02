"""Real local capabilities for Team 3C's demo agents (Stream B, manual B1).

Every handler: ``async def name(payload: object) -> dict``.
- payload must be a str (TypeError otherwise); blank -> ValueError.
- Pure: no network, no files, no LLM. Deterministic. Standard library only.
- This is real work on the task's input, done on our machine. It is NOT
  verifiable execution (no TEE/zkML); results are labelled executed_by="local".

``analyze_text`` already exists (WP1, runtime/capabilities.py) and is reused.
"""

from __future__ import annotations

import csv
import io
import math
import re
import statistics
from collections import Counter

# A fixed list of common English words that carry no topic meaning.
STOP_WORDS = frozenset("""
a about above after again against all am an and any are as at be because been
before being below between both but by can could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just me more most my myself no
nor not now of off on once only or other our ours ourselves out over own same
she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when
where which while who whom why will with would you your yours yourself
yourselves also may might must shall us via per within without upon
""".split())

_TOKEN = re.compile(r"[a-z0-9']+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _text(payload: object) -> str:
    if not isinstance(payload, str):
        raise TypeError("This capability expects a text (str) payload")
    if not payload.strip():
        raise ValueError("input is empty")
    return payload


def _content_words(text: str) -> list[str]:
    return [
        token for token in _TOKEN.findall(text.lower())
        if len(token) >= 3 and token not in STOP_WORDS
    ]


async def extract_keywords(payload: object) -> dict:
    """Top 10 most frequent meaningful words (frequency method)."""
    text = _text(payload)
    tokens = _TOKEN.findall(text.lower())
    counts = Counter(t for t in tokens if len(t) >= 3 and t not in STOP_WORDS)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:10]
    return {
        "keywords": [{"word": word, "count": count} for word, count in ranked],
        "total_tokens": len(tokens),
        "method": "frequency",
    }


async def summarize_text(payload: object) -> dict:
    """Extractive summary: the highest-scoring sentences, in original order."""
    text = _text(payload)
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]
    n = len(sentences)
    frequencies = Counter(_content_words(text))
    top = max(frequencies.values(), default=0)

    def score(sentence: str) -> float:
        words = _content_words(sentence)
        if not words or not top:
            return 0.0
        return sum(frequencies[w] / top for w in words) / len(words)

    k = min(3, max(1, math.ceil(0.3 * n)))
    ranked = sorted(range(n), key=lambda i: (-score(sentences[i]), i))[:k]
    chosen = sorted(ranked)
    return {
        "summary": " ".join(sentences[i] for i in chosen),
        "sentence_count": n,
        "sentences_selected": len(chosen),
        "method": "frequency-extractive",
    }


def _as_float(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


async def csv_statistics(payload: object) -> dict:
    """Descriptive statistics for every numeric column of CSV data."""
    text = _text(payload)
    reader = csv.DictReader(io.StringIO(text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    columns = [name.strip() for name in reader.fieldnames]
    rows = list(reader)
    if not rows:
        raise ValueError("CSV has no data rows")

    numeric: dict[str, dict] = {}
    non_numeric: list[str] = []
    for raw_name, name in zip(reader.fieldnames, columns):
        values = [
            (row.get(raw_name) or "").strip() for row in rows
        ]
        present = [v for v in values if v != ""]
        parsed = [_as_float(v) for v in present]
        if not present or any(p is None for p in parsed):
            non_numeric.append(name)
            continue
        numbers = [p for p in parsed if p is not None]
        numeric[name] = {
            "count": len(numbers),
            "mean": round(statistics.fmean(numbers), 6),
            "min": round(min(numbers), 6),
            "max": round(max(numbers), 6),
            "stdev": round(statistics.stdev(numbers), 6) if len(numbers) >= 2 else 0.0,
        }
    return {
        "rows": len(rows),
        "columns": columns,
        "numeric": numeric,
        "non_numeric": non_numeric,
    }
