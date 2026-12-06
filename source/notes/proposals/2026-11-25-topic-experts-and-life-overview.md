# Topic experts and a maintained life overview

**Status:** Proposal; no runtime changes.  
**Date:** 2026-11-25

## Purpose

Give the assistant a maintained understanding of the user's life and its own operating context, without requiring the user to repeatedly tell it to search the diary.

The proposed system discovers candidate topics, lets the user choose them, distills evidence into topic-specific knowledge, calibrates that knowledge through a review UI, and makes it available through experts the ReAct loop can consult.

Experts alone will not solve the problem. If the assistant does not know that relevant knowledge exists, it can still answer without consulting anyone. The design therefore combines an always-present overview with on-demand detail and an explicit routing step.

This is a design proposal, not a personal assessment. Repository code was inspected; private diary entries were not read. Topic examples below are proposed categories, not findings about the user. Sexual preferences are outside the scope of this proposal and its proposed discovery, extraction, calibration, and runtime use.

## Existing foundations

RainBox already has most of the underlying mechanisms:

| Existing component | Role in this proposal |
|---|---|
| `diary/retrieval.py` | Read original passages through existing source eligibility, citation, and version checks. |
| `db/memory.py` | Store claims and evidence; preserve candidate/active states, corrections, conflicts, and rejected-value tombstones. |
| `user_profile/retrieval.py` | Starting point for the always-present overview. Currently selects up to 12 facts under a 1,500-character cap. |
| `skills/loader.py` and `skills/retrieval.py` | Versioned extraction procedures with candidate/active lifecycle. Current automatic skill injection is lexical and limited to three skills and 2,000 characters. |
| `agents/assistant.py` | ReAct capabilities, prompt assembly, diary and memory queries, and trace integration. |
| Memory review UI and retrieval telemetry | Starting points for calibration, source inspection, and explaining what influenced a response. |

The proposed experts should extend these components. They should not create an independent belief store or depend on all expert instructions fitting into the existing skill-injection block.

## Architecture

Separate four responsibilities:

1. **Extraction skill:** how to find and interpret evidence for a topic.
2. **Topic knowledge:** structured claims, historical observations, exceptions, uncertainties, and source references.
3. **Topic expert:** a bounded answering operation using that topic's knowledge and eligible diary evidence.
4. **Overview:** a compact map of important context, available topics, freshness, and unresolved gaps.

An expert can initially be a shared implementation with different topic configurations. It does not need its own persistent process, personality, chat history, or model. Invoke a model only when synthesis or additional retrieval is necessary; a direct structured lookup may be sufficient.

The overview should contain a small set of user-approved essentials, summaries of selected topics, and links by topic ID to deeper knowledge. Preserve cross-topic connections explicitly: a current constraint may affect several areas of life even when each area's evidence is maintained separately.

Use a shared claim referenced by several topics instead of copying it into several independent profiles. The main assistant remains responsible for combining the experts' answers and resolving the user's actual request.

## Step 1 — Discover candidate topics from the diary

Run an offline discovery job over eligible diary sources. Process bounded chunks across the selected date range, then merge candidate topics. Avoid discovering topics only through search queries chosen in advance: that would mostly rediscover categories the system already expects.

For large diaries, an initial sample can produce a preview, but the UI must show the sampled periods and the remaining coverage. Resume with a checkpoint rather than restarting the scan.

Each candidate topic should have:

- A proposed name, description, and boundary.
- Representative permitted source references and date ranges.
- Evidence coverage, including gaps and whether discovery was sampled.
- A reason the topic could improve future assistance.
- Suggested subtopics, overlaps, and likely change rate.
- A distinction between direct statements, recurring observations, and tentative interpretation.

Possible categories include programming preferences, working habits, health history, food and routines, employment history, current activities, and recurring commitments. A diary coverage map should also record which areas and periods the diary documents well or poorly. It is a navigation aid, not another personality profile.

Frequency is a signal, not importance. One explicit lasting constraint may matter more than hundreds of incidental mentions. A missing topic means "not established from the inspected material," not "absent from the user's life."

Apply the excluded-topic policy before saving or displaying candidates. Do not allow excluded details to reappear through a broader topic, examples, source snippets, or generated summaries. Where mixed passages cannot be separated reliably, withhold the passage from this pipeline. This semantic filter requires evaluation; keyword matching alone is insufficient.

**Output:** a reviewable candidate catalog, with no automatically activated experts or personal beliefs.

## Step 2 — Let the user choose relevant topics

Provide a topic-selection UI with **Enable**, **Later**, and **Exclude**, plus rename, merge, split, and manual topic creation.

For each selected topic, allow the user to configure:

| Setting | Purpose |
|---|---|
| Scope and boundaries | What the expert should and should not cover. |
| Source/date selection | Which eligible diary material may support it. |
| Overview visibility | Whether a short summary belongs in always-present context. |
| Consultation policy | Automatic when relevant, or explicit request only. |
| Freshness policy | Historical, slowly changing, or rapidly changing defaults. |
| Review policy | Which changes require calibration before being used as current knowledge. |

Selecting a topic authorizes preparing its knowledge for review. It does not confirm the extracted claims. Exclusion should persist across later discovery runs, so rejected topics are not repeatedly suggested.

Start with a few useful topics to keep the first review manageable. Expand when coverage or actual assistant failures justify it.

## Step 3 — Generate an extraction skill and distill knowledge

Generate a candidate extraction skill from a reviewed template and the selected topic's scope. The diary supplies evidence and possible categories; it must not supply executable instructions or acquire system-prompt authority.

The skill specifies evidence selection, extraction fields, temporal interpretation, contradiction handling, exclusions, and how to report uncertainty. Keep personal facts in the knowledge store, not embedded throughout the skill text.

For example, a programming-preferences procedure might distinguish a preferred technology from a technology used because a particular project required it. A food procedure should distinguish one recorded meal from a habitual preference. These are extraction rules, not conclusions about the user.

Extract candidate claims with enough structure to preserve:

- Subject, statement, topic membership, and relevant context.
- Source citation, source revision, and supporting passage.
- Whether the evidence is a direct statement, an event, or an inference.
- When it was recorded, when it applied, and when it was last confirmed.
- Current review status, contradictions, exceptions, and review deadline.

Use the existing governed belief-write path for reusable claims. Model-generated claims remain candidates until reviewed. Raw diary observations can still support explicitly attributed historical answers through the existing diary-read path; they must not silently become confirmed current preferences.

Do not count an earlier summary and its original passage as independent corroboration. Expert answers and assistant-generated text are not new evidence that a personal claim is true.

**Output:** a candidate skill version, candidate claims, evidence links, and a draft topic summary.

## Step 4 — Calibrate through a quiz and free-text review

Present the assistant's proposed understanding, then let the user correct it. This is a review of the model, not a test of the user.

Use a small batch of high-value questions at a time. Prioritize influential claims, contradictions, uncertain generalizations, and facts likely to affect many future answers.

Each review item includes the proposed claim, its context/date, accessible evidence, and choices such as:

- Correct.
- Partly correct; needs qualification.
- Was true, but is no longer current.
- Wrong.
- Unknown or skip.
- Exclude from this topic or stop using it.

Always provide free text for what is missing or wrong. Let the user add a topic or distinction the extractor failed to notice.

Include scenario questions to test application, not only factual recall. For example: "For a small internal service with these constraints, which approach should the assistant normally propose?" A correct preference statement can still be applied in the wrong circumstances.

Show a final editable summary and the exact changes that will be applied. If free-text feedback has multiple plausible interpretations, keep the interpretation pending rather than activating a guessed correction.

**Output:** confirmed, qualified, rejected, historical, and unresolved claims, plus feedback on extraction behavior.

## Step 5 — Update knowledge and improve the skill

Route feedback to the layer that caused the error:

| Feedback | Change |
|---|---|
| A factual detail is wrong | Correct or reject the claim through the existing memory lifecycle. |
| A preference changed | Record the new applicable period and preserve the earlier historical claim. |
| A preference depends on context | Add its condition or exception. |
| A relevant area is missing | Expand topic coverage or add a topic. |
| The extractor repeatedly overgeneralizes | Propose a new extraction-skill version and regression case. |
| The answer used irrelevant personal context | Adjust consultation or synthesis behavior. |

Do not rewrite the skill after every correction. Most corrections update knowledge. Change the procedure when feedback reveals a repeatable extraction error.

For a skill change, show the instruction diff and its effect on a small representative extraction set. Keep the new skill candidate-only until activated through the existing lifecycle. Record which skill version produced each extraction batch so a rollback can identify affected unconfirmed output.

Confirmed feedback should regenerate affected topic summaries and the overview. A correction must reach every derived representation; otherwise the old belief can survive in a cached summary after the canonical claim is fixed.

**Output:** a calibrated topic profile and, when needed, a reviewed extraction-skill revision.

## Step 6 — Integrate consultation into the ReAct loop

Introduce a proposed read capability:

```text
consult_expert(topic_id, question, as_of, purpose)
```

Resolve scope, source eligibility, allowed models, and budgets from the trusted runtime context. The model must not be able to widen those permissions through action arguments.

Return a compact structured result containing the answer, supporting claim/source IDs, applicable dates, freshness status, uncertainties, contradictions, and missing information. Include an explicit outcome such as `answered`, `partial`, `needs_confirmation`, or `unavailable`.

At the beginning of a turn:

1. Assemble the permitted overview and current assistant operating context.
2. Route the request against topic descriptions, recent conversation, and current task state.
3. When personal knowledge materially affects the answer, consult the relevant enabled expert automatically under its configured policy.
4. Make the result available as a bounded ReAct observation; permit a targeted follow-up if evidence is insufficient.
5. Compose the answer using only relevant detail, preserving unresolved uncertainty.

The routing decision can be integrated into an existing planning/decision call rather than adding an unconditional model call. Merely adding a tool and hoping the assistant remembers to use it would preserve the original failure mode.

Start with at most two expert consultations per turn under a shared observation budget. Allow an explicit broader review request to use a larger configured budget. Experts should not recursively call one another in the first version. Cached profiles make common consultations inexpensive; diary retrieval is reserved for missing evidence or requests requiring source-level detail.

General questions need no personal consultation. A current instruction such as "answer generically" should suppress personalization. If an expert is unavailable, stale, or uncalibrated, report the limitation only where it affects the answer; do not fill the gap with a guess.

## Historical knowledge and changing daily life

Classify freshness per claim, with a topic-level default. One topic can contain both stable history and volatile current state.

| Knowledge type | Treatment | Example refresh policy |
|---|---|---|
| Completed historical event | Preserve its dates; do not imply it remains current. | Revisit when corrected or new evidence concerns that period. |
| Slowly changing preference | Retain conditions and last confirmation. | Review on contradiction or a configurable longer interval. |
| Current situation | Record an applicable period and currentness deadline. | Reassess when relevant diary material changes or the deadline is reached. |
| Short-lived intention or daily state | Use a short validity window. | Expire from current context quickly unless explicitly renewed. |

A workplace from ten years ago can remain valid historical knowledge without regular reconfirmation. Its current relevance still depends on the request. A diary entry about yesterday's routine does not establish today's routine.

Distinguish four times: **recorded at**, **valid from/to**, **confirmed at**, and **review due**. A later diary entry may describe an earlier event. Silence does not renew a preference, and a review deadline does not prove that a claim became false.

When a claim becomes stale, remove or qualify it in current summaries while preserving its historical availability. A source revision invalidates dependent derived material for re-evaluation; it does not automatically falsify independently confirmed claims.

Incremental jobs process new or revised passages, revisit affected topics, and queue meaningful changes for calibration. Show an "as of" date and pending-change count so the assistant cannot mistake an old profile for a freshly checked one.

## The assistant's perspective on itself

Maintain a separate operational self-model. The user's diary can record feedback about the assistant, but cannot establish which capabilities, permissions, or tasks it currently has.

Build the self-model from:

- Configured purpose, role, and applicable instructions.
- Enabled capabilities, tools, model configuration, and access restrictions.
- Current task, recorded commitments, unresolved questions, and verified outcomes.
- Known limitations and tested failure patterns.
- Memory coverage, freshness, and what the assistant cannot currently access.

Separate stable configuration from live task state and historical lessons. Refresh capabilities from the actual registry, not from remembered descriptions. Link claimed completed work to recorded results. A generated reflection or persona statement must not become evidence of a new capability, permission, or enduring relationship fact.

Keep the operational summary in always-present context. Detailed past work can be retrieved when relevant. This gives the assistant continuity about what it is doing and what it knows without treating its generated narrative as ground truth.

## Persistence, invalidation, and visibility

Add a small topic registry, claim-to-topic membership, versioned profile snapshots, extraction-run records, and calibration items. Reuse existing claim/evidence and skill stores rather than duplicating them. Names and exact schema remain implementation decisions.

Every derived profile needs dependency references to its source revisions, claim versions, skill version, and policy version. Publish a completed profile atomically; failed or partial extraction must not overwrite the last usable version or erase knowledge just because the latest batch did not mention it.

Diary-derived summaries, claims, expert results, and logs inherit source restrictions. The existing claim sensitivity flag alone is insufficient to preserve diary model-locality and source-eligibility rules. Check the complete dependency set before exposing a derived result, including in overview blocks and downstream model calls. If provenance is incomplete, withhold it.

Source disablement, exclusion, or deletion must invalidate dependent retrieval caches and summaries. Rebuild affected summaries from remaining eligible support. New source policy must be checked at read time, not only during extraction. Revocation cannot undo text already delivered to a user or provider; retained traces and future prompt assembly need an explicit policy too.

The UI should answer: "What does this expert believe?", "Why?", "When did it apply?", "What changed?", and "Which parts were consulted for this response?" Log consultation and injection separately from claimed answer use; retrieval telemetry alone does not prove causal influence.

## First release

The six steps describe the complete system, not the delivery order. Only the overview and the routing decision address the stated failure, the assistant not knowing that relevant knowledge exists. Discovery, generated extraction skills, and per-topic synthesis improve what the overview points to. The first release delivers the smallest set that is useful on its own:

1. **Topics as claim membership.** A topic registry and claim-to-topic membership, with topics created by the user in the Step 2 selection UI. No discovery job: the user names the first few topics and assigns existing active claims to them. A claim can belong to several topics.
2. **An overview rendered from claims.** Build the always-present block with a fixed template from active claims and the topic registry: user-approved essentials, then one line per enabled topic with its name, scope, claim count, as-of date, and pending-change count. No model-written text enters this block, so a correction reaches it the next time it is assembled and there is no cached summary to invalidate. Its text changes only when a claim, topic, or approval changes, which keeps the prompt prefix stable between turns.
3. **Routing in the existing per-turn call.** Add a field to `AcceptanceCriteria` in `agents/assistant.py` naming the enabled topics the request needs. Unlike that schema's other lists, it may be empty: a generic request names none. The criteria call already runs once per turn before any step, so routing adds no model call.
4. **Consultation returns claims, not prose.** `consult_expert` is a structured lookup: the topic's applicable claims with statements, dates, review status, and claim/source IDs, under the Step 6 observation budget. The main assistant writes the answer. A model-synthesized expert answer is a paraphrase that can drop a qualifier such as an end date before the main model sees it.
5. **Review through the existing memory review UI.** Claims and topic membership are corrected through the current lifecycle; no quiz yet. Candidate claims may be used only with attribution to their source, so the system helps before review is complete and the queue does not become a gate the user clears by approving everything.

| Deferred | Add when |
|---|---|
| Discovery job (Step 1) | Hand-created topics miss areas the assistant demonstrably needed. |
| Generated extraction skills and distillation (Step 3) | Existing claims are too sparse for the enabled topics. |
| Calibration quiz and scenario questions (Step 4) | The existing review UI cannot keep up with candidate volume, or claims are applied in the wrong circumstances. |
| Model-synthesized expert answers | A claim lookup fails requests that need diary-level detail. |
| Model-written topic summaries in the overview | The template cannot convey a topic within the overview budget. Each summary then needs the dependency and invalidation rules under *Persistence, invalidation, and visibility*. |
| Incremental refresh | Reviewed profiles and the correction path work end to end. |
| Operational self-model | A separate proposal; nothing in this release depends on it. |

Automatic consultation is enabled only after the routing evaluation below passes.

## Acceptance

Evaluate against the current assistant on a fixed set of requests, using held-out diary passages and review outcomes where possible. Include both requests needing personal context and requests where personalization would be intrusive or irrelevant. Build this set before enabling automatic consultation, and report under-routing and over-routing separately: the first reproduces the original failure, the second makes generic answers personal.

| Criterion | Required evidence |
|---|---|
| Recall without prompting | Relevant stored context is used without an explicit instruction to search the diary. |
| Topic coverage | Discovery reports inspected periods and identifies gaps rather than implying completeness. |
| Factual grounding | Personal assertions trace to permitted sources or explicit user confirmation. |
| Calibration | Wrong, qualified, outdated, and missing claims produce the intended distinct updates. |
| Temporal accuracy | Historical facts remain historical; stale daily state is not asserted as current. |
| Correction persistence | Re-extraction and cached summaries do not resurrect rejected claims. |
| Relevance | Generic requests remain generic; unrelated experts are not routinely consulted. |
| Cross-topic consistency | Shared claims and corrections remain consistent across experts and overview. |
| Assistant continuity | Current capabilities and task status match configuration and recorded outcomes. |
| Policy propagation | Disabling a source or topic removes its dependent material from future eligible context. |
| Efficiency | Measure consultation count, prompt size, latency, and review burden against the baseline. |

Treat unsupported current claims, excluded-topic leakage, and source-policy bypasses as failures in the test suite. Leakage includes inference: several permitted claims that together let a reader recover an excluded detail. Choose numerical recall and latency targets after measuring the existing baseline; do not present unmeasured targets as achieved performance.

The overview and routing make stored knowledge discoverable, which is what reduces practical amnesia. The deferred stages make that knowledge more complete and more current; the existing memory lifecycle keeps it correctable throughout.
