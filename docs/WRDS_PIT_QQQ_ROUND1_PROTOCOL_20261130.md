# WRDS LINKTYPE answer, PIT model-year experiment and QQQ validation: round-1 protocol (2026-11-30)

This note records rules and code only. Vendor rows, the support correspondence, filing text, X posts, labels and every
real count stay in private storage.

## 1. CCM LINKTYPE: record-scoped effective code

- Source: a vendor support answer about specific CCM link records that carry a legacy LINKTYPE code.
- Code: `scripts/m5_ccm_linktype_effective.py` (`ccm-linktype-effective-v1`).
- Every row keeps `linktype_raw` and gains `linktype_effective`, `linktype_reason` and `linktype_source_ref`.
- A private override file names each record by its stable link fields: GVKEY, LIID, LINKPRIM, LINKDT and LINKENDDT.
  - On the snapshot the answer was about, the source row ordinal must match too.
  - If an override does not match exactly one row, it is reported as unresolved and not applied.
- A later snapshot whose raw code already equals the target is marked `VENDOR_FIXED_IN_SNAPSHOT`.
- A legacy code that no override names stays unchanged and is reported.
- The derivation is idempotent.
- There is no global replacement of the legacy code.
- LINKPRIM, LINKENDDT, historical CIK, the primary security and the return protocol are separate evidence questions.
- Synthetic tests: `tests/test_m5_ccm_linktype_effective.py`.

## 2. PIT SEC paired experiment

- The protocol was frozen before any fetch or inference: `configs/pit_sec_2020_protocol.json`.
  - It fixes the as-of time, the filing rule (EDGAR acceptance time) and the MD&A rule.
  - It pins the two base-model revisions and weight hashes, and fixes the 2 × 2 design (model year × 128/123 tokens).
  - It fixes the pooling, the smoke checks and the neighbour metrics.
- Code:
  - `scripts/pit_sec_sample_2020.py`: sample and MD&A.
  - `scripts/pit_sec_embed.py`: boundaries, smoke test and cells.
  - `scripts/pit_sec_neighbors.py`: rankings and comparisons.
  - `scripts/run_pit_sec_cells.ps1`: one resumable command.
- The two model years differ in both training steps and corpus months. The experiment identifies model-version
  sensitivity, not a pure knowledge cutoff.
- Five companies validate the method only. Results are descriptive.
- Synthetic tests: `tests/test_pit_sec_sample_2020.py` and `tests/test_pit_sec_neighbors.py`.
  - The smoke test also runs on a 2-layer random-weight model built from the pinned architecture code.

## 3. QQQ bearish measurement

- First blind pack:
  - Rows with reviewer feedback are development diagnostics.
  - The remaining rows were shown in the same workbook and have no independent label, so they are not treated as
    unseen.
- Second blind holdout: `scripts/qqq_x_10y/holdout2.py` (`qqq-x-10y-s1-holdout2-v1`).
  - It is drawn before any model label or return is read.
  - It uses the same strata as the first pack.
  - It excludes first-pack authors and templates, and takes at most one post per author and per template.
  - Inclusion probability is recorded per stratum.
  - Two blank, independent reviewer sheets.
- Weekly pairing:
  - A frozen rule picks complete 2020 weeks per market phase: the week with the most authors and the week with the
    fewest.
  - Every eligible post of a picked week is paired across models.
  - Week coverage, missing labels and zero valid authors are flagged separately.
- PIT-4B-FT comparison:
  - For posts from 2020: FT-201912 (latest before posting) and FT-202412 (later), with the production Qwen labels as
    the reference.
  - The FT data is the "timeless" split, with time-specific rows removed by an LLM classifier. That filtering is
    model-based, the source data were built later, and the same FT data are used for every checkpoint.
  - For a model-run filing, a 2025–26 post is outside the 2024-12 checkpoint's data. It is never a "the model saw the
    future" case.
- English checkpoint results describe English only.
- Chinese and Japanese posts need target identification and independent original-text review first.
