"""Embedding client dispatch — Ollama, OpenAI-compatible, Cohere, Cloudflare, built-in, or none.

The embedding server is configurable via the dynamic ``embedding_base_url``
(``embeddingBaseUrl``) setting:

* ``ollama`` -> Ollama ``/api/embeddings`` (default),
* ``openAICompatible`` -> ``{base}/v1/embeddings`` (LM Studio, Bionic, ...),
* ``cohere`` -> Cohere v2 ``/embed`` with role-specific models.
* ``cloudflareWorkersAI`` -> Cloudflare Workers AI account REST endpoint.
* ``builtIn`` -> a small model inside this process (``index/static_model.py``).
* ``none`` -> no request is ever sent; callers ask ``embeddings_off()`` first and use keywords.

Ollama and OpenAI-compatible models come from ``ollama_embedding_model``;
Cloudflare uses ``cloudflare_embedding_model``. The low-level ``embed_texts`` path is stdlib-only (``urllib``),
mirroring ``lmstudio.py``; the llama_index / langchain adapters are provided
for the ingestion and evaluation pipelines.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
import urllib.request as request
import urllib.request
from urllib.parse import quote
from typing import Any

from infra.settings import settings


class NoEmbeddingModel(RuntimeError):
    """The install runs without an embedding model, and this work cannot be done without one."""

    def __init__(self) -> None:
        super().__init__("No embedding model is set. Choose an embedding provider in Settings.")


class EmbeddingProviderError(RuntimeError):
    """Provider rejection safe to display without response bodies or credentials."""

    def __init__(self, provider: str, code: int, retry_after_seconds: float | None = None):
        self.provider = provider
        self.code = code
        self.retry_after_seconds = retry_after_seconds
        hint = {
            401: "Check the saved embedding API key.",
            403: "Check provider permissions and API access from the API server.",
            429: "Check the provider quota or rate limit before retrying.",
        }.get(code, "Check the embedding model, endpoint, and provider availability.")
        if provider == "cloudflareWorkersAI" and code in (401, 403):
            hint = "Check the Cloudflare account ID and the token's Workers AI Read and Edit permissions and account scope."
        cooldown = ""
        if code == 429:
            if retry_after_seconds is not None:
                cooldown = f" Retry after about {max(1, round(retry_after_seconds))} seconds."
            else:
                cooldown = " The provider did not provide a retry window; wait before retrying."
        super().__init__(f"Embedding provider {provider} rejected the request (HTTP {code}). {hint}{cooldown}")


class _CohereRateLimitError(RuntimeError):
    """Internal rate-limit signal that preserves safe provider cooldown metadata."""

    def __init__(self, retry_after_seconds: float | None = None):
        self.retry_after_seconds = retry_after_seconds
        super().__init__("Cohere rate limit reached")


_CLOUDFLARE_EMBEDDING_DIMENSIONS = {
    "@cf/baai/bge-small-en-v1.5": 384,
    "@cf/baai/bge-base-en-v1.5": 768,
    "@cf/baai/bge-large-en-v1.5": 1024,
    "@cf/baai/bge-m3": 1024,
}


def embedding_base_url() -> str:
    """Return the configured OpenAI-compatible embedding base URL, or ''."""
    return (settings.embedding_base_url or "").strip().rstrip("/")


def _openai_v1_base() -> str:
    """Normalise ``embedding_base_url`` to ``<base>/v1`` for the SDK paths."""
    base = embedding_base_url()
    base = base.removesuffix("/v1")
    return f"{base}/v1"


def provider_name() -> str:
    """Return the selected embedding provider, preserving legacy URL config."""
    return settings.embedding_provider


def embeddings_off() -> bool:
    """Whether this install was set to run without an embedding model."""
    return provider_name() == "none"


def embeddings_built_in() -> bool:
    """Whether embeddings come from the small model inside this process. They take seconds for a whole project, and
    say less about a text than those of a neural network."""
    return provider_name() == "builtIn"


def shared_collection(name: str) -> str:
    """The Qdrant collection that holds the embeddings of all projects' ``name`` for the selected provider. Models with
    vectors of their own size cannot share the one that the other providers use."""
    return name + {"cohere": "_cohere_v5", "builtIn": "_builtin"}.get(provider_name(), "")


def embedding_profile(role: str = "search_document") -> dict[str, Any]:
    """Describe the vector space used for a document or query embedding."""
    provider = provider_name()
    if provider == "none":
        return {"provider": provider, "model": None}
    if provider == "builtIn":
        from index import static_model
        return {"provider": provider, "model": static_model.MODEL, "dimensions": static_model.DIMENSIONS}
    if provider == "cohere":
        model = "embed-v5.0-fast" if role == "search_query" else "embed-v5.0-pro"
        return {"provider": provider, "model": model, "dimensions": 2048}
    if provider == "cloudflareWorkersAI":
        model = (settings.cloudflare_embedding_model or "@cf/baai/bge-base-en-v1.5").strip()
        return {
            "provider": provider,
            "model": model,
            "dimensions": _CLOUDFLARE_EMBEDDING_DIMENSIONS.get(model),
        }
    if provider == "openAICompatible":
        return {"provider": provider, "model": settings.ollama_embedding_model, "base_url": _openai_v1_base()}
    return {"provider": "ollama", "model": settings.ollama_embedding_model, "base_url": settings.ollama_base_url.rstrip("/")}


def embed_texts(
    texts: list[str],
    *,
    input_type: str = "search_document",
    progress: Any = None,
    retry_rate_limits: bool = True,
) -> list[list[float]]:
    """Embed ``texts`` and return one vector per input.

    Raises on transport/parse failure. ``progress`` is an optional callback
    called with the number of inputs completed after each successful request.
    """
    if not texts:
        return []
    if input_type not in {"search_document", "search_query", "classification"}:
        raise ValueError("Unsupported embedding input_type")
    provider = provider_name()
    if provider == "none":
        raise NoEmbeddingModel()
    if provider == "builtIn":
        from index import static_model
        return static_model.embed(texts, progress)
    try:
        if provider == "cohere":
            return _embed_cohere(texts, input_type, progress, retry_rate_limits)
        if provider == "cloudflareWorkersAI":
            return _embed_cloudflare(texts, progress)
        if provider == "openAICompatible":
            return _embed_openai(texts, progress)
        if provider == "ollama":
            return _embed_ollama(texts, progress)
    except _CohereRateLimitError as exc:
        raise EmbeddingProviderError(provider, 429, exc.retry_after_seconds) from exc
    except HTTPError as exc:
        exc.close()
        raise EmbeddingProviderError(provider, exc.code) from exc
    raise ValueError(f"Unsupported embedding provider: {provider}")


def _report_progress(progress: Any, count: int) -> None:
    if progress is not None:
        progress(count)


def _embed_cohere(
    texts: list[str],
    input_type: str,
    progress: Any = None,
    retry_rate_limits: bool = True,
) -> list[list[float]]:
    if not settings.cohere_api_key:
        raise RuntimeError("Cohere API key is not configured")
    vectors: list[list[float]] = []
    profile = embedding_profile(input_type)
    for offset in range(0, len(texts), 96):
        batch = texts[offset : offset + 96]
        body = json.dumps({
            "model": profile["model"],
            "texts": batch,
            "input_type": input_type,
            "embedding_types": ["float"],
            "truncate": "END",
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.cohere.com/v2/embed",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.cohere_api_key}"},
            method="POST",
        )
        with _cohere_urlopen(req, retry_rate_limits=retry_rate_limits) as response:
            data = json.loads(response.read().decode("utf-8"))
        rows = (data.get("embeddings") or {}).get("float") if isinstance(data, dict) else None
        if not isinstance(rows, list) or len(rows) != len(batch) or not all(isinstance(row, list) and row for row in rows):
            raise TypeError("Invalid embedding response from Cohere")
        vectors.extend(rows)
        _report_progress(progress, len(batch))
    return vectors


def _embed_cloudflare(texts: list[str], progress: Any = None) -> list[list[float]]:
    if not settings.cloudflare_account_id.strip():
        raise RuntimeError("Cloudflare account ID is not configured")
    if not settings.cloudflare_api_token.strip():
        raise RuntimeError("Cloudflare Workers AI API token is not configured")
    model = (settings.cloudflare_embedding_model or "@cf/baai/bge-base-en-v1.5").strip()
    account_id = quote(settings.cloudflare_account_id.strip(), safe="")
    model_path = quote(model, safe="@/")
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_path}"
    vectors: list[list[float]] = []
    for offset in range(0, len(texts), 32):
        batch = texts[offset : offset + 32]
        body = json.dumps({"text": batch}).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.cloudflare_api_token}",
            },
            method="POST",
        )
        payload = _cloudflare_post(req)
        result = payload.get("result") if isinstance(payload, dict) else None
        rows = result.get("data") if isinstance(result, dict) else None
        if not isinstance(rows, list) or len(rows) != len(batch) or not all(isinstance(row, list) and row for row in rows):
            raise TypeError("Invalid embedding response from Cloudflare Workers AI")
        vectors.extend(rows)
        _report_progress(progress, len(batch))
    return vectors


# A slow or dropped request is common on large indexing runs; one should not fail the whole revision.
_TRANSIENT_RETRY_DELAYS = (5.0, 15.0)
# Workers AI has answered single batches of a long run with 409 and with 401/403 (valid token),
# then accepted the identical request; a real credential error still fails after the retries.
_TRANSIENT_STATUSES = {401, 403, 408, 409}


def _cloudflare_post(req: urllib.request.Request) -> Any:
    """POST one embedding batch; retry timeouts, connection errors, 401, 403, 408, 409 and 5xx twice.

    Never retries quota (429), malformed requests (400) or unknown models (404)."""
    from urllib.error import URLError

    for attempt, delay in enumerate((*_TRANSIENT_RETRY_DELAYS, None)):
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if (exc.code < 500 and exc.code not in _TRANSIENT_STATUSES) or delay is None:
                raise
            exc.close()
        except (TimeoutError, URLError, ConnectionError):
            if delay is None:
                raise
        time.sleep(delay)
    raise RuntimeError("unreachable")


def _retry_after_seconds(exc: HTTPError) -> float | None:
    retry_after = exc.headers.get("Retry-After") if exc.headers is not None else None
    if retry_after is None:
        return None
    try:
        return max(0.0, float(retry_after))
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(retry_after)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _cohere_urlopen(req: urllib.request.Request, *, retry_rate_limits: bool = True):
    """Retry Cohere rate limits using its Retry-After header when available."""
    max_retries = 2
    for attempt in range(max_retries + 1):
        try:
            return urllib.request.urlopen(req, timeout=120)
        except HTTPError as exc:
            if exc.code != 429:
                raise
            retry_after_seconds = _retry_after_seconds(exc)
            if not retry_rate_limits or attempt == max_retries:
                exc.close()
                raise _CohereRateLimitError(retry_after_seconds) from exc
            exc.close()
            delay = retry_after_seconds if retry_after_seconds is not None else 60.0
            time.sleep(delay)


def _embed_openai(texts: list[str], progress: Any = None) -> list[list[float]]:
    body = json.dumps(
        {
            "model": settings.ollama_embedding_model,
            "input": texts,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{_openai_v1_base()}/embeddings",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as response:
        data = json.loads(response.read().decode("utf-8"))

    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise TypeError("Invalid embedding response from OpenAI-compatible server")
    rows = sorted(rows, key=lambda r: r.get("index", 0))
    vectors = [r.get("embedding") for r in rows]
    if len(vectors) != len(texts) or not all(
        isinstance(v, list) and v for v in vectors
    ):
        raise TypeError("Invalid embedding response from OpenAI-compatible server")
    _report_progress(progress, len(texts))
    return vectors


def _embed_ollama(texts: list[str], progress: Any = None) -> list[list[float]]:
    embeddings: list[list[float]] = []
    base = settings.ollama_base_url.rstrip("/")
    for doc in texts:
        body = json.dumps(
            {
                "model": settings.ollama_embedding_model,
                "prompt": doc,
                "keep_alive": settings.ollama_keep_alive,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/embeddings",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
        embedding = data.get("embedding")
        if not embedding or not isinstance(embedding, list):
            raise RuntimeError("Invalid embedding returned from Ollama")
        embeddings.append(embedding)
        _report_progress(progress, 1)
    return embeddings


def get_llamaindex_embed_model() -> Any:
    """Return the llama_index embedding model for ingestion/retrieval."""
    if provider_name() != "ollama":
        # llama_index's OpenAIEmbedding validates its model enum, rejecting
        # arbitrary local model ids — so wrap the raw /v1/embeddings call
        # instead. Keeps the dispatch in one place.
        from llama_index.core.embeddings import BaseEmbedding
        from llama_index.core.schema import BaseNode

        class _OpenAICompatibleEmbedding(BaseEmbedding):
            def __init__(self) -> None:
                super().__init__(model_name=settings.ollama_embedding_model)

            def _get_query_embedding(self, query: str) -> list[float]:
                return embed_texts([query], input_type="search_query")[0]

            def _get_text_embedding(self, text: str) -> list[float]:
                return embed_texts([text], input_type="search_document")[0]

            def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
                return embed_texts(texts, input_type="search_document")

            def _aget_query_embedding(self, query: str):
                return self._get_query_embedding(query)

            def _aget_text_embedding(self, text: str):
                return self._get_text_embedding(text)

            def _aget_text_embeddings(self, texts: list[str]):
                return self._get_text_embeddings(texts)

            def _embed(self, nodes: list[BaseNode]) -> list[BaseNode]:
                embeddings = embed_texts(
                    [n.get_content(metadata_mode="llm") for n in nodes],
                    input_type="search_document",
                )
                for node, vec in zip(nodes, embeddings):
                    node.embedding = vec
                return nodes

        return _OpenAICompatibleEmbedding()
    from llama_index.embeddings.ollama import OllamaEmbedding

    class _KeepAliveOllamaEmbedding(OllamaEmbedding):
        """Keep LlamaIndex's Ollama adapter behavior with a configurable TTL."""

        def get_general_text_embedding(self, texts: str) -> list[float]:
            result = self._client.embeddings(
                model=self.model_name,
                prompt=texts,
                options=self.ollama_additional_kwargs,
                keep_alive=settings.ollama_keep_alive,
            )
            return result["embedding"]

        async def aget_general_text_embedding(self, prompt: str) -> list[float]:
            result = await self._async_client.embeddings(
                model=self.model_name,
                prompt=prompt,
                options=self.ollama_additional_kwargs,
                keep_alive=settings.ollama_keep_alive,
            )
            return result["embedding"]

    return _KeepAliveOllamaEmbedding(
        model_name=settings.ollama_embedding_model,
        base_url=settings.ollama_base_url,
    )


def get_langchain_embeddings() -> Any:
    """Return the langchain embeddings wrapper for RAGAS evaluation."""
    if provider_name() == "openAICompatible":
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=settings.ollama_embedding_model,
            base_url=_openai_v1_base(),
            api_key="ollama",
        )
    if provider_name() != "ollama":
        from langchain_core.embeddings import Embeddings

        class _ConfiguredEmbeddings(Embeddings):
            def embed_documents(self, texts: list[str]) -> list[list[float]]:
                return embed_texts(texts, input_type="search_document")

            def embed_query(self, text: str) -> list[float]:
                return embed_texts([text], input_type="search_query")[0]

        return _ConfiguredEmbeddings()
    from langchain_core.embeddings import Embeddings

    class _KeepAliveOllamaEmbeddings(Embeddings):
        """Use the shared Ollama request path and preserve LangChain prefixes."""

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return _embed_ollama([f"passage: {text}" for text in texts])

        def embed_query(self, text: str) -> list[float]:
            return _embed_ollama([f"query: {text}"])[0]

    return _KeepAliveOllamaEmbeddings()
