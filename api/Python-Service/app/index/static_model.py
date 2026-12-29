"""The built-in embedding model: ``blink-code-16M`` inside this process, without a GPU, Ollama or network.

It is a table with one row of 256 numbers for each word piece. A text's embedding is the average of its pieces' rows,
so no neural network runs: a project of 13,000 chunks takes seconds. The API image brings the three model files
(``BUILT_IN_MODEL_DIR``; see the Dockerfile and api/THIRD_PARTY_NOTICES.md).
"""
from __future__ import annotations

import json
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

MODEL = "blink-code-16M"
DIMENSIONS = 256
_TABLE = "embeddings"
_BATCH = 256
_loading = threading.Lock()


class ModelFilesMissing(RuntimeError):
    """The image was built before it brought the model."""

    def __init__(self, folder: Path) -> None:
        super().__init__(f"The built-in embedding model is not in {folder}. Rebuild the API image, or choose another "
                         "embedding provider in Settings.")


def model_folder() -> Path:
    return Path(os.getenv("BUILT_IN_MODEL_DIR", "/opt/blink-code"))


def installed() -> bool:
    return all((model_folder() / name).is_file() for name in ("tokenizer.json", "model.safetensors"))


def embed(texts: list[str], progress: Callable[[int], Any] | None = None) -> list[list[float]]:
    """One normalised embedding per text. Raises ``ModelFilesMissing``."""
    folder = model_folder()
    if not installed():
        raise ModelFilesMissing(folder)
    with _loading:  # two first questions at once must not read the files twice
        model = open_model(folder)
    return model(texts, progress)


@lru_cache(maxsize=1)
def open_model(folder: Path) -> Callable[..., list[list[float]]]:
    """A function that embeds texts with the model2vec model in ``folder``. The table stays in the file and is mapped
    into memory, so the system can drop its pages when the container needs the memory."""
    import numpy as np
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tokenizer.no_padding()
    unknown = tokenizer.token_to_id("[UNK]")
    path = folder / "model.safetensors"
    # The format: 8 bytes with the length of a JSON header, the header, then the tables one after another.
    with path.open("rb") as file:
        length = int.from_bytes(file.read(8), "little")
        header = json.loads(file.read(length))
    entry = header.get(_TABLE)
    if entry is None or entry["dtype"] != "F32":
        raise ValueError(f"{folder}: only models with one table of 32-bit embeddings can be read")
    table = np.memmap(path, dtype="<f4", mode="r", offset=8 + length + entry["data_offsets"][0],
                      shape=tuple(entry["shape"]))

    def embed_all(texts: list[str], progress: Callable[[int], Any] | None = None) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            batch = texts[start:start + _BATCH]
            for encoded in tokenizer.encode_batch_fast(batch, add_special_tokens=False):
                pieces = [piece for piece in encoded.ids if piece != unknown]
                vector = np.asarray(table[pieces]).mean(axis=0) if pieces else np.zeros(table.shape[1], np.float32)
                vectors.append((vector / (float(np.linalg.norm(vector)) or 1.0)).tolist())
            if progress is not None:
                progress(len(batch))
        return vectors

    return embed_all
