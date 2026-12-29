---
title: "Revisions Become Usable with Keyword Search Before Language Servers and Embeddings Finish"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "embeddings"
---

## Context

A revision becomes `ready` only after its language servers have run and every chunk has an embedding (@api/Python-Service/app/telemetry/source.py `index_source`, `process_one`). On a machine without a GPU or a cloud embedding model, that wait is hours.

Measured on 2026-12-28 on a desktop with an i7-11700, no dedicated GPU, and `bge-m3` in Ollama, indexing `skiplanner-api` (13,383 chunks): language servers took 15 minutes, then embeddings ran at 1 to 3 chunks per second. 8,566 chunks were done after about 53 minutes, so the whole index was projected to take 1.6 to 2.4 hours. 99% of the embedding time was spent inside the model, so batching or parallel requests cannot shorten it there. On an Apple M4 Pro with hosted embeddings, language servers alone were 15 of 16.4 minutes for `skiplanner` 07cd1e71.

Code search has no path without an embedding: `hybrid_retrieve` returns nothing when the query cannot be embedded (@api/Python-Service/app/index/llamaindex_layer.py). About 60 places in 41 API files compare a revision's state with `ready`, and assessment, flow tracing and design metrics read chunk payloads from Qdrant, so chunks must be stored before their embeddings exist.

A search test on 2026-12-28 took 200 Python functions of this repository and looked for each among 900 by its docstring, with the docstring removed from the code:

| Search | Right answer first | In the top 5 | In the top 10 |
|---|---|---|---|
| Keywords (BM25, split identifiers) | 50% | 76% | 83% |
| `bge-m3` | 52% | 75% | 81% |
| Both, reciprocal rank fusion | 62% | 84% | 87% |

The keyword index for 6,256 functions took 0.34 seconds to build. The test favours keywords, because docstrings share words with their code, and it covers neither PHP nor questions in another language than the code.

## Decision

- Indexing has one core stage and two background stages. The core stage parses, writes the graph, stores every chunk with a keyword vector and copies the embeddings of unchanged chunks. It calls no model and no language server.
- A revision becomes `ready` when the core stage ends. The references stage (language servers and SCIP) runs next, then the embeddings stage.
- Code search combines keywords and embeddings, and works with either one alone.
- Keyword vectors are sparse vectors in the same Qdrant collection as the chunk. No new service or library is added.
- One index worker keeps running all stages. A waiting core stage pauses a background stage, which later continues from its stored results.
- Assessment waits for the background stages, and the regression check compares no module dependencies while references are missing, so results that are compared or kept do not change.
- The text that is embedded uses parser facts only. Today it also lists references found by language servers, which grow from run to run and force unchanged chunks to be embedded again.

The user asked for this plan on 2026-12-28, for "systems without a high-performance GPU and cloud embedding models". The details are proposed and wait for the user's review.

Checked on 2026-12-28 on a throwaway Qdrant v1.18.2, the version in @api/docker-compose.yml: a collection can start with keyword vectors only, points without an embedding are counted and searchable, the embedding space can be added later, and a filter finds the points that still lack an embedding.

## Alternatives Considered

- **Adopt Graphify.** Rejected because DIA already has a tree-sitter graph, symbol lookup and a repo map. Graphify 0.9.72 also finds its starting nodes by matching words, so it adds no understanding of meaning. It graphed 941 files in 15 seconds, which confirms that the graph is not the slow part.
- **Send embedding requests in parallel.** Rejected because the model already used all physical cores and 99% of the embedding time.
- **Run embeddings on another machine with a GPU.** Rejected as the general answer because it needs a second machine that stays on. An Apple M4 Pro ran the same model at 22 chunks per second, so it stays a good option for one user.
- **Only shorten the language-server limit.** Rejected because it saves at most 15 minutes and loses precise call links.
- **A new registry state between `indexing` and `ready`.** Rejected because about 60 readers would each need a change to accept it. Stage records beside `ready` change only the readers that need finished stages.
- **Two index workers, one for each kind of stage.** Rejected because parsing beside phpactor would pass the 1,536 MB limit of python_api, which already peaked at 1,132 MB.
- **Replace `bge-m3` with a small CPU model now.** Deferred because `potion-code-16M` has not been measured on DIA's projects. It is the last phase of the plan.

## Consequences

Positive:

- On the measured desktop, a first index becomes usable in about 1 to 2 minutes instead of 1.6 to 2.4 hours [expected].
- Search keeps working when the embedding model is stopped, out of quota or turned off.
- Adding keywords may also improve search on machines with a GPU (81% to 87% in the top 10 in the test above).

Negative:

- The same question can give a better answer an hour later, so every answer has to show whether its index is still improving.
- Until embeddings finish, questions in another language than the code, or in words the code does not use, find little.
- Assessments and automatic release checks start no earlier than today.
- An unchanged chunk keeps an embedding made from its former text, which listed language-server references, so for a while a project holds embeddings of both kinds of text. For this reason `EMBEDDABLE_TEXT_FORMAT` was not raised, although @.archcore/knowledge-base/sync-creates-new-revisions-and-reuses-unchanged-vectors.adr.md asks for that when `build_embeddable_text` changes: raising it would embed every chunk of every project again. The embedding model is the same, so the two kinds stay comparable.
- Search scores change from cosine similarity to rank fusion, so a score can no longer be read as similarity.

## Superseded when

- Keywords alone find fewer than 65% of the expected chunks in the top 10 on `skiplanner-api`. This was measured on 2026-12-29 and missed: 62.1% on doc-comment questions and 37.9% on hand-written ones, or 66.7% with names guessed by the external model. The user chose on the same day to go on and accept keyword search as it is, so this condition no longer ends the decision by itself.
- A CPU embedding model embeds 13,000 chunks in under 2 minutes on the measured desktop, with a top-10 rate no more than 3 points below `bge-m3`.
