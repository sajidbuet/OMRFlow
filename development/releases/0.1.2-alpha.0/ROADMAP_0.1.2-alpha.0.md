# `0.1.2-alpha.0` roadmap — generalized assessment model, classroom forms, LaTeX question bank and publication-readiness

> **Planning document only. Do not begin implementation until `v0.1.1-alpha.0`
> has completed its release gate and has been tagged/released.**
>
> This release generalizes OMRFlow beyond the current recruitment-test model,
> where one `ExamSet` simultaneously represents a candidate population, an
> attendance list, a question paper, an answer key and a separate merit list.
> `0.1.2-alpha.0` separates those responsibilities so the existing recruitment
> workflow remains valid while a classroom assessment may use **one shared
> cohort/attendance roster and several randomized paper forms** that contribute
> to one combined result.
>
> The second major stream introduces a **native LaTeX-compatible question bank,
> integrated LaTeX editor with compiled preview, assessment blueprinting,
> deterministic multi-form generation, and printable PDF export**.
>
> The question-bank/form-generation work is deliberately split into several
> small phases. No phase should ask Claude Code to implement the entire authoring,
> generation and analytics subsystem at once.

---

## 1. Release objective

Generalize OMRFlow from:

```text
Recruitment model today

Project
 ├── Set 10
 │    ├── roster / attendance
 │    ├── question paper
 │    ├── answer key
 │    └── merit list
 └── Set 11
      ├── roster / attendance
      ├── question paper
      ├── answer key
      └── merit list
```

into an assessment model that also supports:

```text
Classroom assessment

Project / Assessment
 └── ResultGroup: EEE 415 CT1
      ├── one student roster / attendance list
      ├── PaperForm A
      ├── PaperForm B
      ├── PaperForm C
      └── one combined gradebook / result

Question bank
 └── LogicalItem
      ├── LaTeX question content
      ├── logical answer choices
      ├── topic / subtopic
      ├── Course Outcome mapping
      ├── optional Bloom level
      └── optional distractor metadata
```

The physical paper form determines **how a response is interpreted**. The
result group determines **who is evaluated together**.

This release must preserve all `0.1.1` ScanSession, ScanBatch, crash-safe
persistence, intake, Resolve, rescan, provenance and session-effective-population
semantics.

---

## 2. Non-negotiable architectural decisions

### 2.1 `ResultGroup` and `PaperForm` are separate concepts

Do not implement classroom support by adding scattered `if classroom_mode`
branches to the existing set-scoped code.

Define:

- **ResultGroup** — the population evaluated together. Owns roster/attendance,
  result/gradebook scope, ranking or grading policy, and report scope.
- **PaperForm** — the physical question-paper variant received by a candidate.
  Owns a visible form code, printed mark, item order, option permutation and
  form-specific rendering manifest.

Recruitment compatibility is represented as a 1:1 relationship:

```text
ResultGroup 10 ── PaperForm 10
ResultGroup 11 ── PaperForm 11
```

Classroom use is 1:N:

```text
                 ┌── PaperForm A
EEE415 CT1 ──────┼── PaperForm B
                 ├── PaperForm C
                 └── PaperForm D
```

### 2.2 Keep one OMRFlow Project = one assessment for `0.1.2-alpha.0`

Do **not** turn OMRFlow into a semester/LMS/course-management system in this
release.

Examples:

```text
EEE415-CT1/
EEE415-CT2/
```

may remain separate OMRFlow projects.

Cross-assessment comparison may use persistent logical-item / item-family IDs
and research export later, without introducing a course container now.

### 2.3 `LogicalItem` is the canonical question identity

A question's educational identity must not depend on its printed question
number.

Example:

```text
LogicalItem DL-023

Form A: Q17 → DL-023
Form B: Q05 → DL-023
Form C: Q24 → DL-023
```

Question statistics, topic analytics and Course Outcome analytics operate on
logical items, not physical positions.

### 2.4 Logical option identity is separate from printed option position

If choices are shuffled, the system records the permutation.

Example:

```text
DL-023 logical choices: a,b,c,d
Form A printed order: c,a,d,b
Form B printed order: b,d,a,c
```

A scanned physical answer is mapped back to its logical answer before scoring,
distractor analysis and cross-form analytics.

### 2.5 Course Outcome metadata belongs to the logical item

Do not duplicate outcome metadata per generated form.

A logical item may contain:

- topic;
- subtopic;
- one or more Course Outcomes;
- optional mapping weight;
- optional Bloom/cognitive level;
- optional instructor-authored distractor tags.

### 2.6 LaTeX is a native authoring capability; AMC syntax is not a requirement

`0.1.2-alpha.0` does **not** implement AMC-TXT compatibility.

The question bank must be capable of storing and editing LaTeX-compatible
question/choice content. The integrated editor compiles OMRFlow-generated LaTeX
documents and shows a preview.

Auto Multiple Choice (AMC) may be used as a **design reference only**.
No GPL-covered AMC source code is copied, translated, ported or adapted into
the MIT-licensed OMRFlow core.

### 2.7 Visible paper-form identity is required

Every generated paper form has a stable visible code such as `A`, `B`, `C`,
`D`. It is printed prominently on the question paper, preferably in the header
of every page.

Candidates must fill the corresponding existing set/form-code field on their
OMR answer sheet.

Internally this value is a `PaperForm` identity, even if the student-facing
label remains **SET A**, **SET B**, etc.

### 2.8 Form manifests are authoritative

Every generation run must store a deterministic manifest containing at least:

- assessment identity/revision;
- question-bank revision/fingerprint;
- blueprint revision/fingerprint;
- generator version;
- random seed;
- paper-form identity;
- printed question number → logical-item mapping;
- logical option → printed option permutation;
- derived answer key;
- source/asset fingerprints required to reproduce the PDF.

Scoring and analytics consume this manifest. They must not reconstruct mappings
heuristically from rendered PDFs.

---

## 3. Compatibility requirements

### Recruitment projects

Existing recruitment projects must continue to behave as before:

- independent attendance roster per existing set;
- independent answer key;
- independent merit list;
- independent report;
- no combined cross-set result unless the operator explicitly migrates/configures
  a different model in a future release.

Migration must create behaviorally equivalent `ResultGroup` / `PaperForm`
relationships rather than reinterpret historical data.

### Classroom projects

A classroom result group normally has:

- one roster/attendance source;
- zero or more paper forms;
- exactly one effective script per student in the result group;
- one combined score/result list;
- form-specific scoring interpretation;
- canonical item-level and outcome-level analytics across all forms.

A student submitting Form A and Form B in the same result group is a duplicate
or rescan/reconciliation case, not two legitimate results.

---

## 4. Shared-roster and reconciliation semantics

For a classroom assessment:

```text
registered students: 200
received effective scripts: 193
absent/missing: 7

Form A: 97 scripts
Form B: 96 scripts
```

The application must **not** report that 103 students are missing from Form A
and 104 from Form B.

Attendance/reconciliation is scoped to `ResultGroup`; the form is an attribute
of each script.

Optional form assignment may be added later:

```text
Student 1900011 → expected Form A
Student 1900012 → expected Form B
```

If implemented in this release, mismatch is a review flag, not silently fixed.

---

## 5. LaTeX authoring architecture

### 5.1 Question content

Each `LogicalItem` stores authoring content without depending on physical form
position. The data model must support at least:

- stable item ID;
- question stem;
- 2–N choices;
- one or more correct logical choices as permitted by item type;
- explanation/solution text (optional);
- figures/assets;
- LaTeX math and environments in controlled fields;
- topic/subtopic;
- Course Outcome mapping;
- optional Bloom level;
- optional tags;
- optional distractor annotations.

The canonical bank data may be database-backed, structured files, or a hybrid.
The decision must be recorded in an ADR before implementation.

### 5.2 Integrated LaTeX editor

The editor should provide:

- source pane;
- item metadata pane;
- compile/refresh action;
- preview pane;
- compiler diagnostics;
- line/error mapping where practical;
- autosave/draft protection;
- explicit indication when the preview is stale;
- no application crash when LaTeX compilation fails.

The editor does not attempt to become a complete TeX IDE.

### 5.3 LaTeX compiler boundary

LaTeX compilation is an external-process boundary.

Requirements:

- detect supported compiler(s);
- configurable executable path;
- bounded compile timeout;
- isolated temporary build directory;
- capture stdout/stderr/log;
- no shell interpolation of untrusted paths;
- source/assets copied or referenced through a controlled build workspace;
- generated files are reproducible from manifest + source;
- compiler absence is a clear user-facing setup condition, not an application
  failure.

Bundling a TeX distribution is **out of scope for the first implementation**
unless a later packaging decision explicitly adds it.

---

## 6. Form generation modes

### Required for `0.1.2-alpha.0`

**Shuffle-only equivalent forms**

All forms contain the same logical items; question order may differ and answer
choice order may differ.

This is the preferred mode for initial classroom/research validation because it
does not require psychometric equating of different question pools.

Example:

```text
Form A Q1  → DL-007
Form A Q2  → DL-014

Form B Q1  → DL-014
Form B Q8  → DL-007
```

### Optional / later in the same release only if the required path is stable

**Blueprint-sampled forms**

Items may be selected from a question bank under constraints such as:

- count per topic;
- count per Course Outcome;
- count per Bloom level;
- inclusion/exclusion tags;
- total marks;
- item reuse rules.

Different sampled forms must be clearly labelled as different physical forms.
No claim of psychometric equivalence is made automatically.

### Deferred beyond `0.1.2-alpha.0`

- adaptive testing;
- automated psychometric equating;
- AI/LLM question generation;
- automatic misconception inference;
- online testing;
- LMS integration;
- automatic replacement of poor items using AI.

---

## 7. Proposed schema/domain concepts

Names are provisional until the architecture phase records the ADR.

```text
result_group
------------
result_group_id
code
description
display_order
result_policy / mode metadata

paper_form
----------
paper_form_id
result_group_id
code
physical_mark
description
display_order
generation_manifest_id

course_outcome
--------------
outcome_id
code
description

logical_item
------------
item_id
stable_code
item_type
stem_source
solution_source
topic
subtopic
bloom_level
...

item_choice
-----------
choice_id
item_id
logical_code
content_source
is_correct
distractor_tag

item_outcome
------------
item_id
outcome_id
weight

assessment_blueprint
--------------------
blueprint_id
revision
definition / fingerprint

generation_manifest
-------------------
manifest_id
generator_version
seed
bank_fingerprint
blueprint_fingerprint
created_at
created_by

form_item
---------
manifest_id
paper_form_id
physical_question_number
item_id
option_permutation
```

Existing answer-key storage may be retained behind an adapter initially, but
the generated form key must derive from the form manifest rather than becoming a
second independent truth.

---

## 8. Phase plan

The implementation sequence deliberately separates the generalized assessment
model from the LaTeX/question-bank subsystem, then splits the authoring and
generation subsystem into small phases.

| Revised phase | Scope | Depends on | Migration | Status |
|---|---|---|---|---|
| **1** | Architecture freeze + compatibility specification | `0.1.1-alpha.0` released | none | Planned |
| **2** | ResultGroup / PaperForm domain + migration | 1 | yes | Planned |
| **3** | Shared roster, attendance and cross-form reconciliation | 2 | maybe | Planned |
| **4** | Combined scoring, Results, Reports and recruitment regression | 3 | maybe | Planned |
| **5** | LogicalItem + canonical option mapping | 4 | yes | Planned |
| **6** | Outcome/topic/Bloom metadata + canonical analytics | 5 | yes | Planned |
| **7** | LaTeX compiler service + safe preview prototype | 1 | none | Planned |
| **8** | Integrated LaTeX item editor | 5, 7 | maybe | Planned |
| **9** | Question-bank repository + browser/search/tagging | 8 | yes/maybe | Planned |
| **10** | Assessment blueprint model + validation | 6, 9 | yes | Planned |
| **11** | Deterministic shuffle-only form generator + manifest | 10 | yes | Planned |
| **12** | Printable LaTeX/PDF exam renderer + visible form codes | 11 | none/maybe | Planned |
| **13** | Form-derived answer keys + end-to-end scan/scoring integration | 11, 12 | maybe | Planned |
| **14** | Blueprint-sampled question selection (optional Alpha scope) | 13 | none/maybe | Planned |
| **15** | Publication/research instrumentation + de-identified export | 6, 13 | maybe | Planned |
| **16** | Qualification, real class-test readiness and Alpha release gate | 1–15 required subset | none | Planned |

Phases 7–9 may proceed in parallel with phases 2–6 after Phase 1, but **the form
generator must not be implemented before LogicalItem identity and form mapping
semantics are frozen**.

---

## 9. Detailed phase scope

### Phase 1 — Architecture freeze + compatibility specification

**Goal.** Decide terminology, invariants, migration behavior and non-goals before
touching production code.

**Required outputs.**

- ADR: `ResultGroup` vs `PaperForm`.
- ADR: `LogicalItem` / logical-choice identity.
- ADR: question-bank storage representation.
- ADR: LaTeX compile boundary and supported compiler strategy.
- Migration plan for every current `ExamSet`.
- Compatibility matrix for recruitment and classroom workflows.
- Exact definition of which legacy fields/tables remain authoritative during
  transition.
- Acceptance cases for old projects before implementation begins.
- `0.1.2-alpha.0` version bump occurs only when implementation starts.

**Non-goals.** No feature implementation.

**Exit gate.** A reviewer can answer, without reading code:

1. Who owns the roster?
2. Who owns the paper form?
3. Who owns the key?
4. What is a question's stable identity?
5. How does a physical answer become a logical answer?
6. How does an old recruitment project migrate without changing marks?

---

### Phase 2 — ResultGroup / PaperForm domain + migration

**Goal.** Separate result population from physical paper form without changing
existing recruitment behavior.

**Scope.**

- Domain objects and persistence.
- Migration/backfill of current `project_set`.
- Existing recruitment set maps to one result group + one paper form.
- Canonical form identity and visible/physical mark.
- Adapters so existing pages can continue working while later phases migrate
  service-by-service.
- No classroom combined result yet.

**Tests.**

- Schema upgrade from released `0.1.1-alpha.0`.
- One-set and multi-set recruitment projects produce identical effective model.
- Stable IDs survive rename/reorder.
- No scan result is reassigned by migration.

---

### Phase 3 — Shared roster, attendance and cross-form reconciliation

**Goal.** A result group may own one roster shared by several paper forms.

**Scope.**

- Roster association moves to/result-scopes through `ResultGroup`.
- Reconciliation counts candidates once per result group.
- A student's paper form is not part of candidate identity.
- Duplicate handling is result-group-wide.
- Missing/absent logic operates on the shared roster.
- Existing recruitment 1:1 behavior remains unchanged.
- Optional expected-form assignment is deferred unless trivial after core work.

**Acceptance scenario.**

```text
200 students
Form A = 97 effective scripts
Form B = 96 effective scripts
7 missing/absent
```

must reconcile as 193 received + 7 missing/absent, not two independent
attendance populations.

---

### Phase 4 — Combined scoring, Results, Reports and recruitment regression

**Goal.** Form determines response interpretation; result group determines
combined result scope.

**Scope.**

- One combined classroom result table.
- Recruitment still produces one independent result per old set/result group.
- Ranking policy remains available for recruitment.
- Classroom UI wording uses Result / Gradebook rather than Merit List where
  appropriate.
- Reports may include paper form as a column without splitting the cohort.
- Existing Results Dashboard summary statistics work over the combined scored
  cohort.
- Question-level analytics remain per-form until Phase 5 mapping exists.

**Golden regression.** Existing recruitment fixture(s) must produce identical
scores, rank order and report cell values to the `0.1.1-alpha.0` baseline.

---

### Phase 5 — LogicalItem + canonical option mapping

**Goal.** Introduce stable question identity independent of form position.

**Scope.**

- `LogicalItem`.
- Choice identity.
- `form_item` mapping.
- Option permutation mapping.
- Conversion:
  `physical response → logical response`.
- Manual/importable mapping path for assessments whose papers were authored
  outside OMRFlow.
- No full question bank GUI yet.

**Acceptance.**

Same 30 logical items printed in different orders on Forms A/B must reconstruct
one identical 30-item logical response space.

Option shuffling must preserve the correct logical choice and distractor
identity.

---

### Phase 6 — Outcome/topic/Bloom metadata + canonical analytics

**Goal.** Add educational metadata without claiming it as recognition novelty.

**Scope.**

- Course Outcome definitions.
- Topic/subtopic.
- Optional Bloom/cognitive level.
- Optional instructor-authored distractor tags.
- LogicalItem → Outcome mapping, optionally weighted.
- Dashboard aggregates item statistics across forms through canonical mapping.
- Topic and outcome attainment views.
- Form-effect comparison for the same logical items.
- Exportable structured analytics.

**Rules.**

- Outcome metadata belongs to LogicalItem, never duplicated per form.
- Distractor tags are instructor-authored hypotheses; the UI must not state that
  a wrong response proves a misconception.
- Overall item statistics are shown only when canonical mapping exists.

---

### Phase 7 — LaTeX compiler service + safe preview prototype

**Goal.** Establish a small, testable LaTeX compilation boundary before
building an editor.

**Scope.**

- Compiler discovery/configuration.
- Support one documented initial engine (prefer LuaLaTeX if consistent with
  OMRFlow packaging needs; final decision in Phase 1 ADR).
- Controlled temporary build workspace.
- Source + local assets → PDF.
- Timeout/cancel.
- stdout/stderr/log capture.
- structured compile diagnostics.
- deterministic build inputs.
- headless service API.
- minimal developer preview harness.

**Non-goals.**

- No rich question-bank GUI.
- No form generator.
- No TeX distribution bundled unless separately approved.

**Tests.**

- success;
- syntax failure;
- missing compiler;
- missing asset;
- timeout;
- Unicode/math;
- Windows paths with spaces;
- cleanup after failure;
- repeated compile does not leak processes/files.

---

### Phase 8 — Integrated LaTeX item editor

**Goal.** Author one LogicalItem comfortably inside OMRFlow.

**Scope.**

- split editor/preview interface;
- metadata pane;
- stem source editor;
- answer-choice editor;
- solution/explanation source;
- figure/asset attachment;
- compile/refresh;
- stale-preview indicator;
- diagnostics panel;
- safe autosave/draft recovery;
- keyboard shortcuts appropriate for a text editor;
- preview zoom independent of application UI zoom where appropriate.

**Non-goals.**

- no bank-wide generation;
- no blueprinting;
- no attempt to reproduce a complete TeX IDE.

**GUI acceptance.**

Test at 1366×768 and 175% Windows scaling as well as the project's smaller
supported test size.

---

### Phase 9 — Question-bank repository + browser/search/tagging

**Goal.** Manage many independently authored logical items.

**Scope.**

- create/duplicate/archive items;
- stable item codes;
- bank browser;
- filters: topic, outcome, Bloom, tag, status;
- full-text search where practical;
- asset ownership/reference rules;
- validation status: draft / valid / compile error;
- deterministic export/import of OMRFlow-native bank data if chosen by ADR;
- revision/fingerprint support required by generation manifests.

**Non-goals.**

- no AMC-TXT importer;
- no AI generation;
- no automatic rewriting.

---

### Phase 10 — Assessment blueprint model + validation

**Goal.** Define what an assessment should contain before generating physical
forms.

**Scope.**

Blueprint constraints may include:

- total item count;
- marks;
- required/allowed items;
- per-topic min/max/exact counts;
- per-CO min/max/exact counts;
- per-Bloom min/max/exact counts;
- tag include/exclude rules;
- form count;
- question-order shuffle policy;
- option-shuffle policy;
- random seed;
- item reuse policy.

**Validation.**

The blueprint must explain why generation is impossible, rather than repeatedly
trying random selections.

For `shuffle-only` forms, all forms select the same logical items.

---

### Phase 11 — Deterministic shuffle-only form generator + manifest

**Goal.** Generate equivalent physical forms from the same logical items.

**Scope.**

- Forms A/B/... with stable identities.
- Deterministic question permutation from seed.
- Optional deterministic option permutation.
- Generation manifest.
- Derived physical answer key for each form.
- Re-run with same bank revision + blueprint + seed → identical mapping.
- Changes to bank/blueprint mark earlier generation artifacts stale rather than
  mutating history.

**Primary research use.**

This is the required generation mode for the first OMRFlow classroom study.

---

### Phase 12 — Printable LaTeX/PDF exam renderer + visible form codes

**Goal.** Produce professional printable question-paper PDFs.

**Scope.**

- LaTeX template for exam metadata/header/instructions.
- Render each generated form.
- Prominent visible `SET A`, `SET B`, etc.
- Repeat form code in page header/footer where feasible.
- Candidate instruction to fill the same code on the OMR answer sheet.
- Page numbering.
- embedded question figures/assets.
- configurable institution/course/test title.
- generated PDF plus retained `.tex`/manifest where appropriate.
- print/export action.

**Important.**

The PDF is an output artifact. The generation manifest, not the PDF, is the
machine-readable authority for scoring.

---

### Phase 13 — Form-derived answer keys + end-to-end scan/scoring integration

**Goal.** A generated exam can flow directly into the existing OMR pipeline.

**Scope.**

```text
Question Bank
 → Blueprint
 → Generated Forms + Manifest
 → Printed papers
 → candidates fill visible set/form code on OMR sheet
 → Scan
 → PaperForm resolution
 → physical answers
 → logical-answer mapping
 → scoring
 → combined result
 → item/topic/CO analytics
```

- Answer Key stage can display/import the generator-derived key.
- Generated key retains provenance to manifest/bank revision.
- Manual verified-key workflow remains supported for externally authored papers.
- A mismatch/unresolved form code blocks scoring against an arbitrary form.
- Write-in form-code region remains available as human evidence; no handwriting
  OCR is required.

**End-to-end test.**

Synthetic cohort with Forms A/B, shuffled question and option order, scanned
through the ordinary pipeline, must reproduce the generator's canonical
ground truth exactly.

---

### Phase 14 — Blueprint-sampled question selection (optional Alpha scope)

**Goal.** Select different items from the bank while satisfying blueprint
constraints.

**Scope only after shuffle-only generation is qualified.**

- constrained item selection;
- reproducible selection from seed;
- explicit generation failure with unsatisfied constraints;
- item reuse rules;
- no claim that independently sampled forms are automatically psychometrically
  equivalent.

**Release rule.**

If this phase threatens the stability/schedule of `0.1.2-alpha.0`, defer it to
`0.1.2-alpha.1` or later. Shuffle-only form generation is sufficient for the
initial class-test study.

---

### Phase 15 — Publication/research instrumentation + de-identified export

**Goal.** Ensure the first real classroom deployment records the data required
for rigorous evaluation.

**Scope.**

Persist/export, where available:

- software version/commit;
- template revision;
- recognition-policy fingerprint;
- scan/source/file hash;
- image dimensions/mode;
- registration/quality metrics;
- per-option bubble measurements;
- top/second score and margin;
- machine response/status;
- machine confidence/uncertainty evidence;
- verification/review decision;
- operator-active review timing;
- form identity;
- physical question/option;
- logical item/option;
- scoring revision;
- key/manifest revision;
- topic/CO metadata revision.

Add a de-identified research export with a data dictionary.

**Privacy.**

Research export must support pseudonymous candidate identifiers and must not
require student names.

---

### Phase 16 — Qualification, class-test readiness and Alpha release gate

**Goal.** Prove the generalized architecture works before a research classroom
deployment.

**Required qualification.**

1. Full `pytest`, `ruff`, `mypy`.
2. Recruitment golden-regression suite.
3. Upgrade from released `0.1.1-alpha.0`.
4. One shared-roster classroom fixture with ≥200 candidates.
5. At least two shuffle-only forms.
6. Question-order permutation.
7. Option permutation.
8. Form-code recognition and unresolved-form blocking.
9. Combined results equal canonical ground truth.
10. Logical-item analytics equal independently computed ground truth.
11. CO/topic aggregation equals independently computed ground truth.
12. Generated LaTeX compiles on the supported Windows development/runtime
    configuration.
13. PDF generation is deterministic in mapping/content inputs; byte identity is
    not required if the TeX/PDF toolchain injects timestamps/metadata.
14. Crash/restart semantics from `0.1.1` remain intact.
15. Existing recruitment projects remain operational.
16. Packaged-build smoke test for authoring/preview/generation.
17. Operator validation on a small dry run before using the software for a
    real 200-student class test.

The real 1–2 class tests are **publication validation after the software passes
this release gate**, not a substitute for the release gate.

---

## 10. Suggested first classroom-study configuration

For the first publication-oriented deployment:

- one ResultGroup;
- ~200 students;
- one shared roster;
- two paper forms, A/B;
- same logical items on both forms;
- randomized question order;
- optionally randomized option order;
- visible form code on every question-paper page;
- students fill the corresponding form code in the existing OMR field;
- logical-item mapping;
- topic and Course Outcome mapping;
- no blueprint-sampled different questions in the first study unless needed.

This design minimizes psychometric confounding while exercising the generalized
architecture.

---

## 11. Publication-readiness features that should influence implementation

The software should make it possible to report separately:

- answer-level recognition accuracy;
- exact-sheet accuracy;
- Student ID accuracy;
- paper-form accuracy;
- silent recognition error;
- verification/review rate;
- error interception rate;
- straight-through processing rate;
- operator-active review time;
- scan-quality warnings/rescans;
- form-level score differences;
- canonical item difficulty/discrimination;
- distractor distributions;
- topic performance;
- Course Outcome performance.

Do not claim CO mapping, item difficulty, KR-20 or question randomization as
novel individually. They support the broader contribution: trustworthy,
provenance-preserving paper assessment that reconstructs canonical learning
evidence across physical exam forms.

---

## 12. Priority classification

| Item | Priority |
|---|---|
| Preserve `0.1.1` ScanSession / crash-safe architecture | **P0** |
| Recruitment backward compatibility | **P0** |
| ResultGroup / PaperForm separation | **P0** |
| Shared roster across classroom forms | **P0** |
| Result-group-wide duplicate/reconciliation semantics | **P0** |
| Combined classroom scoring/results | **P0** |
| LogicalItem identity | **P0** |
| Logical option/permutation mapping | **P0** |
| Topic/CO metadata | **P0** |
| Cross-form canonical analytics | **P0** |
| LaTeX compile service | **P0** |
| Integrated item editor + preview | **P0** |
| Question-bank browser | **P0** |
| Assessment blueprint | **P0** |
| Deterministic shuffle-only form generation | **P0** |
| Generation manifest | **P0** |
| Printable PDF with visible form code | **P0** |
| Form-derived answer keys | **P0** |
| Research-data instrumentation before first class test | **P0** |
| De-identified research export | P1 |
| Optional expected-form assignment per student | P1 |
| Blueprint-sampled different questions | P1 / deferrable |
| Isomorphic item-family model across CT1/CT2 | P1 / possibly `alpha.1` |
| Automatic TeX distribution bundling | P2 |
| AMC-TXT import | Deferred / not required |
| AI/LLM question generation | Deferred |
| Psychometric equating/IRT | Deferred |
| LMS integration | Deferred |
| Semester/course-management container | Deferred |

---

## 13. Out of scope for `0.1.2-alpha.0`

Unless explicitly promoted by a later roadmap revision:

- changing the core bubble-recognition algorithm merely for this release;
- deep-learning recognition;
- LLM question generation;
- AMC source-code reuse;
- AMC-TXT compatibility;
- online examination delivery;
- student portal;
- LMS integration;
- automated psychometric equivalence claims for sampled forms;
- IRT/adaptive testing;
- multi-project semester gradebook;
- handwriting OCR for the written form code;
- several OMRFlow instances concurrently editing the same project;
- cloud/database server conversion.

---

## 14. Version and branch rules

- Do not change the application version while this roadmap is only being
  reviewed.
- `0.1.2-alpha.0` implementation begins only from a released/qualified
  `0.1.1-alpha.0` baseline.
- First implementation commit:
  `chore: begin the 0.1.2-alpha.0 development line`.
- Use one feature branch per revised phase.
- Do not mix unrelated phases in one Claude Code session.
- Every phase ends with:
  - tests for that phase;
  - full relevant regression suite;
  - `ruff`;
  - `mypy`;
  - README development/testing status update;
  - CHANGELOG `[Unreleased]` update;
  - roadmap status update;
  - phase handoff document;
  - clean commit before beginning the next phase.
- Migrations are numbered only when merge order is known; merged migrations are
  never renumbered.

---

## 15. Claude Code scope rule

Each Claude prompt for `0.1.2-alpha.0` must:

1. cover **one revised phase only**;
2. begin by reading this roadmap plus the previous phase handoff;
3. inspect existing implementation before proposing replacements;
4. preserve recruitment behavior unless that phase explicitly changes it;
5. state explicit non-goals;
6. update tests and documentation in the same phase;
7. run targeted tests before the full suite;
8. not begin the next phase automatically;
9. produce a detailed handoff documenting:
   - files changed;
   - migrations;
   - invariants established;
   - tests run/results;
   - unresolved limitations;
   - operator validation status;
   - exact next-phase dependencies.

The question-bank work must **not** be collapsed into a single prompt such as
"build a LaTeX question bank and form generator."

---

## 16. Documentation rule for every phase

Each implementation phase updates at least:

- `development/releases/0.1.2-alpha.0/ROADMAP.md`;
- its own `PHASE_<N>_HANDOFF.md`;
- `development/CURRENT_STATE.md`;
- `README.md` Development status and Testing status;
- `CHANGELOG.md` `[Unreleased]`;
- `docs/DATA_MODEL.md` for schema changes;
- relevant user/developer documentation;
- architecture decision records for new irreversible design choices.

A future `ACCEPTANCE_CRITERIA.md` and `ARCHITECTURE_NOTES.md` should be created
during Phase 1 before production implementation begins.

---

## 17. Relationship to `0.1.1-alpha.0`

`0.1.1-alpha.0` remains the operational-foundation release:

```text
Project
 → ScanSession
 → finite ScanBatch
 → crash-safe processing
 → Resolve
 → reconciliation
 → scoring/reporting
```

`0.1.2-alpha.0` must **extend that foundation rather than reopen it**.

Its main architectural addition is:

```text
Who is evaluated together?     → ResultGroup
Which paper did they receive?  → PaperForm
What question was it really?   → LogicalItem
How was it printed?             → FormItem / option permutation
What did it assess?             → topic / Course Outcome / metadata
How was the paper authored?     → native LaTeX question bank
How was the form produced?      → deterministic blueprint + manifest
```

That separation is the release's core design principle.
