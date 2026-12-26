-- 0009: a Sentinel-2 scene may have a median red reflectance at or just below zero.
--
-- 0003 allowed only medians above 0, because both processors dropped every pixel at or below 0.
-- For Sentinel-2 that was wrong (corrected on 2026-12-26, see docs/FIRST_SCENE.md): the product
-- stores reflectance as DN x 0.0001 - 0.1 so that small negative results over dark water survive,
-- and sentinel.py now keeps them. A very dark scene would have been refused here.
--
--   * Red: above -0.1, which DN 0 (no data) stands for, and at most 1.5 as before.
--   * Red/green ratio: takes the sign of red, so it may be negative. NaN and Infinity are now
--     refused for every provider: PostgreSQL counts both as >= 0, so 0003 let them in.
--   * Green stays above 0: a pixel counts as water only when green is above 0 and above NIR.
--   * PlanetScope (feature_extent 'full_raster') keeps the old limits: its reflectance is unsigned.
--
-- The new limits are wider for finite values, so every stored finite row passes them. No scene
-- recorded so far needs them: the lowest median red is 0.0062.

ALTER TABLE cei.scene_feature DROP CONSTRAINT scene_feature_median_red_reflectance_water_check;
ALTER TABLE cei.scene_feature ADD CONSTRAINT scene_feature_median_red_reflectance_water_check
    CHECK (median_red_reflectance_water <= 1.5
           AND (median_red_reflectance_water > 0
                OR (feature_extent = 'aoi' AND median_red_reflectance_water > -0.1)));

ALTER TABLE cei.scene_feature DROP CONSTRAINT scene_feature_median_red_green_ratio_water_check;
ALTER TABLE cei.scene_feature ADD CONSTRAINT scene_feature_median_red_green_ratio_water_check
    CHECK (median_red_green_ratio_water NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
           AND (median_red_green_ratio_water >= 0 OR feature_extent = 'aoi'));

COMMENT ON COLUMN cei.scene_feature.median_red_reflectance_water IS
    'Median red surface reflectance over water pixels. Sentinel-2 can give a value at or just below 0 over very dark water.';
COMMENT ON COLUMN cei.scene_feature.median_red_green_ratio_water IS
    'Median of red over green reflectance per water pixel; negative where red is.';
