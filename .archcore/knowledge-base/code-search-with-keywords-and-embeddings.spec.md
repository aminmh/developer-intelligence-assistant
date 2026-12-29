---
title: "Code Search with Keywords and Embeddings"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "embeddings"
surface: interface
---

## Purpose & Scope

Normative for how DIA searches the chunks of an indexed revision by text: what is stored for keyword search, how keyword and embedding results combine, and what callers get when one of them is missing. Chat, agent tools, assessment and data checks depend on it.

Not covered: when embeddings are made (`staged-indexing`), graph expansion after the first hits, exact text search over files (@api/Python-Service/app/agent_tools/navigation.py `code_text_search`), and business-rule search (@api/Python-Service/app/code_quality/rule_search.py).

## Surface

### Operations

- `CodePropertyGraph.hybrid_retrieve` in @api/Python-Service/app/index/llamaindex_layer.py. It gains one optional parameter, `code_names`: a function that returns likely names of the code the query asks for.
- @api/Python-Service/app/index/code_names.py asks the external model for those names. `project_code_names` checks the project's consent and removes secrets first.
- @api/Python-Service/app/index/static_model.py is the built-in embedding model, `blink-code-16M`: the provider `builtIn`. The API image brings its files in `BUILT_IN_MODEL_DIR`.
- A new tokenizer module, @api/Python-Service/app/index/keywords.py, turns text into a keyword vector.
- Each result row gains `match`: `keyword`, `embedding` or `both`, and `similarity`: its cosine similarity, or none when embeddings did not find it.
- The response gains `failure_detail`, the reason behind `failure_code`.
- The response and its retrieval trace gain `embedding_coverage` (`done`, `total`).
- `mode` gains the value `keyword_only`.

### Errors

- `failure_code` keeps `embedding_unavailable`, `qdrant_unavailable`, `collection_missing` and `qdrant_search_failed`.

### Compatibility and Versioning

- A new collection holds the sparse vector `keywords` (Qdrant IDF modifier) and, once the first embedding exists, the vector `dense`.
- A collection indexed before this contract holds one unnamed embedding and no keywords. It stays readable and is not rewritten.
- The collection's metadata records the tokenizer version that made its keyword vectors (`keyword_format`). A collection with another version is searched by embeddings alone.

## Normative Behavior

1. WHEN a chunk is stored, the indexer MUST build its keyword vector from its path, names, signature, docblock and complete code.
2. WHEN the tokenizer reads an identifier, it MUST emit the whole identifier and its camelCase and snake_case parts.
2a. The tokenizer MUST reduce the singular and the regular plural of an English word to the same stem, also for words of three and four letters.
3. The tokenizer MUST keep words of every script.
4. WHEN a query arrives, the search MUST tokenize it with the tokenizer version of the searched collection.
5. WHEN a query arrives, the search MUST run a keyword search and an embedding search over the selected revision.
6. WHEN both searches return hits, the search MUST combine them by reciprocal rank fusion, with half the weight for keywords. Clause 24 sets the weights for the built-in model.
6a. WHEN chat searches a revision and its saved knowledge, the search MUST rank both in one search. Rationale: a score is a rank within one search, so the best hit of a second search scores high however weak it is.
7. WHEN the caller passes a class or file filter, the search MUST apply it to both searches.
8. WHEN graph expansion runs, the search MUST start it from the combined hits.
9. WHEN results are returned, the search MUST set `match` on each result found by text.
10. WHEN a searched revision lacks some embeddings, the search MUST report `embedding_coverage`.
11. WHEN only keywords produced the text hits, the search MUST set `mode` to `keyword_only`.
12. WHEN a collection has no keyword vectors, the search MUST use embeddings alone.
13. WHEN reading a stored embedding, the reader MUST accept both the unnamed and the `dense` layout.
14. WHEN assessment receives `keyword_only` results, it MUST use them and state in its report that embeddings were not used.
14a. IF embeddings are unavailable and keywords find nothing for one query of an assessment, THEN the assessment MUST keep what its other queries found. It reports `embedding_unavailable` only when no query found code.
15. WHEN chat answers from a revision with unfinished stages, the answer MUST say that its index is still improving.
16. WHEN chat answers with the external model and a searched collection has keywords, the search MUST also look for names of the code that the model guesses from the question.
16a. WHEN an assessment searches the code of a business rule, or a data check is drafted from a description, the search MUST also look for guessed names. The fixed category searches of an assessment use none.
16b. WHEN `/search-all` gets the collection of a ready revision, the search MUST also look for guessed names. For any other collection it MUST NOT ask a model.
17. WHEN chat answers with the local model or only previews its context, the search MUST NOT ask a model for names.
18. WHILE the embedding provider is `none`, DIA MUST NOT send a text to an embedding model, and a search of a collection with keywords MUST return no `failure_code` for the missing embedding.
19. WHILE the embedding provider is `none`, the chat router MUST choose the route by fixed words, and MUST send only small talk to the `chat` route. Rationale: that route never reads the selected project.
20. WHILE the embedding provider is `none`, rule search MUST use keywords, and link suggestions MUST say that they need an embedding model.
21. WHILE a revision lacks embeddings, link suggestions MUST refuse with the number of chunks that have one. Chunks that the embedding model refused do not count as lacking.
22. WHILE the embedding provider is `builtIn`, DIA MUST make embeddings inside the API process, without a request to another program or service.
23. IF the files of the built-in model are missing, THEN embedding MUST fail with a message that says to rebuild the API image, and indexing MUST still make the revision usable.
24. WHILE the embedding provider is `builtIn`, the search MUST embed the query together with the guessed names, and MUST weigh keywords and embeddings equally. Other providers embed the query alone. Rationale: the model averages word pieces; with names in the keyword search only, it lowered the top-10 rate from 66.7% to 45.5% (measured on 2026-12-29).
25. WHILE the embedding provider is `builtIn`, clause 19 MUST apply, and a routing correction MUST be refused with the reason. Rationale: by its similarities 45 of 48 English questions about a project were sent to small talk.
26. WHILE the embedding provider is `builtIn`, link suggestions MUST use the similarity limit 0.40 in place of 0.55. They MUST search guessed names only when the project allows both its source and its rule text to go to the external model.
27. The embeddings of data that all projects share MUST stay in a collection of their own for `builtIn`. Rationale: its vectors have 256 numbers.

## Constraints & Invariants

- Keyword search MUST NOT send source outside the installation, and MUST work without a model. Rationale: it is the path for projects without remote-source consent.
- The request for names MUST hold only the searched text (the question, business rule or description), after secrets are removed and the project's consent is checked.
- Keyword search MUST stay inside the selected project and revision.
- `score` orders the results of one response. Callers MUST NOT compare it with a fixed similarity threshold. Rationale: fused scores are ranks, not similarities. A caller that needs a threshold uses `similarity`, as rule suggestions in @api/Python-Service/app/code_quality/rule_code.py do.
- Keyword search SHOULD answer within 100 ms at the 95th percentile on a revision of 15,000 chunks (measured on 2026-12-29: 11 ms on 13,383 chunks, i7-11700).

## Failure Behavior

0. IF the embedding provider is `none` and the collection has no keywords, THEN the search MUST return `embedding_unavailable` with a detail that names the missing model, and **Re-index** MUST rebuild the revision with keywords.
1. IF the query cannot be embedded within the query time limit, THEN the search MUST return keyword results with `failure_code` `embedding_unavailable`.
2. IF Qdrant is unreachable, THEN the search MUST return no results with `failure_code` `qdrant_unavailable`.
3. IF a query holds no searchable word, THEN the search MUST use embeddings alone.
4. IF the external model gives no names within 5 seconds, THEN the search MUST go on with the question alone.

## Conformance

An implementation conforms when it satisfies every clause, constraint and failure rule above.

Example: Given a revision without embeddings, When a developer asks where unchanged vectors are reused, Then the search returns `_reusable_vectors` with `match: keyword` and `mode: keyword_only`.

Check map (tests are new unless the file already exists):

- 1: test_keyword_search.py::test_keyword_vector_covers_full_code
- 2: test_keyword_search.py::test_identifiers_are_split_and_kept
- 2a: test_keyword_search.py::test_word_endings_of_one_word_match and ::test_a_plural_in_a_question_finds_the_singular_in_code
- 3: test_keyword_search.py::test_words_of_every_script_are_kept
- 4: test_keyword_search.py::test_query_uses_collection_tokenizer
- 5: test_keyword_search.py::test_both_searches_run
- 6: test_keyword_search.py::test_results_are_rank_fused
- 6a: test_keyword_search.py::test_code_and_its_knowledge_are_ranked_in_one_search and test_hybrid_answer_path.py::test_only_a_collection_and_its_own_knowledge_are_searched_together
- 7: test_keyword_search.py::test_filters_apply_to_both
- 8: test_hybrid_graph_legs.py::test_graph_starts_from_fused_hits
- 9: test_keyword_search.py::test_match_is_reported
- 10: test_retrieval_trace.py::test_embedding_coverage_is_reported
- 11: test_keyword_search.py::test_keyword_only_mode
- 12: test_keyword_search.py::test_old_collection_uses_embeddings
- 13: test_vector_reuse.py::test_reads_unnamed_and_dense_layouts
- 14: test_code_quality_semantic_context.py::test_keyword_only_is_used_and_reported
- 14a: test_code_quality_semantic_context.py::test_a_query_without_a_keyword_match_keeps_what_the_others_found
- 15: test_hybrid_answer_path.py::test_answer_says_index_is_improving
- 16: test_keyword_search.py::test_guessed_names_are_searched_too
- 16a: test_code_quality_semantic_context.py::test_only_business_rules_are_searched_with_guessed_names and test_code_names.py::test_data_checks_look_for_the_names_of_the_description
- 16b: test_code_names.py::test_the_search_endpoint_asks_only_for_a_projects_revision
- 17: test_hybrid_answer_path.py::test_names_are_guessed_only_for_an_answer_from_the_external_model
- 18: test_no_embedding_model.py::test_no_caller_reaches_a_model and ::test_chunks_are_stored_and_found_by_keywords
- 19: test_no_embedding_model.py::test_questions_get_a_route_that_reads_the_project
- F0: test_no_embedding_model.py::test_a_revision_from_before_keyword_search_says_what_is_missing and test_upload_revision_identity.py::test_without_a_model_an_old_revision_is_rebuilt_with_keywords
- 20: test_no_embedding_model.py::test_rules_use_keywords_and_vectors_are_made_again_later and ::test_link_suggestions_say_that_they_need_a_model
- 21: test_code_quality_rule_assist.py::test_suggestions_wait_for_the_embeddings
- 22: test_built_in_model.py::test_a_text_is_the_average_of_the_word_pieces_the_model_knows
- 23: test_built_in_model.py::test_a_missing_model_says_what_to_do and ::test_without_the_model_files_the_revision_still_becomes_usable
- 24: test_built_in_model.py::test_names_are_searched_by_meaning_too_and_only_here and ::test_keywords_weigh_as_much_as_the_built_in_model
- 25: test_built_in_model.py::test_fixed_words_choose_the_route and ::test_a_routing_correction_says_why_it_is_not_kept
- 26: test_built_in_model.py::test_link_suggestions_have_a_limit_and_names_of_their_own
- 27: test_built_in_model.py::test_shared_collections_do_not_mix_vector_sizes
- Consent and secrets: test_code_names.py::test_a_projects_text_goes_out_only_with_its_consent and ::test_secrets_are_removed_from_a_projects_text
- F1: test_keyword_search.py::test_embedding_failure_returns_keywords
- F2: test_retrieval_trace.py::test_qdrant_unavailable
- F3: test_keyword_search.py::test_query_without_words
- F4: test_code_names.py::test_a_failed_call_gives_no_names_and_is_tried_again
