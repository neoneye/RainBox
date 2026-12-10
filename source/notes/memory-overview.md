# Memory — overview

For real LLM agents, *memory* is what makes consecutive tasks better than the sum of one-shot prompts. This repo now has a first-class memory layer rather than just a design sketch.

The implemented memory model is provenance-first:

- `memory_claim` stores the remembered belief: text, optional subject/predicate/object, scope, kind, lifecycle status, confidence, sensitivity, and expiry.
- `memory_evidence` stores how the belief became known. Supported provenance values are `observed_from_source`, `inferred_by_model`, `confirmed_by_user`, and `imported_from_transcript`.
- A claim can have multiple evidence rows. Confirmation adds evidence; it does not erase the original source.
- Claim lifecycle is explicit: `candidate`, `active`, `superseded`, `rejected`, `expired`.
- Sensitivity is explicit: `public`, `private`, `secret`. Normal retrieval excludes `secret`.

Explicit memory commands are handled by `memory/ops.py`, matched before the Q&A/vector path initializes:

- `remember that ...`
- `forget ...`
- `confirm that ...`
- `correct that OLD -> NEW`
- `what do you remember?`
- `what do you remember about ...`
- `why do you remember ...`
- `which memories did you use?`

`StructuredChatAgent` is the first runtime consumer. For each chat turn it:

1. filters room history down to real `kind='message'` rows,
2. retrieves active, non-expired, non-secret memory claims by deterministic token overlap,
3. prepends a compact `Relevant remembered facts:` block to the prompt,
4. records a folded `debug-memory` row for audit,
5. writes `RetrievalEvent` rows for `retrieved` and `used` memory claims.

Feedback closes the loop. Agent messages can be upvoted or downvoted. Feedback is stored in `feedback_event`; same-turn `debug-memory` / `debug-query` context is snapshotted, and downvotes write `retrieval_event(stage='downvoted')` rows for involved memory claims or Q&A entries when diagnostic context is available. The diagnostic lookup is scoped to the rated turn so a later no-memory answer does not accidentally downvote an earlier memory.

The eval loop makes memory behavior measurable:

- `FeedbackEvent` rows can be promoted into `EvalCase` rows.
- `evals/runner.py` runs deterministic `chat_reply` and `memory_retrieval` cases.
- `evals/compare.py` compares candidate runs against baselines and gates regressions.
- `evals/optimizer.py` tries bounded candidate configs such as `memory_retrieval_limit`.
- `evals/monitor.py` samples recent production chat outputs into eval runs.

So the current shape is:

```
real chat -> memory retrieval -> feedback -> eval case -> eval run -> comparison/gate -> safer change
```

This is still early. Retrieval is lexical, not semantic; attribution can say a memory entered the prompt, not that it truly caused the final wording; automatic candidate extraction is not implemented; and eval comparison still needs strict case-set hardening so candidates cannot add unmatched easy cases to inflate their means. The detailed architecture and next steps live in [`memory-architecture.md`](memory-architecture.md).
