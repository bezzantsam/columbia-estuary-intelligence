# Traceability matrix — requirement → design element → test

Written 2026-12-22, brought up to date 2026-12-27. [REQUIREMENTS.md](REQUIREMENTS.md) has the words of every requirement
and criterion; here each has only a name. The last full test run is in [TEST_RESULTS.md](TEST_RESULTS.md).

- **Design element**: the table, view, function or module that carries the requirement.
- **Tests**: the one or two that tell most, not all. `tests/pg/test_repo_hygiene.py` checks on every run that each one
  cited here exists.
- **Status**: `Covered`, a test exercises the requirement directly. `Partial`, tests leave a part unchecked that section 4
  states. `Manual`, a documented manual check decides.

The tests use PostgreSQL 17, recorded provider responses, a synthetic seed (`db/seeds/synthetic_seed.sql`) and the 30 real
scene records. They check that values are stored and returned as recorded, never what the values mean: scene features are
unvalidated reflectance proxies.

## 1. Functional requirements

| ID | Requirement | Design element | Tests | AC | Status |
|---|---|---|---|---|---|
| FR-01 | Schema and tables | `cei.source`, `cei.station`, `cei.variable`, `cei.ingest_run`, `cei.raw_file`, `cei.observation` in `db/migrations/0001_core_ingest.sql`; `cei.scene`, `cei.scene_feature`, `cei.scene_condition` and supporting tables in `db/migrations/0003_scenes.sql` | `tests/pg/test_schema_constraints.py::test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once` | AC-01 | Covered |
| FR-02 | Observation key | Primary key `observation_pkey` on `cei.observation` (`db/migrations/0001_core_ingest.sql`) | `tests/pg/test_schema_constraints.py::test_observation_primary_key_is_the_six_part_key_of_the_sqlite_store`, `tests/pg/test_schema_constraints.py::test_second_write_to_an_observation_key_needs_an_upsert_and_leaves_one_row` | AC-03 | Covered |
| FR-03 | Value, unit, original | Columns `value`, `unit`, `original_value`, `original_unit`, `quality_flag` of `cei.observation`; `observation_variable_unit_fk`; `PgStore.upsert_observations` in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_store.py::test_rows_carry_units_original_values_run_and_raw_hash`, `tests/pg/test_seed_and_end_to_end.py::test_a_blank_provider_value_is_stored_as_null_with_its_original_text` | AC-05 | Covered |
| FR-04 | Scene key, provider list | `scene_provider_scene_uq`, `scene_provider_check` on `cei.scene` (`db/migrations/0003_scenes.sql`) | `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint`, `tests/pg/test_scene_loader.py::test_planet_dry_run_record_loads_as_synthetic` | AC-04 | Covered |
| FR-05 | Scene columns | `cei.scene`, `cei.scene_check` (`db/migrations/0003_scenes.sql`); `parse_scene_record`, `review_scene` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_scene_metadata_and_features_equal_the_json`, `tests/pg/test_api_contract.py::test_scene_list_contract` | AC-06, AC-15 | Covered |
| FR-06 | Feature table | `cei.scene_feature` (`db/migrations/0003_scenes.sql`; limits of two medians in `db/migrations/0009_sentinel_medians_at_or_below_zero.sql`) | `tests/pg/test_scene_loader.py::test_scene_metadata_and_features_equal_the_json`, `tests/pg/test_query.py::test_get_scene_returns_features_conditions_tide_change_and_checks` | AC-06 | Covered |
| FR-07 | Scene conditions | `cei.scene_condition`, `cei.scene_tide_change` (`db/migrations/0003_scenes.sql`); view `cei.v_scene_conditions` (`db/migrations/0004_views_functions.sql`, one column more in `db/migrations/0012_decisions_runs_positions_and_units.sql`) | `tests/pg/test_scene_loader.py::test_conditions_equal_the_json_after_the_documented_unit_conversion`, `tests/pg/test_scene_loader.py::test_tide_changes_equal_the_json` | AC-06 | Covered |
| FR-08 | Season rule | `cei.season_of`, `cei.season_start_year`, `cei.local_date`, generated columns of `cei.scene`, lookup `cei.season` (`db/migrations/0003_scenes.sql`); rule in `docs/iee505/DATA_MODEL.md` §5.5 | `tests/pg/test_schema_constraints.py::test_season_functions_use_the_america_los_angeles_calendar_month`, `tests/pg/test_schema_constraints.py::test_scene_season_columns_are_generated_from_the_acquisition_time` | AC-14 | Covered |
| FR-09 | Invalid rows refused | Constraints in `db/migrations/0001_core_ingest.sql` and `db/migrations/0003_scenes.sql`, two of them replaced by `db/migrations/0009_sentinel_medians_at_or_below_zero.sql`, one replaced and others added by `db/migrations/0010_review_time_finite_numbers_and_origins.sql` and `db/migrations/0012_decisions_runs_positions_and_units.sql` | `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint`, `tests/pg/test_schema_constraints.py::test_foreign_keys_connect_all_related_tables` | AC-04 | Covered |
| FR-10 | Migrations | `db/migrations/*.sql`; `cei.schema_migrations`; runner `src/estuary_intelligence/pg/migrate.py` | `tests/pg/test_schema_constraints.py::test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once`, `tests/pg/test_schema_constraints.py::test_a_changed_applied_migration_file_is_refused` | AC-01, AC-02 | Covered |
| FR-11 | Same parsers | `PgStore` in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_every_source.py::test_both_stores_hold_the_same_after_a_run_of_the_source`, `tests/pg/test_every_source.py::test_every_source_has_a_recorded_run` | AC-31 | Covered |
| FR-12 | Repeated write | `PgStore.upsert_observations` (`ON CONFLICT ... DO UPDATE`) in `src/estuary_intelligence/pg/store.py` | `tests/pg/test_store.py::test_latest_write_wins_including_a_later_null`, `tests/pg/test_store.py::test_second_run_adds_no_rows_and_changes_no_values` | AC-03 | Covered |
| FR-13 | Scene loader | `load_scene_records`, `write_scene` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_real_records_load_as_one_scene_each_with_lineage`, `tests/pg/test_seed_and_end_to_end.py::test_loaded_row_counts_match_what_the_steps_reported` | AC-06 | Covered |
| FR-14 | Repeated scene load | `write_scene` (update in place, child rows replaced) in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_reload_is_idempotent`, `tests/pg/test_scene_loader.py::test_reloading_a_changed_record_replaces_its_rows_without_leftovers` | AC-07 | Covered |
| FR-15 | Malformed record | `parse_scene_record`, `SceneLoadReport` in `src/estuary_intelligence/pg/scenes.py`; command in `src/estuary_intelligence/pg/cli.py` | `tests/pg/test_scene_loader.py::test_one_malformed_record_is_rejected_whole_and_the_others_load`, `tests/pg/test_scene_loader.py::test_cli_exits_non_zero_when_a_record_is_rejected` | AC-08 | Covered |
| FR-16 | Unmatched is NULL | `scene_condition_unmatched_is_empty`, `scene_condition_matched_has_value` on `cei.scene_condition`; `_conditions` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_scene_loader.py::test_unmatched_wind_is_stored_as_unmatched_null_rows`, `tests/pg/test_schema_constraints.py::test_nearest_observation_filters_by_variable_station_and_source_and_never_interpolates` | AC-09 | Covered |
| FR-17 | Synthetic marker | Column `data_origin` on `cei.source`, `cei.station`, `cei.ingest_run`, `cei.observation`, `cei.scene`; `scene_synthetic_iff_prefixed`, `scene_dry_run_is_synthetic`, `observation_run_fk`; `db/seeds/synthetic_seed.sql` | `tests/pg/test_seed_and_end_to_end.py::test_every_seed_row_is_labelled_synthetic`, `tests/pg/test_seed_and_end_to_end.py::test_nothing_loaded_from_first_scenes_is_labelled_synthetic` | AC-10 | Covered |
| FR-18 | Failed run | `PgStore.start_run`, `PgStore.finish_run` in `src/estuary_intelligence/pg/store.py`; `run_source` in `src/estuary_intelligence/ingest/core.py`; `ingest_run_failed_has_error` (`db/migrations/0012_decisions_runs_positions_and_units.sql`) | `tests/pg/test_store.py::test_failing_parse_leaves_no_partial_rows_and_a_failed_run`, `tests/pg/test_store.py::test_database_refusal_fails_the_run_and_stores_nothing` | AC-11 | Covered |
| FR-19 | Scene query | `list_scenes`, `get_scene` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_date_range_and_provider`, `tests/pg/test_query.py::test_automated_usability_and_manual_review` | AC-12 | Covered |
| FR-20 | Condition filters | `list_scenes` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_falling_tide_and_minimum_filtered_discharge`, `tests/pg/test_query.py::test_filters_combine_with_and` | AC-13, AC-14 | Covered |
| FR-21 | JSON over HTTP | `create_app` in `src/estuary_intelligence/pg/api.py`; contract in `docs/iee505/API_REFERENCE.md` | `tests/pg/test_api_contract.py::test_endpoint_returns_200_json`, `tests/pg/test_api_contract.py::test_scene_detail_contract` | AC-15 | Covered |
| FR-22 | Read-only | Method check in `create_app` (`src/estuary_intelligence/pg/api.py`); `connect_readonly` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_api_contract.py::test_write_methods_are_405_and_change_nothing`, `tests/pg/test_query.py::test_the_query_connection_cannot_write` | AC-16 | Covered |
| FR-23 | Clear errors | `QueryParameterError` in `src/estuary_intelligence/pg/query.py`; `_parse_query` in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_api_contract.py::test_invalid_parameter_is_400_naming_the_parameter`, `tests/pg/test_api_contract.py::test_unknown_scene_or_path_is_404` | AC-17 | Covered |
| FR-24 | Order and pages | `list_scenes`, `_page`, `MAX_LIMIT` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_pages_do_not_overlap_cover_everything_and_agree_on_total`, `tests/pg/test_query.py::test_limit_above_the_maximum_is_refused` | AC-12, AC-18 | Covered |
| FR-25 | Status and caveat with every scene | `_scene_payload` in `src/estuary_intelligence/pg/query.py` (the synthetic marker is the field `data_origin`) | `tests/pg/test_query.py::test_every_scene_carries_usability_origin_attribution_caveat_and_units`, `tests/pg/test_seed_and_end_to_end.py::test_api_scenes_carry_review_status_caveat_attribution_and_units` | AC-15 | Covered |
| FR-26 | Stations, variables, observations | `list_stations`, `list_variables`, `list_observations` in `src/estuary_intelligence/pg/query.py`; routes in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_api_contract.py::test_stations_variables_and_observations`, `tests/pg/test_query.py::test_observations_for_a_station_variable_and_window` | AC-30 | Covered |
| FR-27 | Validation command | `run_checks`, `run` in `src/estuary_intelligence/pg/validate.py` | `tests/pg/test_validate.py::test_one_broken_row_fails_the_named_check`, `tests/pg/test_validate.py::test_command_exits_non_zero_and_names_the_failed_check` | AC-20 | Covered |
| FR-28 | Database against files | `_record_checks` in `src/estuary_intelligence/pg/validate.py` | `tests/pg/test_validate.py::test_a_stored_value_that_differs_from_the_record_fails`, `tests/pg/test_validate.py::test_record_file_and_scene_counts_must_agree` | AC-06, AC-20 | Covered |
| FR-29 | Units | `unit` columns with `observation_variable_unit_fk`, `scene_condition_variable_unit_fk`; `_measure` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_every_scene_carries_usability_origin_attribution_caveat_and_units`, `tests/pg/test_query.py::test_discharge_is_canonical_with_the_original_value_and_unit_beside_it` | AC-15 | Covered |
| FR-30 | Observation to run and file | `observation.run_id` (`observation_run_fk`, which since `db/migrations/0012_decisions_runs_positions_and_units.sql` also holds the source), `observation.raw_sha256` (`db/migrations/0001_core_ingest.sql`); read with `list_runs` and `list_raw_files` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_seed_and_end_to_end.py::test_every_observation_resolves_to_its_run`, `tests/pg/test_seed_and_end_to_end.py::test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time` | AC-21 | Covered |
| FR-31 | Run record | `cei.ingest_run` (`db/migrations/0001_core_ingest.sql`); `PgStore.start_run`, `PgStore.finish_run` | `tests/pg/test_store.py::test_start_and_finish_run_record_the_whole_lifecycle`, `tests/pg/test_seed_and_end_to_end.py::test_every_run_records_its_source_mode_window_times_status_counts_and_schema_version` | AC-11, AC-21 | Covered |
| FR-32 | Raw-file record | `cei.raw_file` (`db/migrations/0001_core_ingest.sql`); `PgStore.record_raw` | `tests/pg/test_store.py::test_raw_file_lineage_and_redacted_request`, `tests/pg/test_seed_and_end_to_end.py::test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time` | AC-21 | Covered |
| FR-33 | Scene to file and run | Columns `record_path`, `record_sha256`, `record_schema_version`, `load_run_id` of `cei.scene`; `scene_real_has_record_hash`; `read_record_file`, `stored_path` in `src/estuary_intelligence/pg/scenes.py` | `tests/pg/test_seed_and_end_to_end.py::test_every_scene_record_hash_equals_the_file_and_the_path_is_relative`, `tests/pg/test_scene_loader.py::test_real_records_load_as_one_scene_each_with_lineage` | AC-21 | Covered |
| FR-34 | Depth and series | column `depth_m` of `cei.observation` (`db/migrations/0001_core_ingest.sql`); index `observation_series` (`db/migrations/0011_observation_series_index.sql`); `list_series`, `list_observations` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_depth_and_series.py::test_every_observation_says_its_depth_and_null_means_unknown`, `tests/pg/test_depth_and_series.py::test_depth_and_dataset_filters_select_one_series` | AC-32 | Covered |
| FR-35 | Survey tows | view `cei.nwfsc_dungeness_per_tow` (`db/migrations/0008_crab_per_tow_and_copy_record.sql`); `list_dungeness_tows` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_dungeness_tows.py::test_the_view_gives_the_rows_of_the_sqlite_view`, `tests/pg/test_dungeness_tows.py::test_a_catch_variable_that_was_never_copied_is_unknown_not_zero` | AC-33 | Covered |
| FR-36 | Repeatable copy | `cei.sqlite_copy` (`db/migrations/0008_crab_per_tow_and_copy_record.sql`); `copy_sqlite` in `src/estuary_intelligence/pg/cli.py`; `copy_observations`, `record_copied_runs` of `PgStore` | `tests/pg/test_copy_refresh.py::test_an_older_store_copied_later_changes_nothing`, `tests/pg/test_copy_refresh.py::test_the_copy_after_a_failed_one_completes_it` | AC-34 | Covered |
| FR-37 | Page | `src/estuary_intelligence/pg/explorer_template.html`; page and picture routes in `src/estuary_intelligence/pg/api.py`; `list_sources`, `list_runs` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_explorer_page.py::test_the_page_makes_no_outside_request`, `tests/pg/test_explorer_page.py::test_the_page_never_writes_text_from_the_api_as_html` | AC-35 | Covered |
| FR-38 | Review | `review_scene` in `src/estuary_intelligence/pg/scenes.py`; column `manual_reviewed_at_utc` (`db/migrations/0010_review_time_finite_numbers_and_origins.sql`); `scene_decision_has_note_and_time` (`db/migrations/0012_decisions_runs_positions_and_units.sql`); `results/scene_reviews.jsonl` | `tests/pg/test_scene_review.py::test_the_command_records_a_review_and_prints_what_changed`, `tests/pg/test_scene_review.py::test_a_changed_record_makes_the_scene_pending_and_keeps_the_earlier_review_in_the_note` | AC-36 | Covered |
| FR-39 | Start command | `scripts/cei`, `scripts/pg_local.sh` | `tests/test_cei_script.py::test_a_fresh_clone_with_a_store_runs_every_step_in_order`, `tests/test_cei_script.py::test_stop_ends_the_server_and_the_database_and_keeps_the_data` | AC-37 | Partial |

## 2. Non-functional requirements

| ID | Requirement | Design element | Tests | AC | Status |
|---|---|---|---|---|---|
| NFR-01 | Idempotency | Upserts in `src/estuary_intelligence/pg/store.py` and `src/estuary_intelligence/pg/scenes.py`; the runner `src/estuary_intelligence/pg/migrate.py`; delete-then-insert in `db/seeds/synthetic_seed.sql` | `tests/pg/test_seed_and_end_to_end.py::test_every_table_has_the_same_row_count_and_content_digest_after_the_second_load`, `tests/pg/test_schema_constraints.py::test_applying_the_migrations_again_is_a_no_op` | AC-02, AC-07, AC-22 | Covered |
| NFR-02 | Reproducibility | `scripts/pg_local.sh`; `docs/iee505/README.md` | Manual check (AC-23). Supporting test: `tests/pg/test_seed_and_end_to_end.py::test_first_load_starts_from_an_empty_database_and_every_step_succeeds` | AC-23 | Manual |
| NFR-03 | Secrets | `resolve_database_url`, `redact_text` in `src/estuary_intelligence/pg/store.py`; `MigrationError` in `src/estuary_intelligence/pg/migrate.py`; error bodies in `src/estuary_intelligence/pg/api.py` | `tests/pg/test_repo_hygiene.py::test_the_values_of_the_named_environment_variables_appear_in_no_file`, `tests/pg/test_store.py::test_wrong_database_url_names_the_variable_and_leaks_nothing` | AC-24 | Covered |
| NFR-04 | Licensing | `.gitignore` raster rules; column `attribution` of `cei.scene`; no HTTP client in `src/estuary_intelligence/pg/` | `tests/pg/test_repo_hygiene.py::test_postgresql_package_and_its_tests_do_not_import_the_planet_download_path`, `tests/pg/test_seed_and_end_to_end.py::test_loaded_database_holds_no_signed_url_planet_link_or_raster_reference` | AC-25 | Partial |
| NFR-05 | Portability | `db/migrations/*.sql`; `docs/iee505/DATA_MODEL.md` §7 | `tests/pg/test_schema_constraints.py::test_migration_text_uses_no_extension_no_superuser_statement_and_only_schema_cei`, `tests/pg/test_schema_constraints.py::test_migrations_and_seed_apply_as_a_role_that_is_not_a_superuser`; manual review (AC-28) | AC-28 | Partial |
| NFR-06 | Speed on fixtures | `list_scenes` in `src/estuary_intelligence/pg/query.py`; indexes `scene_acquired`, `scene_condition_station` | `tests/pg/test_query.py::test_filtered_scene_list_completes_within_one_second`, `tests/pg/test_api_contract.py::test_filtered_scene_list_request_completes_within_one_second` | AC-26 | Covered |
| NFR-07 | Honesty about validation | `scene_feature_validation_status_check` (only `unvalidated` is accepted); field `scientific_caveat`; wording of `docs/iee505/*.md` | `tests/pg/test_repo_hygiene.py::test_deliverable_documents_make_no_affirmative_feature_claim`, `tests/pg/test_repo_hygiene.py::test_openapi_document_makes_no_affirmative_feature_claim`; manual review (AC-27) | AC-27 | Partial |
| NFR-08 | Safe queries | `list_scenes`, `list_observations` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_query.py::test_sql_metacharacters_are_data_not_sql`, `tests/pg/test_api_contract.py::test_sql_metacharacters_give_400_or_an_empty_result_and_change_nothing`; manual code review (gap 6) | AC-19 | Partial |
| NFR-09 | Offline tests | Skip logic in `tests/pg/conftest.py` and `tests/pg/_readlayer_fixtures.py` | `tests/pg/test_repo_hygiene.py::test_database_tests_skip_with_a_reason_when_no_server_is_reachable`, `tests/pg/test_store.py::test_package_imports_without_psycopg_installed` | AC-23 | Partial |
| NFR-10 | No harm to the existing system | Unchanged `src/estuary_intelligence/ingest/`; `PgStore` is an alternative to `Store`, not a replacement | Manual check: the full run in `docs/iee505/TEST_RESULTS.md` §2 against the baseline. Supporting test: `tests/pg/test_store.py::test_fixture_run_stores_the_same_rows_as_the_sqlite_store` | AC-23 | Manual |
| NFR-11 | Traceability | `docs/iee505/TRACEABILITY.md` (this file) | `tests/pg/test_repo_hygiene.py::test_traceability_matrix_has_one_row_for_every_requirement`, `tests/pg/test_repo_hygiene.py::test_every_test_cited_in_the_documents_exists`; manual review (AC-29) | AC-29 | Partial |
| NFR-12 | Time and units | `timestamptz` columns; `connect` (`SET TIME ZONE 'UTC'`) in `src/estuary_intelligence/pg/store.py`; `scene_condition_conversion`; `_iso` in `src/estuary_intelligence/pg/query.py` | `tests/pg/test_schema_constraints.py::test_timestamps_are_timezone_aware`, `tests/pg/test_schema_constraints.py::test_scene_condition_conversion_factor_is_the_one_in_units_py` | AC-15 | Covered |

## 3. Acceptance criteria

The one check that tells most; two where one would leave a part without a test.

| AC | Criterion | Check |
|---|---|---|
| AC-01 | Migrations from empty | `tests/pg/test_schema_constraints.py::test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once` |
| AC-02 | Migrations again | `tests/pg/test_schema_constraints.py::test_applying_the_migrations_again_is_a_no_op` |
| AC-03 | Same key written twice | `tests/pg/test_store.py::test_latest_write_wins_including_a_later_null` |
| AC-04 | Invalid rows | `tests/pg/test_schema_constraints.py::test_invalid_row_is_refused_by_the_named_constraint` |
| AC-05 | Provider's blank | `tests/pg/test_seed_and_end_to_end.py::test_a_blank_provider_value_is_stored_as_null_with_its_original_text` |
| AC-06 | Record equals database | `tests/pg/test_scene_loader.py::test_scene_metadata_and_features_equal_the_json` |
| AC-07 | Same files again | `tests/pg/test_scene_loader.py::test_reload_is_idempotent` |
| AC-08 | One malformed record | `tests/pg/test_scene_loader.py::test_one_malformed_record_is_rejected_whole_and_the_others_load` |
| AC-09 | No wind match | `tests/pg/test_scene_loader.py::test_unmatched_wind_is_stored_as_unmatched_null_rows` |
| AC-10 | Synthetic marker | `tests/pg/test_seed_and_end_to_end.py::test_nothing_loaded_from_first_scenes_is_labelled_synthetic` |
| AC-11 | Ingest fails part-way | `tests/pg/test_store.py::test_failing_parse_leaves_no_partial_rows_and_a_failed_run` |
| AC-12 | Date range and provider | `tests/pg/test_query.py::test_date_range_and_provider` |
| AC-13 | Falling tide and minimum discharge | `tests/pg/test_query.py::test_falling_tide_and_minimum_filtered_discharge`, `tests/pg/test_seed_and_end_to_end.py::test_the_filters_of_the_demonstration_give_its_numbers_on_the_real_records` |
| AC-14 | Season filter | `tests/pg/test_query.py::test_season_uses_the_local_calendar_date` |
| AC-15 | Scene responses | `tests/pg/test_api_contract.py::test_scene_list_contract` |
| AC-16 | Write methods | `tests/pg/test_api_contract.py::test_write_methods_are_405_and_change_nothing` |
| AC-17 | Bad parameters | `tests/pg/test_api_contract.py::test_invalid_parameter_is_400_naming_the_parameter` |
| AC-18 | Pages | `tests/pg/test_query.py::test_pages_do_not_overlap_cover_everything_and_agree_on_total` |
| AC-19 | SQL metacharacters | `tests/pg/test_api_contract.py::test_sql_metacharacters_give_400_or_an_empty_result_and_change_nothing` |
| AC-20 | Validation command | `tests/pg/test_validate.py::test_command_exits_non_zero_and_names_the_failed_check`, `tests/pg/test_validate.py::test_command_exits_zero_on_the_clean_seed_and_prints_one_line_per_check` |
| AC-21 | Lineage | `tests/pg/test_seed_and_end_to_end.py::test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time` |
| AC-22 | Complete load twice | `tests/pg/test_seed_and_end_to_end.py::test_every_table_has_the_same_row_count_and_content_digest_after_the_second_load` |
| AC-23 | Fresh checkout, no network | Manual: a person or agent who did not build the system follows [README.md](README.md) sections 3 to 9. Done on 2026-12-22 for commit `c80ee9f`: pass. Not repeated since |
| AC-24 | Secrets | `tests/pg/test_repo_hygiene.py::test_no_credential_pattern_in_the_files_added_on_this_branch`, `tests/pg/test_api_contract.py::test_missing_database_url_names_the_variable` |
| AC-25 | No imagery, no Planet download | `tests/pg/test_repo_hygiene.py::test_no_raster_or_archive_file_is_in_the_repository` |
| AC-26 | Under 1 second | `tests/pg/test_seed_and_end_to_end.py::test_filtered_scene_list_on_the_loaded_database_completes_within_one_second` |
| AC-27 | No claim about features | Manual: read the documents, the seed and the API contract. Done on 2026-12-22 for commit `c80ee9f`: pass. To be repeated by the owner before handing in. Supporting scan: `tests/pg/test_repo_hygiene.py::test_every_document_that_mentions_features_says_they_are_unvalidated` |
| AC-28 | Plain migrations | Manual: read `db/migrations/`. Done on 2026-12-22 for 0001 to 0005: pass. Supporting test on all twelve: `tests/pg/test_schema_constraints.py::test_a_migrated_database_has_no_added_extension_and_nothing_outside_schema_cei` |
| AC-29 | Complete matrix | Manual: judge whether each cited test really exercises its requirement. Done on 2026-12-22 for FR-01 to FR-33: pass. Not yet done for FR-34 to FR-39. Supporting test: `tests/pg/test_repo_hygiene.py::test_the_matrix_names_a_check_for_every_acceptance_criterion` |
| AC-30 | Observations in a window | `tests/pg/test_api_contract.py::test_stations_variables_and_observations` |
| AC-31 | Same rows in both stores | `tests/pg/test_every_source.py::test_both_stores_hold_the_same_after_a_run_of_the_source` |
| AC-32 | Two depths | `tests/pg/test_depth_and_series.py::test_series_keeps_two_depths_of_one_dataset_apart` |
| AC-33 | Tow status | `tests/pg/test_dungeness_tows.py::test_unknown_is_null_never_zero_and_the_response_says_so` |
| AC-34 | Copies | `tests/pg/test_copy_refresh.py::test_a_repeat_copy_reads_no_observation_and_is_recorded` |
| AC-35 | Page | `tests/pg/test_explorer_page.py::test_the_page_is_served_without_a_database` |
| AC-36 | Review survives | `tests/pg/test_scene_review.py::test_a_review_comes_back_on_a_new_database` |
| AC-37 | Start command | `tests/test_cei_script.py::test_start_stops_at_the_first_failure_with_one_plain_line`, `tests/test_cei_script.py::test_a_second_start_refreshes_the_data_and_leaves_a_healthy_server_alone`, `tests/pg/test_scene_review.py::test_scripts_cei_start_shows_why_a_migration_stops_and_what_to_do` |

## 4. Gaps

1. **FR-11: small recordings.** The tests run each of the 16 sources once into both stores, with recorded responses, many of
   them excerpts, and compare every observation, station, raw file and run. They do not show what a provider sends today. On
   2026-12-26 every source was fetched live into a throwaway local PostgreSQL database for a short window (3 days to 12
   months): 16 runs succeeded and 58,733 rows were stored, each equal to the value in the SQLite store. One row was only in the
   SQLite store: NOAA leaves out a predicted current event in the last minute of the days asked for, and the daily update reads
   that day again.
2. **NFR-02, NFR-10, AC-23: the clean run was done once, on an early version** (section 5). Nobody who did not build it has
   checked the version handed in that way.
3. **NFR-05 (Partial): portability is checked locally only,** on PostgreSQL 17, also as a role that is not a superuser. The
   grants to Supabase's roles `anon` and `authenticated` have run only in a test that creates two roles of those names.
4. **NFR-04 (Partial): the scan goes by file suffix and text.** It would not find imagery under another name. The Planet
   download code in `src/estuary_intelligence/first_scene.py` is older than this project; the tests here run only its
   synthetic dry run.
5. **NFR-07, AC-27 (Partial): the text scan is a guard, not a review.** It flags a sentence that uses one of four words
   without a negation or caveat. It cannot recognise a claim made in other words. A person has to read the documents.
6. **NFR-08 (Partial): hostile input is tested, bound parameters are read.** A reviewer has to confirm in
   `src/estuary_intelligence/pg/query.py` that every statement uses them.
7. **NFR-09 (Partial): nothing blocks the network during the tests.** They were written to make no request.
8. **NFR-01: `raw_file` is a log of fetches.** A second load adds one row per request by design. The test checks that
   nothing else was added.
9. **NFR-06: small data.** The timing tests run on 4 synthetic scenes and on 34 scenes (30 real, 4 synthetic).
   `ARCHITECTURE.md` section 10 has the one measurement on the full store.
10. **FR-08: the season rule is a working choice,** open question 1 in `REQUIREMENTS.md`.
11. **The filters are tested mostly on synthetic scenes.** With the 30 real ones a test checks how many remain after each filter
    of [DEMO.md](DEMO.md) step 3. No test says which ones they must be, or what the other filters must give on real scenes.
12. **FR-36: one limit of a repeated copy.** It does not notice a row that was added to a run after that run was copied
    (`DATA_MODEL.md` section 5.10).
13. **FR-39 (Partial): the tests of the start command use stand-ins** for PostgreSQL, Python and the network. The real
    command was run by hand on the public sample on 2026-12-27, on one Mac ([DEMO.md](DEMO.md)).

## 5. Independent check

On 2026-12-22 an AI agent that had not built the system cloned commit `c80ee9f`, followed the README and checked the
four manual criteria. All four passed, one with a caveat that migration `0006` then removed. The full report, with the
defects it found, is [docs/history/VERIFICATION.md](../history/VERIFICATION.md); the first result for each
criterion is in [docs/history/VALIDATION_CHECKLIST.md](../history/VALIDATION_CHECKLIST.md). Everything added
after that commit (migrations 0006 to 0012, FR-34 to FR-39) has tests but has not been checked in this way.
