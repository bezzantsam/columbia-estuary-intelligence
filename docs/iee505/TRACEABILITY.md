# Traceability matrix — requirement → design element → test

IEE 505 deliverable 8. Written 2026-12-22 on branch `feature/iee505-information-system`.
Requirement IDs and acceptance criteria are those of `docs/iee505/REQUIREMENTS.md` (§4, §5, §7).
Test results are in `docs/iee505/TEST_RESULTS.md`; the per-criterion verdicts are in
`docs/iee505/VALIDATION_CHECKLIST.md`.

How to read it:

- **Design element** — the table, view, function or module that carries the requirement, with its file.
- **Tests** — pytest node ids. Each one cited here exists; `tests/pg/test_repo_hygiene.py` checks that
  on every run (AC-29). A parametrized test is cited once, without its case id.
- **Status** — `Covered`: at least one automated test exercises the requirement directly.
  `Partial`: automated tests exist but leave a stated part unchecked. `Manual`: decided by a
  documented manual check, listed in the checklist.

What the tests run on, so no row is read as more than it is:

- The database tests run on PostgreSQL 17.12 on the development machine. Nothing has been run on a
  hosted Supabase project; no other PostgreSQL version was available.
- Observation ingest is tested offline with recorded NOAA CO-OPS and USGS responses
  (`tests/ingest/fixtures`). Live ingest into PostgreSQL was run by hand once, on 2026-12-26 (note 1).
- The scene records in `results/first_scenes/` are real Sentinel-2 L2A records. Their features are
  unvalidated reflectance proxies and manual review is pending on every one. The PlanetScope path
  has only ever run on synthetic data; no real PlanetScope scene exists. The tests check that values
  are stored and returned as recorded, never what the values mean.
- The read-layer tests (`test_query.py`, `test_api_contract.py`, `test_validate.py`) run on the
  synthetic seed, `db/seeds/synthetic_seed.sql`.

## 1. Functional requirements

| ID | Requirement (short) | Design element | Tests | AC | Status |
|---|---|---|---|---|---|
| FR-01 | Schema `cei` with separate tables for sources, stations, variables, runs, raw files, observations, scenes, features, conditions | `cei.source`, `cei.station`, `cei.variable`, `cei.ingest_run`, `cei.raw_file`, `cei.observation` in `db/migrations/0001_core_ingest.sql`; `cei.scene`, `cei.scene_feature`, `cei.scene_condition` and supporting tables in `db/migrations/0003_scenes.sql` | `tests/pg/test_schema_constraints.py::test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once` | AC-01 | Covered |
| FR-02 | Observation uniqueness on the six-part key of the SQLite store | Primary key `observation_pkey` on `cei.observation` (`db/migrations/0001_core_ingest.sql`) | `tests/pg/test_schema_constraints.py::test_observation_primary_key_is_the_six_part_key_of_the_sqlite_store`, `tests/pg/test_schema_constraints.py::test_second_write_to_an_observation_key_needs_an_upsert_and_leaves_one_row`, `tests/pg/test_store.py::test_latest_write_wins_including_a_later_null` | AC-03 | Covered |
| FR-03 | Value in canonical unit with unit, original value and unit, quality flag; value nullable | Columns `value`, `unit`, `original_value`, `original_unit`, `quality_flag` of `cei.observation`; `observation_variable_unit_fk`; `PgStore.upsert_observations` in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_store.py::test_rows_carry_units_original_values_run_and_raw_hash`, `tests/pg/test_seed_and_end_to_end.py::test_a_blank_provider_value_is_stored_as_null_with_its_original_text`, `tests/pg/test_schema_constraints.py::test_identifying_columns_are_not_null` | AC-05 | Covered |
| FR-04 | Scene unique on provider and provider scene ID; provider from a controlled list | `scene_provider_scene_uq`, `scene_provider_check` on `cei.scene` (`db/migrations/0003_scenes.sql`) | `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint`, `tests/pg/test_scene_loader.py::test_planet_dry_run_record_loads_as_synthetic` | AC-04 | Covered |
| FR-05 | Scene stores UTC acquisition time, platform, cloud cover as fraction with original, record mode, usability, failed checks, manual review status | `cei.scene`, `cei.scene_check` (`db/migrations/0003_scenes.sql`); `parse_scene_record`, `review_scene` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_scene_metadata_and_features_equal_the_json`, `tests/pg/test_api_contract.py::test_scene_list_contract`, `tests/pg/test_scene_review.py::test_loading_the_same_record_again_keeps_the_review` | AC-06, AC-15 | Covered |
| FR-06 | Features in their own table with the quality-mask pixel counts | `cei.scene_feature` (`db/migrations/0003_scenes.sql`; limits of two medians in `db/migrations/0009_sentinel_medians_at_or_below_zero.sql`) | `tests/pg/test_scene_loader.py::test_scene_metadata_and_features_equal_the_json`, `tests/pg/test_query.py::test_get_scene_returns_features_conditions_tide_change_and_checks` | AC-06 | Covered |
| FR-07 | Each condition stores station, time, value, unit, offset, tolerance, matched flag | `cei.scene_condition`, `cei.scene_tide_change` (`db/migrations/0003_scenes.sql`); view `cei.v_scene_conditions` (`db/migrations/0004_views_functions.sql`) | `tests/pg/test_scene_loader.py::test_conditions_equal_the_json_after_the_documented_unit_conversion`, `tests/pg/test_scene_loader.py::test_tide_changes_equal_the_json` | AC-06 | Covered |
| FR-08 | Season derived from the acquisition time by one documented rule | `cei.season_of`, `cei.season_start_year`, `cei.local_date`, generated columns of `cei.scene`, lookup `cei.season` (`db/migrations/0003_scenes.sql`); rule in `docs/iee505/DATA_MODEL.md` §5.5 | `tests/pg/test_schema_constraints.py::test_season_functions_use_the_america_los_angeles_calendar_month`, `tests/pg/test_schema_constraints.py::test_scene_season_columns_are_generated_from_the_acquisition_time`, `tests/pg/test_query.py::test_season_uses_the_local_calendar_date` | AC-14 | Covered |
| FR-09 | Invalid rows rejected by foreign keys, NOT NULL and CHECK constraints | Constraints in `db/migrations/0001_core_ingest.sql` and `db/migrations/0003_scenes.sql`, two of them replaced by `db/migrations/0009_sentinel_medians_at_or_below_zero.sql`, one replaced and others added by `db/migrations/0010_review_time_finite_numbers_and_origins.sql` | `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint`, `tests/pg/test_schema_constraints.py::test_foreign_keys_connect_all_related_tables`, `tests/pg/test_schema_constraints.py::test_null_in_an_identifying_column_is_refused`, `tests/pg/test_schema_constraints.py::test_observation_without_a_station_fails_at_commit_and_stores_nothing` | AC-04 | Covered |
| FR-10 | Ordered SQL migration files, each applied exactly once and recorded | `db/migrations/*.sql`; `cei.schema_migrations`; runner `src/estuary_intelligence/pg/migrate.py` | `tests/pg/test_schema_constraints.py::test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once`, `tests/pg/test_schema_constraints.py::test_applying_the_migrations_again_is_a_no_op`, `tests/pg/test_schema_constraints.py::test_a_changed_applied_migration_file_is_refused`, `tests/pg/test_schema_constraints.py::test_a_failing_new_migration_is_rolled_back_and_not_recorded` | AC-01, AC-02 | Covered |
| FR-11 | PostgreSQL store accepts the existing parsers' records unchanged | `PgStore` in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_store.py::test_fixture_run_stores_the_same_rows_as_the_sqlite_store`, `tests/pg/test_seed_and_end_to_end.py::test_first_load_starts_from_an_empty_database_and_every_step_succeeds` | — | Partial |
| FR-12 | A write to an existing key replaces the row; no second row | `PgStore.upsert_observations` (`ON CONFLICT ... DO UPDATE`) in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_store.py::test_latest_write_wins_including_a_later_null`, `tests/pg/test_store.py::test_second_run_adds_no_rows_and_changes_no_values`, `tests/pg/test_store.py::test_duplicate_keys_inside_one_batch_keep_the_last` | AC-03 | Covered |
| FR-13 | Scene loader reads record files and writes scene, features and conditions | `load_scene_records`, `write_scene` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_real_records_load_as_one_scene_each_with_lineage`, `tests/pg/test_seed_and_end_to_end.py::test_loaded_row_counts_match_what_the_steps_reported` | AC-06 | Covered |
| FR-14 | Loading a record again leaves one scene, one feature set, one condition set | `write_scene` (update in place, child rows replaced) in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_reload_is_idempotent`, `tests/pg/test_scene_loader.py::test_reloading_a_changed_record_replaces_its_rows_without_leftovers` | AC-07 | Covered |
| FR-15 | A malformed record is rejected whole, reported with path and reason, others still load, exit non-zero | `parse_scene_record`, `SceneLoadReport` in `src/estuary_intelligence/pg/scenes.py`; command in `src/estuary_intelligence/pg/cli.py` | `tests/pg/test_scene_loader.py::test_one_malformed_record_is_rejected_whole_and_the_others_load`, `tests/pg/test_scene_loader.py::test_cli_exits_non_zero_when_a_record_is_rejected`, `tests/pg/test_scene_loader.py::test_missing_file_and_second_record_for_the_same_scene_are_rejected` | AC-08 | Covered |
| FR-16 | An unmatched condition is stored with a NULL value; nothing filled or interpolated | `scene_condition_unmatched_is_empty`, `scene_condition_matched_has_value` on `cei.scene_condition`; `_conditions` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_unmatched_wind_is_stored_as_unmatched_null_rows`, `tests/pg/test_scene_loader.py::test_tidally_filtered_discharge_gap_in_the_real_records_is_null`, `tests/pg/test_schema_constraints.py::test_nearest_observation_filters_by_variable_station_and_source_and_never_interpolates` | AC-09 | Covered |
| FR-17 | Synthetic rows carry an explicit marker | Column `data_origin` on `cei.source`, `cei.station`, `cei.ingest_run`, `cei.observation`, `cei.scene`; `scene_synthetic_iff_prefixed`, `scene_dry_run_is_synthetic`, `observation_run_fk`; `db/seeds/synthetic_seed.sql` | `tests/pg/test_seed_and_end_to_end.py::test_every_seed_row_is_labelled_synthetic`, `tests/pg/test_seed_and_end_to_end.py::test_nothing_loaded_from_first_scenes_is_labelled_synthetic`, `tests/pg/test_scene_loader.py::test_planet_dry_run_record_loads_as_synthetic`, `tests/pg/test_store.py::test_data_origin_is_stamped_on_run_station_and_observations` | AC-10 | Covered |
| FR-18 | A failed ingest rolls back its unit of work and records a failed run with the error | `PgStore.start_run`, `PgStore.finish_run` in `src/estuary_intelligence/pg/store.py`; `run_source` in `src/estuary_intelligence/ingest/core.py` | `tests/pg/test_store.py::test_failing_parse_leaves_no_partial_rows_and_a_failed_run`, `tests/pg/test_store.py::test_database_refusal_fails_the_run_and_stores_nothing`, `tests/pg/test_store.py::test_http_error_is_recorded_as_a_failed_run` | AC-11 | Covered |
| FR-19 | Query module returns scenes with conditions, filtered by date range, provider, usability, review status | `list_scenes`, `get_scene` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_date_range_and_provider`, `tests/pg/test_query.py::test_automated_usability_and_manual_review`, `tests/pg/test_query.py::test_provider` | AC-12 | Covered |
| FR-20 | Condition filters (tide direction, water level, discharge, wind, season) combined with AND | `list_scenes` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_falling_tide_and_minimum_filtered_discharge`, `tests/pg/test_query.py::test_filters_combine_with_and`, `tests/pg/test_query.py::test_range_filters_match_only_matched_conditions`, `tests/pg/test_query.py::test_tide_direction`, `tests/pg/test_query.py::test_season_uses_the_local_calendar_date` | AC-13, AC-14 | Covered |
| FR-21 | HTTP API: GET scene list, one scene, health check, as JSON | `create_app` in `src/estuary_intelligence/pg/api.py`; contract in `docs/iee505/API_REFERENCE.md` | `tests/pg/test_api_contract.py::test_endpoint_returns_200_json`, `tests/pg/test_api_contract.py::test_scene_list_contract`, `tests/pg/test_api_contract.py::test_scene_detail_contract`, `tests/pg/test_api_contract.py::test_health_reports_database_and_migrations_without_secrets` | AC-15 | Covered |
| FR-22 | API is read-only; write methods answer 405 | Method check in `create_app` (`src/estuary_intelligence/pg/api.py`); `connect_readonly` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_api_contract.py::test_write_methods_are_405_and_change_nothing`, `tests/pg/test_query.py::test_the_query_connection_cannot_write` | AC-16 | Covered |
| FR-23 | Invalid parameter → 400 naming the parameter; unknown scene → 404 | `QueryParameterError` in `src/estuary_intelligence/pg/query.py`; `_parse_query` in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_api_contract.py::test_invalid_parameter_is_400_naming_the_parameter`, `tests/pg/test_api_contract.py::test_unknown_scene_or_path_is_404`, `tests/pg/test_query.py::test_invalid_arguments_name_the_parameter` | AC-17 | Covered |
| FR-24 | Deterministic order, limit/offset paging with a maximum, total reported | `list_scenes`, `_page`, `MAX_LIMIT` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_api_contract.py::test_pages_do_not_overlap_and_report_the_same_total`, `tests/pg/test_query.py::test_pages_do_not_overlap_cover_everything_and_agree_on_total`, `tests/pg/test_query.py::test_limit_above_the_maximum_is_refused`, `tests/pg/test_seed_and_end_to_end.py::test_api_lists_the_real_scenes_by_default_and_more_with_include_synthetic` | AC-12, AC-18 | Covered |
| FR-25 | Every scene returned carries usability, failed checks, review status, synthetic marker, attribution, caveat | `_scene_payload` in `src/estuary_intelligence/pg/query.py` (the synthetic marker is the field `data_origin`) | `tests/pg/test_query.py::test_every_scene_carries_usability_origin_attribution_caveat_and_units`, `tests/pg/test_api_contract.py::test_scene_list_contract`, `tests/pg/test_seed_and_end_to_end.py::test_api_scenes_carry_review_status_caveat_attribution_and_units` | AC-15 | Covered |
| FR-26 | (Should) station and variable lists; observations for a station, variable and window | `list_stations`, `list_variables`, `list_series`, `list_observations`, `list_runs` in `src/estuary_intelligence/pg/query.py`; routes in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_api_contract.py::test_stations_variables_and_observations`, `tests/pg/test_depth_and_series.py::test_every_observation_says_its_depth_and_null_means_unknown`, `tests/pg/test_depth_and_series.py::test_series_lists_each_dataset_and_depth_of_a_station_and_variable`, `tests/pg/test_query.py::test_observations_for_a_station_variable_and_window`, `tests/pg/test_query.py::test_stations_and_variables` | AC-30 | Covered |
| FR-27 | Validation command reports offending rows per check and exits non-zero on failure | `run_checks`, `run` in `src/estuary_intelligence/pg/validate.py` | `tests/pg/test_validate.py::test_clean_seed_passes_every_check`, `tests/pg/test_validate.py::test_one_broken_row_fails_the_named_check`, `tests/pg/test_validate.py::test_command_exits_non_zero_and_names_the_failed_check`, `tests/pg/test_seed_and_end_to_end.py::test_validation_command_exits_zero_on_the_loaded_database` | AC-20 | Covered |
| FR-28 | Validation compares the database with its input files, count and values | `_record_checks` in `src/estuary_intelligence/pg/validate.py` | `tests/pg/test_validate.py::test_database_equal_to_the_record_passes`, `tests/pg/test_validate.py::test_a_stored_value_that_differs_from_the_record_fails`, `tests/pg/test_validate.py::test_record_file_and_scene_counts_must_agree`, `tests/pg/test_seed_and_end_to_end.py::test_validation_checks_report_no_failure_on_the_loaded_database` | AC-06, AC-20 | Covered |
| FR-29 | A unit is stored with every value and returned next to it | `unit` columns with `observation_variable_unit_fk`, `scene_condition_variable_unit_fk`; `_measure` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_every_scene_carries_usability_origin_attribution_caveat_and_units`, `tests/pg/test_query.py::test_discharge_is_canonical_with_the_original_value_and_unit_beside_it`, `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint` | AC-15 | Covered |
| FR-30 | Every observation references its run and, where supplied, the raw file SHA-256 | `observation.run_id` (`observation_run_fk`), `observation.raw_sha256` (`db/migrations/0001_core_ingest.sql`) | `tests/pg/test_seed_and_end_to_end.py::test_every_observation_resolves_to_its_run`, `tests/pg/test_seed_and_end_to_end.py::test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time`, `tests/pg/test_seed_and_end_to_end.py::test_fixture_raw_file_hash_is_the_hash_of_the_recorded_fixture_file` | AC-21 | Covered |
| FR-31 | Every run records source, mode, window, times, status, counts, error, schema version | `cei.ingest_run` (`db/migrations/0001_core_ingest.sql`); `PgStore.start_run`, `PgStore.finish_run` | `tests/pg/test_store.py::test_start_and_finish_run_record_the_whole_lifecycle`, `tests/pg/test_seed_and_end_to_end.py::test_every_run_records_its_source_mode_window_times_status_counts_and_schema_version`, `tests/pg/test_store.py::test_failing_parse_leaves_no_partial_rows_and_a_failed_run` | AC-11, AC-21 | Covered |
| FR-32 | Every raw-file row records SHA-256, source, URL and parameters, HTTP status, retrieval time, bytes | `cei.raw_file` (`db/migrations/0001_core_ingest.sql`); `PgStore.record_raw` | `tests/pg/test_store.py::test_raw_file_lineage_and_redacted_request`, `tests/pg/test_seed_and_end_to_end.py::test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time` | AC-21 | Covered |
| FR-33 | Every scene records the path and SHA-256 of its record file, the record version and the loading run | Columns `record_path`, `record_sha256`, `record_schema_version`, `load_run_id` of `cei.scene`; `scene_real_has_record_hash`; `read_record_file`, `stored_path` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_seed_and_end_to_end.py::test_every_scene_record_hash_equals_the_file_and_the_path_is_relative`, `tests/pg/test_scene_loader.py::test_real_records_load_as_one_scene_each_with_lineage`, `tests/pg/test_seed_and_end_to_end.py::test_no_absolute_path_is_stored_anywhere` | AC-21 | Covered |

## 2. Non-functional requirements

| ID | Requirement (short) | Design element | Tests | AC | Status |
|---|---|---|---|---|---|
| NFR-01 | Idempotency: the complete load run twice leaves counts and contents unchanged apart from ingest timestamps and run rows | Upserts in `src/estuary_intelligence/pg/store.py` and `src/estuary_intelligence/pg/scenes.py`; the runner `src/estuary_intelligence/pg/migrate.py`; delete-then-insert in `db/seeds/synthetic_seed.sql` | `tests/pg/test_seed_and_end_to_end.py::test_every_table_has_the_same_row_count_and_content_digest_after_the_second_load`, `tests/pg/test_seed_and_end_to_end.py::test_a_second_load_adds_only_run_rows`, `tests/pg/test_seed_and_end_to_end.py::test_the_digest_notices_a_changed_value`, `tests/pg/test_schema_constraints.py::test_applying_the_migrations_again_is_a_no_op`, `tests/pg/test_scene_loader.py::test_reload_is_idempotent` | AC-02, AC-07, AC-22 | Covered |
| NFR-02 | Reproducible from a fresh checkout and an empty database with the README commands, no network | `scripts/pg_local.sh`; `docs/iee505/README.md` | Manual check by the independent verifier: follow `docs/iee505/README.md` on a fresh checkout with networking disabled and compare with `docs/iee505/TEST_RESULTS.md`. Supporting automated test: `tests/pg/test_seed_and_end_to_end.py::test_first_load_starts_from_an_empty_database_and_every_step_succeeds` | AC-23 | Manual |
| NFR-03 | Secrets only from environment variables; no value in code, docs, logs, errors or responses | `resolve_database_url`, `redact_text` in `src/estuary_intelligence/pg/store.py`; `MigrationError` in `src/estuary_intelligence/pg/migrate.py`; error bodies in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_repo_hygiene.py::test_no_credential_pattern_in_the_files_added_on_this_branch`, `tests/pg/test_repo_hygiene.py::test_the_values_of_the_named_environment_variables_appear_in_no_file`, `tests/pg/test_store.py::test_wrong_database_url_names_the_variable_and_leaks_nothing`, `tests/pg/test_store.py::test_api_key_never_reaches_ingest_run_error`, `tests/pg/test_api_contract.py::test_no_response_body_contains_the_database_url`, `tests/pg/test_schema_constraints.py::test_migration_runner_does_not_echo_a_password_when_the_server_is_unreachable`, `tests/ingest/test_fetcher_redaction.py::test_failed_fetch_error_has_no_key` | AC-24 | Covered |
| NFR-04 | No licensed imagery, signed URL or Planet-derived file stored; no Planet download by tests or scripts; attribution stored and returned | `.gitignore` raster rules; column `attribution` of `cei.scene`; no HTTP client in `src/estuary_intelligence/pg/` | `tests/pg/test_repo_hygiene.py::test_no_raster_or_archive_file_is_in_the_repository`, `tests/pg/test_repo_hygiene.py::test_postgresql_package_and_its_tests_do_not_import_the_planet_download_path`, `tests/pg/test_repo_hygiene.py::test_postgresql_package_and_its_tests_never_name_the_planet_api_host`, `tests/pg/test_repo_hygiene.py::test_no_signed_url_or_download_link_in_the_database_files`, `tests/pg/test_seed_and_end_to_end.py::test_loaded_database_holds_no_signed_url_planet_link_or_raster_reference` | AC-25 | Partial |
| NFR-05 | Migrations are plain SQL for stock PostgreSQL: no extension, no superuser-only statement, everything inside `cei` | `db/migrations/*.sql`; `docs/iee505/DATA_MODEL.md` §7 | `tests/pg/test_schema_constraints.py::test_migration_text_uses_no_extension_no_superuser_statement_and_only_schema_cei`, `tests/pg/test_schema_constraints.py::test_a_migrated_database_has_no_added_extension_and_nothing_outside_schema_cei`, `tests/pg/test_schema_constraints.py::test_migrations_and_seed_apply_as_a_role_that_is_not_a_superuser`, `tests/pg/test_schema_constraints.py::test_row_level_security_is_on_with_exactly_one_select_policy_per_table`, `tests/pg/test_schema_constraints.py::test_a_non_owner_role_can_read_but_cannot_write_even_with_write_privileges`. Manual review of the migration files is also required by AC-28 | AC-28 | Partial |
| NFR-06 | A filtered scene-list query completes in under 1 second on the fixture dataset | `list_scenes` in `src/estuary_intelligence/pg/query.py`; indexes `scene_acquired`, `scene_condition_station` | `tests/pg/test_query.py::test_filtered_scene_list_completes_within_one_second`, `tests/pg/test_api_contract.py::test_filtered_scene_list_request_completes_within_one_second`, `tests/pg/test_seed_and_end_to_end.py::test_filtered_scene_list_on_the_loaded_database_completes_within_one_second` | AC-26 | Covered |
| NFR-07 | No document, seed row, API field or test name presents a feature as a water-quality measurement or a checked product; each document that mentions features says they are unvalidated proxies | `scene_feature_validation_status_check` (only `unvalidated` is accepted); field `scientific_caveat`; wording of `docs/iee505/*.md` | `tests/pg/test_repo_hygiene.py::test_deliverable_documents_make_no_affirmative_feature_claim`, `tests/pg/test_repo_hygiene.py::test_seed_makes_no_affirmative_feature_claim`, `tests/pg/test_repo_hygiene.py::test_openapi_document_makes_no_affirmative_feature_claim`, `tests/pg/test_repo_hygiene.py::test_every_document_that_mentions_features_says_they_are_unvalidated`, `tests/pg/test_repo_hygiene.py::test_no_test_name_in_the_postgresql_tests_names_a_derived_product`, `tests/pg/test_query.py::test_no_field_name_claims_a_derived_water_quality_product`. Manual review is also required by AC-27 | AC-27 | Partial |
| NFR-08 | All SQL uses bound parameters; no request value is concatenated into SQL | `list_scenes`, `list_observations` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_sql_metacharacters_are_data_not_sql`, `tests/pg/test_api_contract.py::test_sql_metacharacters_give_400_or_an_empty_result_and_change_nothing`. Manual code review of `src/estuary_intelligence/pg/query.py` is the other half of the judgement | AC-19 | Partial |
| NFR-09 | One command, no network, no credential other than a local database URL; database tests skip with a reason when no database is reachable | Skip logic in `tests/pg/conftest.py` and `tests/pg/_readlayer_fixtures.py` | `tests/pg/test_repo_hygiene.py::test_database_tests_skip_with_a_reason_when_no_server_is_reachable`, `tests/pg/test_store.py::test_package_imports_without_psycopg_installed` | AC-23 | Partial |
| NFR-10 | The SQLite store and existing pipelines keep working; the earlier test suite still passes | Unchanged `src/estuary_intelligence/ingest/`; `PgStore` is an alternative to `Store`, not a replacement | Manual check: the recorded full-suite run in `docs/iee505/TEST_RESULTS.md` §2 against the baseline of 488 passed, 13 skipped. Supporting automated test: `tests/pg/test_store.py::test_fixture_run_stores_the_same_rows_as_the_sqlite_store` | AC-23 | Manual |
| NFR-11 | Every FR and NFR maps to a design element and a test or documented manual check | `docs/iee505/TRACEABILITY.md` (this file) | `tests/pg/test_repo_hygiene.py::test_traceability_matrix_has_one_row_for_every_requirement`, `tests/pg/test_repo_hygiene.py::test_every_test_cited_in_the_matrix_and_checklist_exists`. Manual review is also required by AC-29 | AC-29 | Partial |
| NFR-12 | Instants stored timezone-aware in UTC and returned as ISO-8601 UTC; canonical units with the stated conversion factor and the original kept | `timestamptz` columns; `connect` (`SET TIME ZONE 'UTC'`) in `src/estuary_intelligence/pg/store.py`; `scene_condition_conversion`; `_iso` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_schema_constraints.py::test_timestamps_are_timezone_aware`, `tests/pg/test_store.py::test_session_is_utc_and_stays_utc_after_a_rollback`, `tests/pg/test_store.py::test_timestamp_without_a_time_zone_is_refused_and_nothing_is_stored`, `tests/pg/test_schema_constraints.py::test_scene_condition_conversion_factor_is_the_one_in_units_py`, `tests/pg/test_query.py::test_discharge_is_canonical_with_the_original_value_and_unit_beside_it`, `tests/pg/test_api_contract.py::test_scene_detail_contract` | AC-15 | Covered |

## 3. Gaps

Stated plainly; none of these is hidden behind a "Covered".

1. **FR-11 — automated for two sources, by hand for all (Partial).** The tests run the parsers of two of
   the 16 registered sources (NOAA CO-OPS, USGS Water Data) through `PgStore`, with recorded responses.
   On 2026-12-26 every source was fetched live into a throwaway local PostgreSQL database for a short
   window (3 days to 12 months): 16 runs succeeded and 58,733 rows were stored. Each of them was also in
   the SQLite store with the same value. One row was only in the SQLite store: NOAA leaves out a
   predicted current event in the last minute of the days asked for, and the daily update reads that day
   again. The parsers themselves are covered by the suite under `tests/ingest/` against the SQLite store.
   There is no acceptance criterion written for FR-11.
2. **NFR-02, NFR-10, AC-23 — clean-machine run is manual and pending.** Nobody has yet followed the
   README on a fresh checkout with networking disabled. The recorded runs in `TEST_RESULTS.md` were
   made in the working tree on the development machine.
3. **NFR-05 — portability checked locally only (Partial).** The migrations and the seed were applied
   to PostgreSQL 17.12, both as the local superuser and, in a test, as a throwaway role with no
   superuser, role-creation, database-creation or bypass-RLS attribute that owns its database.
   They have not been applied to a hosted Supabase project or to PostgreSQL 15 or 16. The
   `anon` / `authenticated` grants have run only in a test that creates those two roles on a local
   server (`tests/pg/test_schema_constraints.py::test_migration_0008_takes_back_what_default_privileges_give_on_its_new_objects`). Supabase specifics (schema exposure to its API, its `postgres` and `service_role`
   roles) are untested.
4. **NFR-04 — repository scan is by file suffix and text (Partial).** The scan looks for raster and
   archive suffixes, signed-URL parameters and the Planet API host. It does not inspect file
   contents for imagery under another name. The Planet download code in
   `src/estuary_intelligence/first_scene.py` predates this project and is not exercised by any test
   here except through its synthetic dry run.
5. **NFR-07, AC-27 — the text scan is a guard, not a review (Partial).** It flags a sentence that
   uses one of four words without a negation or caveat in the same sentence. It cannot recognise a
   claim made in other words, or a relationship between features and conditions stated without
   those words. One reviewed exception is built in, for the phrase that names the acquisition-timestamp
   check in `API_ACCESS.md` and `DATA_MODEL.md` (an input check, not a statement about features). A person still has to read the documents.
6. **NFR-08 — hostile-input tests plus code review (Partial).** The tests send SQL metacharacters and
   confirm nothing changes. That every statement uses bound parameters is a property of the code
   that a review has to confirm; no static check enforces it.
7. **NFR-09 — "no network" is not enforced by the suite (Partial).** The tests use fake sessions and
   recorded files and were written to make no request, but nothing blocks a socket during the run.
   The no-database behaviour is tested (`TEST_RESULTS.md` §4); the no-network run is part of AC-23.
8. **NFR-01 — `raw_file` is compared as a fetch log, not row for row.** A second load appends one
   `raw_file` row per request by design (`DATA_MODEL.md` §3.5), so the idempotency test treats
   `raw_file` with `ingest_run` as "run rows": it checks that the second load fetched the same
   bodies again and added nothing else. If the owner reads NFR-01 as "the `raw_file` row count must
   not change", the design and this test would both need to change.
9. **NFR-06 — small data.** The timing tests run on 4 synthetic scenes and on the 34-scene database
   of the complete load (30 real, 4 synthetic). The full SQLite store was copied and queried once by
   hand (`ARCHITECTURE.md` §10); no test covers that size, and load from many users is unmeasured.
10. **FR-08 — rule is the data architect's.** The tests fix the documented rule (meteorological
    seasons by the America/Los_Angeles calendar month). Whether that is the rule the owner wants is
    open question 1 in `REQUIREMENTS.md`.
11. **Read layer on real records.** Query, API contract and validation-failure tests use the
    synthetic seed. The real records are exercised by the loader tests, by the end-to-end test
    (list, one detail, health, validation) and by the value comparison of the validation command,
    but the individual filters are not asserted against expected results on the real records.
12. **`copy-sqlite` lineage (added at integration).** FR-30 and FR-32 are also covered for rows copied
    from a SQLite store by `tests/pg/test_copy_lineage.py::test_copied_observations_resolve_to_a_raw_file_row`,
    `tests/pg/test_copy_lineage.py::test_second_copy_adds_no_raw_file_rows` and
    `tests/pg/test_copy_lineage.py::test_credentials_in_url_and_params_are_stored_redacted`. Copied rows are
    attributed to the copy run; the original SQLite run id is not preserved.
13. **Credential redaction outside PostgreSQL (added at integration).** NFR-03 is also covered on the
    existing SQLite and scene-time paths by `tests/ingest/test_fetcher_redaction.py::test_sqlite_store_run_error_is_redacted`
    and `tests/ingest/test_fetcher_redaction.py::test_insitu_request_error_has_no_key`.
14. **Screening ranges per dataset (added 2026-12-22, migration `0007`).** The table `cei.dataset_range`
    is a supporting table under FR-01. `tests/pg/test_schema_constraints.py::test_observations_screened_gives_the_flags_of_the_sqlite_view`
    compares both stores, `tests/pg/test_schema_constraints.py::test_dataset_range_table_equals_the_site_ranges_in_code` guards against drift, and
    `tests/pg/test_schema_constraints.py::test_migration_0007_on_a_database_at_0006_reflags_stored_rows_and_keeps_readers_working`
    covers the upgrade. Added after the independent verification, so not covered by it.
15. **Depth, survey tows and the refresh (added 2026-12-26, migration `0008`).** No requirement was written
    for these; they extend three. All were added after the independent verification, so not covered by it.
    - FR-26: the depth of each observation, its filters and `/series`
      (`tests/pg/test_depth_and_series.py::test_depth_and_dataset_filters_select_one_series`), and
      `/dungeness-tows` over the view `cei.nwfsc_dungeness_per_tow`
      (`tests/pg/test_dungeness_tows.py::test_the_view_gives_the_rows_of_the_sqlite_view`).
    - FR-12 holds for a provider fetch. For `copy-sqlite` the later ingest wins instead, so an older store
      never replaces a newer value (`tests/pg/test_copy_refresh.py::test_an_older_store_copied_later_changes_nothing`,
      `tests/pg/test_copy_refresh.py::test_a_stale_store_copied_over_a_newer_one_is_repaired_after_the_upgrade`).
    - FR-18 for a copy: batches already committed stay, and the next copy completes them
      (`tests/pg/test_copy_refresh.py::test_the_copy_after_a_failed_one_completes_it`). `cei.sqlite_copy` is a
      supporting table under FR-01 and records which SQLite runs a copy covered.
16. **Dark Sentinel-2 scenes and the haze check (added 2026-12-26, migration `0009`).** No requirement was
    written for these; not covered by the independent verification.
    - FR-06 and FR-09: a Sentinel-2 median red at or just below 0 is stored, and NaN and Infinity are refused
      (`tests/pg/test_scene_loader.py::test_a_scene_whose_median_red_is_just_below_zero_loads_and_validates`,
      `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint`).
    - FR-05: records of schema 1.2 bring an eighth check, `offshore_haze_measure_within_limit`. The loader
      stores whatever checks a record has, so nothing in the schema changed for it.
17. **Weekly re-read on the PostgreSQL route (added 2026-12-26).** Extends FR-11: `pg ingest --mode update`
    reads the last 60 days again once a week by the rule of the SQLite command
    (`tests/pg/test_weekly_reread.py::test_update_reads_the_new_days_first_and_then_the_last_60_days`,
    `tests/pg/test_weekly_reread.py::test_last_reread_is_what_the_sqlite_store_says`). Tested offline only.

18. **Reviews, lineage and finite numbers (added 2026-12-27, migration `0010`).** Added after the independent
    verification, so not covered by it.
    - FR-05: a person's review is recorded with `pg review` and survives `load-scenes`; a changed record makes
      the scene pending again and keeps the earlier review in the note
      (`tests/pg/test_scene_review.py::test_a_changed_record_makes_the_scene_pending_and_keeps_the_earlier_review_in_the_note`).
      `review` also writes it to `results/scene_reviews.jsonl`, from which `load-scenes` brings it into a new
      database (`tests/pg/test_scene_review.py::test_a_review_comes_back_on_a_new_database`), and it refuses a
      record that is not the one on disk
      (`tests/pg/test_scene_review.py::test_a_record_file_that_is_not_loaded_yet_cannot_be_reviewed`).
      No scene has been reviewed yet.
    - US-09, FR-30 to FR-32: `/observations` returns `run_id`, `raw_sha256` and `ingested_at_utc`, and `/runs`
      lists the runs (`tests/pg/test_api_contract.py::test_an_observation_can_be_followed_to_its_run_and_its_raw_file`,
      `tests/pg/test_api_contract.py::test_runs_come_newest_first_with_filters_and_pages`). The raw-file rows
      themselves have no route. `validate` counts observations without one
      (`tests/pg/test_validate.py::test_a_missing_raw_file_fails_for_a_fetch_and_warns_for_a_copy`).
    - FR-09: no number column takes NaN or Infinity
      (`tests/pg/test_schema_constraints.py::test_no_number_column_of_any_table_takes_nan_or_infinity`), and the
      migration names rows that already hold one
      (`tests/pg/test_schema_constraints.py::test_migration_0010_applies_to_the_real_records_and_the_seed_and_names_rows_that_break_it`).
    - FR-17: a synthetic reading is never matched to a real scene
      (`tests/pg/test_schema_constraints.py::test_a_synthetic_reading_is_never_matched_to_a_real_scene`).
    - FR-26: a crab catch that was never copied is unknown, not zero
      (`tests/pg/test_dungeness_tows.py::test_a_catch_variable_that_was_never_copied_is_unknown_not_zero`,
      `tests/pg/test_dungeness_tows.py::test_a_part_of_the_year_whose_catches_were_never_copied_is_unknown_not_zero`).

## Independent verification (added 2026-12-22)

The four manual criteria were carried out by an independent verifier on a fresh clone at commit
`c80ee9f`, and are recorded in `docs/iee505/VERIFICATION.md` (section 5): AC-23 Pass (README path and
test suite under a profile denying non-loopback network; DNS was not blocked), AC-27 Pass for
`docs/iee505/`, AC-28 Pass with one caveat (TRUNCATE is outside row-level security; addressed by
migration `0006`), AC-29 Pass. The table above is left as written before verification. The fixes
made after verification (migration `0006`, API input limits, documentation corrections) have not
been independently re-verified; they are covered by the tests listed in `docs/iee505/HANDOFF.md`.
