"""Keyword vectors: code and questions as weighted words, without a model.

Qdrant multiplies each stored weight by how rare the word is in the collection (its IDF modifier), so the
weights here are the other half of BM25: how often a word occurs in a chunk, damped and adjusted for length.
Contract: @.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md, clauses 1-4.
"""
from __future__ import annotations

import unicodedata
import zlib
from collections import Counter
from typing import Any, Iterator

# Bump when the words or weights of a text change. A collection stores the format its vectors were made with,
# and a collection with another format is searched by embeddings alone.
KEYWORD_FORMAT = "2"

_K1 = 1.2
_B = 0.75
# Length of a usual chunk in words. A constant keeps a chunk's vector independent of the chunks around it.
_USUAL_LENGTH = 120
# A word in the symbol's, class's or file's name counts as this many more in the text: names say what code is for.
_NAME_WEIGHT = 5
# Words of a question that say nothing about the code. They are rare in code, so IDF would rank them highest.
_FILLER_WORDS = frozenset("""
a an and are as at be been but by can could did do does for from get had has have how i if in into is it its may me
my of on or our out should so some such than that the their them then there these they this those to us was we were
what when where which who whom whose why will with would you your
""".split())
_TEXT_FIELDS = ("namespace", "class", "class_fqn", "name", "method_name", "function_name", "signature",
                "return_type", "summary", "docblock", "docstring")


def tokenize(text: str) -> Iterator[str]:
    """Words of ``text`` in order: each identifier whole, then its camelCase and snake_case parts."""
    for word in _words(unicodedata.normalize("NFKC", text)):
        parts = _parts(word)
        if len(parts) > 1:
            yield word.casefold()
        for part in parts:
            yield _stem(part.casefold())


def keyword_vector(chunk: dict[str, Any]) -> tuple[list[int], list[float]]:
    """Word ids and weights of a stored chunk."""
    counts = Counter(tokenize(keyword_text(chunk)))
    file_name = str(chunk.get("file_path") or chunk.get("file") or "").rsplit("/", 1)[-1].split(".", 1)[0]
    for name in dict.fromkeys((str(chunk.get("class") or ""), str(chunk.get("name") or ""), file_name)):
        for word in tokenize(name):
            counts[word] += _NAME_WEIGHT
    length = sum(counts.values())
    damping = _K1 * (1 - _B + _B * length / _USUAL_LENGTH)
    return _vector({word: count * (_K1 + 1) / (count + damping) for word, count in counts.items()})


def query_vector(text: str) -> tuple[list[int], list[float]]:
    """Word ids of a question, each counted once; empty when it holds no searchable word."""
    words = dict.fromkeys(tokenize(text), 1.0)
    telling = {word: weight for word, weight in words.items() if word not in _FILLERS}
    return _vector(telling or words)  # a question of filler words alone still means something, such as "where"


def keyword_text(chunk: dict[str, Any]) -> str:
    """Everything of a chunk that a keyword can match: its path, names, signature, docblock and complete code."""
    values = [chunk.get("file_path") or chunk.get("file"), *(chunk.get(field) for field in _TEXT_FIELDS)]
    parameters = chunk.get("parameters")
    for parameter in parameters if isinstance(parameters, list) else [parameters]:
        values += [parameter.get("type"), parameter.get("name")] if isinstance(parameter, dict) else [parameter]
    # The parser often repeats a value (docblock and docstring); a repeated value must not count twice.
    return "\n".join([*dict.fromkeys(str(value) for value in values if value), str(chunk.get("code") or "")])


def _vector(weights: dict[str, float]) -> tuple[list[int], list[float]]:
    by_id: dict[int, float] = {}
    for word, weight in weights.items():
        word_id = zlib.crc32(word.encode("utf-8"))
        by_id[word_id] = max(weight, by_id.get(word_id, 0.0))  # two words rarely share an id
    ids = sorted(by_id)
    return ids, [by_id[word_id] for word_id in ids]


def _words(text: str) -> Iterator[str]:
    """Runs of letters, marks, digits and underscores in any script."""
    start = None
    for position, char in enumerate(text):
        if char.isalnum() or char == "_" or char > "\x7f" and unicodedata.category(char)[0] == "M":
            if start is None:
                start = position
        elif start is not None:
            yield text[start:position]
            start = None
    if start is not None:
        yield text[start:]


def _parts(word: str) -> list[str]:
    """``getHTTPUser_byId2`` -> get, HTTP, User, by, Id, 2."""
    parts: list[str] = []
    for piece in word.split("_"):
        start = 0
        for position in range(1, len(piece)):
            before, char = piece[position - 1], piece[position]
            following = piece[position + 1:position + 2]
            if (before.isdigit() != char.isdigit()
                    or char.isupper() and (before.islower() or before.isupper() and following.islower())):
                parts.append(piece[start:position])
                start = position
        if piece:
            parts.append(piece[start:])
    return parts


def _stem(word: str) -> str:
    """Cut common English endings, so that "indexes" and "indexing" match "index". Other scripts stay as they are.

    The result need not be a word. What counts is that every form of one word ends as the same letters: the plural
    goes first ("settings" -> "setting" -> "sett"), and a last "e", "s" or "y" is treated alike in short and long
    forms ("files" and "file" -> "fil", "phases" and "phase" -> "pha", "queries" and "query" -> "queri").
    """
    if len(word) < 4 or not word.isascii():
        return word
    if word.endswith("ies") and len(word) > 4:
        word = word[:-2]
    else:
        word = _without(word, "es", "s")
    word = _without(word, "ing", "ed")
    word = _without(word, "e")
    word = _without(word, "s")
    return word[:-1] + "i" if word.endswith("y") and len(word) > 3 else word


def _without(word: str, *endings: str) -> str:
    """``word`` without the first of ``endings`` it has, unless fewer than three letters would be left."""
    for ending in endings:
        if word.endswith(ending) and not word.endswith("ss") and len(word) - len(ending) >= 3:
            return word[:-len(ending)]
    return word


_FILLERS = _FILLER_WORDS | {_stem(word) for word in _FILLER_WORDS}
