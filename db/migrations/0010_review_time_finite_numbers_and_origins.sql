-- 0010_review_time_finite_numbers_and_origins.sql
-- (a) When a person reviewed a scene.
-- Applied files 0001-0009 are not edited. No stored row is changed.
--
-- Nothing here needs superuser.

-- ---------------------------------------------------------------------------
-- (a) A review is made with `pg review` and belongs to the record that was stored at that time.
-- The rule for a record that is loaded again is in pg/scenes.py (_REVIEW_RULE).
-- ---------------------------------------------------------------------------
ALTER TABLE cei.scene ADD COLUMN manual_reviewed_at_utc timestamptz;
COMMENT ON COLUMN cei.scene.manual_reviewed_at_utc IS
    'When a person last set manual_review_status with `pg review`; NULL when nobody has. If the record changed after that, the status is pending again and manual_review_note holds the earlier review. Who reviewed is not stored.';
