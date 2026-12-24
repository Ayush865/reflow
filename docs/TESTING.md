# Testing

Reflow has four test layers. Each one runs a different part of the system, and each has a make
target. The acceptance list these tests answer to is section 14 of
[REVISED_PRODUCT_DIRECTION.md](../REVISED_PRODUCT_DIRECTION.md#14-test-strategy-and-acceptance-criteria).

| Layer | Location | Needs Docker | Make target | What it proves |
|---|---|---|---|---|
| Unit | `backend/tests/unit/` | No | `make test` | Pure logic: rules, planner, optimizer, keys and index validity, registry, run states, document shape. |
| Integration | `backend/tests/integration/` | Yes | `make test-integration` | Real Postgres, Nessie, MinIO and Spark in the worker image: catalog semantics, index builds, oracle, queue, run lifecycle, faults. |
| End-to-end | `backend/tests/e2e/` | Yes | `make e2e` | The demo scenarios through the public HTTP API against a running stack. |
| Frontend | `frontend/tests/` | Node image only | `make test-frontend` | UI components and form logic, with Vitest. |

`make check` runs lint, type checks, unit tests and frontend tests. It needs no running stack, but the
frontend part runs in a Node 24 container.

## Running each layer

**Unit.** `make test` runs `cd backend && uv run pytest tests/unit`. It needs `uv` and the backend
environment. It does not need a stack.

**Integration.** `make test-integration` runs `scripts/test-stack.sh integration`. The script builds the
`tests` service and the `migrate` service from `docker-compose.yml` and `docker-compose.test.yml`. It
then runs `pytest -q tests/integration` inside the worker image, against a throwaway project named
`reflow-test` with its own ports and volumes. Its containers are removed afterwards. Set `KEEP_STACK=1`
to keep them. On failure the script prints the last 80 log lines of `api`, `worker` and `nessie`.

**End-to-end.** `make e2e` runs `scripts/test-stack.sh e2e`. It starts `api` and `worker` in the same
throwaway project, waits for health, and runs `REFLOW_E2E_API=http://127.0.0.1:8490 uv run pytest -q
tests/e2e` from the host. These tests call the API and CLI behaviour through HTTP. They use the same
endpoints as the UI.

**Frontend.** `make test-frontend` runs `npm test` for `frontend/` in a Node 24 container.

Other targets: `make lint` (ruff and eslint), `make typecheck` (mypy and TypeScript).

## Test names by layer

Unit tests in `backend/tests/unit/`:

- `test_impact_rules.py`: rule arithmetic, windows, buckets, unknown rules, chunking.
- `test_planner.py`: join-aware planning, propagation, logic scope, limits, explanation inputs.
- `test_optimizer.py`: strategy choice, validity, margin, history, determinism.
- `test_keys_and_index.py`: key normalization and index validity conditions.
- `test_registry.py`: manifest loading, cycles, duplicates, contract rules.
- `test_document.py`: plan document round-trip, tasks, explanations.
- `test_states.py`: run transitions.
- `test_api_guard.py`: other websites cannot use the API.

Integration tests in `backend/tests/integration/`:

- `test_catalog_semantics.py`: branch isolation, assign versus merge, static overwrite.
- `test_generator.py`: the demo data is deterministic.
- `test_index.py`: index build, lookup, staleness, incremental refresh.
- `test_oracle.py`: multiset comparison.
- `test_queue.py`: leases, fencing, retries, audit trigger.
- `test_runs.py`: runs end to end, faults, stray writes, publish races, interrupted publishes, cancel, retry.

End-to-end tests in `backend/tests/e2e/test_scenarios.py`: scenarios a, b, c, the sabotaged runs, the stale
plan, the killed worker, the stale index, and request validation.

Frontend tests in `frontend/tests/`: `form.test.ts`, `decimal.test.ts`, `planview.test.tsx`,
`publish.test.tsx`, `rowchanges.test.tsx`, `strip.test.tsx`.

## Section 14 coverage

Each bullet of section 14 of `REVISED_PRODUCT_DIRECTION.md`, with the test that covers it. Test names
were checked with `grep` against the files. "Not covered" means no automated test asserts the bullet.
"Partly" means a test covers some of it, and the note says what is missing.

### 14.1 Unit tests: impact contracts

| Bullet | Covered by | Note |
|---|---|---|
| `SAME_PARTITION` maps exact dates | `unit/test_impact_rules.py::test_same_partition_maps_to_itself` | |
| `ROLLING_WINDOW` maps a changed date to output dates, inclusive conventions | `unit/test_impact_rules.py::test_trailing_30_day_window_affects_exactly_30_forward_dates`, `::test_lookahead_affects_earlier_outputs` | Only inclusive bounds exist in the code. |
| `CALENDAR_BUCKET` handles month and year boundaries and leap years | `unit/test_impact_rules.py::test_calendar_bucket_selects_only_containing_months`, `::test_month_output_reads_every_day_of_a_leap_february` | Includes 31 December to 1 January and 29 February. |
| `GLOBAL_DEPENDENCY` expands as configured | `unit/test_impact_rules.py::test_all_partitions_selects_every_known_output_without_a_warning` | |
| Unknown rules conservatively expand | `unit/test_impact_rules.py::test_unknown_selects_every_known_output_and_warns` | |
| Multi-hop propagation reaches a fixed point and keeps provenance | `unit/test_planner.py::test_windows_compose_and_the_result_is_a_fixed_point`, `::test_diamond_paths_union_and_both_explanations_survive` | |
| Cycles are rejected | `unit/test_registry.py::test_cycles_are_named` | |
| Expansion safety limits fall back, not truncate | `unit/test_planner.py::test_exceeding_the_limit_becomes_a_full_refresh_not_a_truncation` | |

### 14.2 Unit and integration: join-aware analysis

| Bullet | Covered by | Note |
|---|---|---|
| One changed key maps to exactly the fact partitions where it appears | `unit/test_planner.py::test_customer_correction_selects_only_dates_holding_that_customer` | |
| Multiple keys union without duplicates | `unit/test_planner.py::test_multiple_keys_union_without_duplicates` | |
| Absent keys produce an empty set with an explanation | `unit/test_planner.py::test_absent_key_with_a_valid_index_means_no_work_and_says_why` | |
| Three order dates select three complete date partitions | `unit/test_planner.py::test_selected_partitions_are_complete_and_the_whole_dimension_is_read`; `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| Impact propagates through rolling and monthly contracts | `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` (writes 49 and 1 partitions) | |
| Null keys and type mismatches | `unit/test_keys_and_index.py::test_nulls_and_type_mismatches_are_rejected` | |
| Composite keys do not collide | `unit/test_keys_and_index.py::test_composite_keys_cannot_collide` | |
| Stale index rejected, conservative expansion | `unit/test_planner.py::test_stale_index_plan_is_a_superset_of_the_valid_one`; `integration/test_index.py::test_stale_index_falls_back_and_a_rebuild_narrows_again`; `e2e/test_scenarios.py::test_stale_index_is_conservative_until_rebuilt` | |
| Partition spec change invalidates the index | `unit/test_keys_and_index.py::test_every_unsafe_condition_disqualifies_the_index` | Partly. Invalidation is tested. A rebuild after a spec change is not. |
| Index build failure never marks the index complete | `integration/test_index.py::test_an_index_that_misses_rows_never_becomes_complete` | |

### 14.3 Cost optimizer tests

| Bullet | Covered by | Note |
|---|---|---|
| Selective wins when valid and cheaper | `unit/test_optimizer.py::test_selective_wins_when_partitions_are_large` | |
| Full table wins when the selective cost is higher | `unit/test_optimizer.py::test_full_table_wins_when_scattered_partitions_span_the_table` | The test uses scattered partitions across the table. |
| Invalid strategies are excluded whatever the cost | `unit/test_optimizer.py::test_invalid_strategies_lose_however_cheap` | |
| Low-confidence estimates are labelled | `unit/test_document.py::test_estimate_without_known_sizes_is_low_confidence`, `::test_estimates_are_trusted_only_after_several_measured_runs` | |
| Deterministic for the same inputs | `unit/test_optimizer.py::test_decision_is_deterministic` | |
| Estimate-versus-actual measurements are persisted | `integration/test_runs.py::test_run_records_what_really_changed_and_what_it_really_cost` | |

### 14.4 Correctness oracle tests

| Bullet | Covered by | Note |
|---|---|---|
| Selective output matches the full reference, customer correction | `integration/test_runs.py::test_source_correction_end_to_end`; `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| Selective output matches the reference, rolling-window correction | `e2e/test_scenarios.py::test_b_partition_correction_separates_reads_from_writes` | Asserts the plan and write ranges. The reference result is checked through the run's certification. |
| Duplicates and nulls compare with multiplicity | `integration/test_oracle.py::test_differences_are_counted` (`null-vs-zero`, `duplicate-lost`, `duplicate-added`) | |
| Deliberately omitted affected partition fails | `integration/test_runs.py::test_injected_fault_fails_certification_and_cannot_be_published` (`omit_partition`); `e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked` | |
| Deliberately dropped row fails | `integration/test_runs.py::test_injected_fault_fails_certification_and_cannot_be_published` (`drop_row`); `e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked` | |
| Changed untouched partition fails unless expected | `integration/test_runs.py::test_a_stray_write_to_an_untouched_partition_fails_certification` | |
| Validation failure blocks publish | `integration/test_runs.py::test_injected_fault_fails_certification_and_cannot_be_published`, `e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked` | |

### 14.5 End-to-end acceptance criteria

| Step | Covered by | Note |
|---|---|---|
| 1. Start the whole stack with one documented command | Checked by hand | `make e2e` starts the same Compose services in a throwaway stack. `make up` on empty volumes and without `.env` was run by hand on 2026-12-24. |
| 2. Generate deterministic synthetic data | `integration/test_generator.py::test_same_seed_gives_the_same_data_and_another_seed_does_not` | |
| 3. Materialize the demo Iceberg tables | `e2e/test_scenarios.py`: the autouse `seed` fixture calls `/demo/seed` with 5,000 orders and 300 customers, not the demo defaults | |
| 4. Build and inspect a real key index | `integration/test_index.py::test_index_matches_a_direct_scan_of_the_table` | |
| 5. Run the customer-region correction demo | `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| 6. Planner selects only the correct fact and date partitions | `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| 7. Complete output partitions selected for rewrite | `unit/test_planner.py::test_selected_partitions_are_complete_and_the_whole_dimension_is_read` | |
| 8. Inspect rolling-window downstream propagation | `e2e/test_scenarios.py::test_b_partition_correction_separates_reads_from_writes` | |
| 9. Compare selective, range and full-table estimates | `unit/test_optimizer.py`, `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| 10. Execute the candidate on an isolated reference | `integration/test_catalog_semantics.py::test_candidate_writes_are_invisible_until_published` | |
| 11. See exact oracle results | `integration/test_oracle.py`; `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` | |
| 12. Publish only after validations pass | `e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked`; `integration/test_runs.py::test_publish_is_refused_after_an_unrelated_production_commit` | The second covers stale publish. The first covers failed certification. |
| 13. Inspect and download the certificate | `e2e/test_scenarios.py::test_a_customer_correction_is_narrow_certified_and_published` (JSON, Markdown, and `attachment` header) | |
| 14. Stale-index negative demo, conservative fallback | `e2e/test_scenarios.py::test_stale_index_is_conservative_until_rebuilt` | |
| 15. Fault-injection run, publication blocked | `e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked` | |

Other tests with no section-14 bullet of their own: the killed-worker test
`e2e/test_scenarios.py::test_killed_worker_is_replaced_and_the_run_still_certifies`, the queue tests in
`integration/test_queue.py`, and the frontend tests.

## Known gaps

- No test checks the one-command start, the generator's determinism, or the persisted measurements.
- The API endpoint for strategies is not exercised by an automated test.
- The `low` confidence label is not asserted.
- The integration tests run with `REFLOW_LOG_LEVEL=WARNING` (`docker-compose.test.yml`), so log output is not checked.

## Related

- [DEMO_WALKTHROUGH.md](DEMO_WALKTHROUGH.md): the same scenarios by hand.
- [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md): what the run tests describe.
