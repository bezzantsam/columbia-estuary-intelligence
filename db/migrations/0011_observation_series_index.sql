-- 0011: an index that counts the rows of a source and finds the series of a station.
--
-- /sources and /series read every row of cei.observation, because no index held the columns they
-- count. With 7.35 million rows that took 2 to 3 seconds each on a quiet computer and up to 18 on a
-- busy one. This index holds them (list_sources and list_series in pg/query.py).
--
--   * depth_m is left out on purpose. PostgreSQL stores equal index entries once, but not in an index
--     with a floating-point column. With depth_m this index was 777 MB for 6.6 million rows, without
--     it 50 MB. list_series therefore reads the depth from the rows of the one station.
--   * Building it locks cei.observation against writing (not reading). 6.6 million rows took 20 seconds.

CREATE INDEX observation_series ON cei.observation
    (station_id, source_id, dataset, variable, aggregation, time_basis, data_origin);
