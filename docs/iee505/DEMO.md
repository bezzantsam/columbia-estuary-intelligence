# A 10-minute demonstration

It runs on one computer, on the small public sample, and without a network once step 0 is done. Every step was carried
out on 2026-12-27 on a fresh copy of the repository; the numbers are from that run. The steps fill
the 10 minutes; questions come on top. Under each step are three that a professor may ask, with a short answer and where
it is written down. **If your computer holds the full data, read the
last part first: some numbers differ.**

**Step 0, the day before.** Install what [README.md](README.md) section 2 lists. Then, in the folder of the repository:

```bash
scripts/cei sample     # downloads the public sample once
scripts/cei start      # first start: also installs the Python packages
```

## 1. Start the system (1 minute)

**Do:** run `scripts/cei start` again. **Show:** the list of steps, then 30 scenes, 65,728 observations, no warnings.
**Say:** "One command applies the database migrations, loads the scene records, copies the station readings, runs 19
checks and starts the API. I ran it before, so this time it found nothing new."

- *Does a second run make duplicates?* No. A reading and a scene each have a natural key. DATA_MODEL.md 5.1 and 3.8.
- *What if a step fails?* It stops there with one line that says what to do. TRACEABILITY.md AC-37, and gap 13 for its limit.
- *Why PostgreSQL, if there was SQLite?* The existing SQLite store has no foreign keys or CHECK rules. I kept it and built
  the relational model beside it. ARCHITECTURE.md section 5, D1.

## 2. The overview (1 minute)

**Do:** look at the page that opened, `http://127.0.0.1:8765/app`. **Show:** the counts, the table of sources, and the
requests behind this view. Click "Open the JSON" on one of them. **Say:** "The page has no data of its own. Everything
comes from the read-only API, and it shows which requests it made."

- *Which other ways in are there?* Any program can use the same routes. API_REFERENCE.md section 3, or `/openapi.json`.
- *Can a visitor change data?* No: no writing route, and a read-only connection. ARCHITECTURE.md section 5, D3.
- *Whose data is it?* Public agencies and Copernicus. `docs/SOURCE_INVENTORY.md`, `docs/ACCESS_AND_ETHICS.md`.

## 3. The question the system was built for (3 minutes)

**Do:** open "Scenes" and set three filters, one after the other. **Show:** the number of scenes after each.

| Filter | Scenes left of 30 |
|---|---:|
| Tide: Falling | 9 |
| River discharge, tidally filtered: least 5000 m³/s | 5 |
| Automated checks: All passed | 2 |

**Say:** "Which scenes were taken on a falling tide, with at least 5,000 m³/s in the river, and pass the automated
checks? The 5,000 is a value I chose, not a definition of high water. Before, this meant opening 30 files and converting
units by hand."

- *How is "falling" decided?* From two readings three hours apart at a tide station. DATA_MODEL.md 3.12.
- *Why do 12 of the 30 fail the checks?* 6 only haze or sun glint, 3 only no wind reading, 3 both. REPORT_DRAFT.md section 7.
- *How do you know that the filter is right?* A test with known scenes, and one that expects these numbers from the 30 real
  ones. TRACEABILITY.md AC-13, and gap 11 for the limit.

## 4. One scene (2 minutes)

**Do:** click the scene of 2026-01-24 and scroll down. **Show:** the two pictures, each matched reading with its station and
its distance in minutes, the checks, and "Review by a person": what a person decided and when, or that nobody has yet. Last
come the two commands that record a review. They ask "What did you see?"; do not run them during the talk. **Say:** "One
picture maps a water index, the other shows which pixels were left out; neither is a photograph. The nearest reading is used,
never an estimate between two. The numbers from the image are only in the JSON. They are unvalidated proxies, and I draw no
conclusion from them."

- *How close must a reading be?* 10 minutes for water level, 60 for the others; else "not matched". DATA_MODEL.md 3.11.
- *Is it the same reading as under "Observations"?* It is the scene's own copy, from its record file. "Observations" has
  only the days that were loaded; the sample has 6 to 19 December 2026. DATA_MODEL.md 3.11.
- *What do the image numbers mean?* That is not established; the plan for it has not been run. `docs/VALIDATION_TARGET.md`.

## 5. One reading and its origin (2 minutes)

**Do:** open "Observations". It starts with the water level at Astoria. Click a row of the table. **Show:** the chart,
and under the table "Origin of the row": the value as sent and as stored, the run that stored it, and the provider's address
with its parameters, time and SHA-256. **Say:** "Each value keeps what the provider sent. It leads back to the run that stored
it, here the copy from the SQLite store, and by a hash to the provider's answer it was read from. The files themselves are not
in the sample; they are kept in archives of their own." (`docs/DATA_STORE.md`)

- *Is this table normalized?* Only to the first normal form, on purpose. DATA_MODEL.md 5.11 shows both designs.
- *What stops a wrong unit?* A foreign key on variable and unit together. DATA_MODEL.md 5.3.
- *Does it work with more data?* It was tried once with 7.3 million rows, by one user. ARCHITECTURE.md section 10.

## 6. The database refuses a bad value (1 minute)

**Do:** try to store a cloud cover of 150 % for one scene, then stop the system. The command takes back whatever it does.

```bash
psql "$(scripts/pg_local.sh url)" -c "BEGIN; UPDATE cei.scene SET cloud_cover_source_value = 150, cloud_cover_fraction = 1.5
  WHERE provider_scene_id = 'S2B_T10TDS_20260124T191811_L2A'; ROLLBACK;"
scripts/cei stop
```

**Show:** `violates check constraint "scene_cloud_cover_fraction_check"`; nothing was changed. **Say:** "The rule is in the
database, so it holds for every program, also for one with a mistake in it."

- *Which rules are there?* Keys, units, ranges, labels for synthetic data. DATA_MODEL.md sections 2, 3.11 and 5.8.
- *How do you know that they work?* Each bad row in a list must be refused by the named rule. TRACEABILITY.md FR-09.
- *Could this go on the internet?* Not as it is: it has no login. ARCHITECTURE.md sections 7 and 8.

## Good to know

- The sample has no crab survey, so that view says "No survey tows are stored", and the top of the page says "Satellite
  images: not built yet". Leave both out.
- If something does not work: `scripts/cei status` says what runs, and `scripts/cei start` can always be run again.

## With the full data on your own computer

Numbers of 2026-12-27. They grow with each daily update: say "about", and read the exact one from the screen. After an
update a start took about a minute (68 seconds that day), so run `scripts/cei start` once shortly before. Steps 3 and 4 stay as above.
The bad value of step 6 was refused on the full data too, on 2026-12-27.

| Step | What differs |
|---|---|
| 0 | `scripts/cei sample` refuses: a store is there. The first start, with installation: 15 minutes. |
| 1 | 7.35 million observations, **one warning**. A start with nothing new took 12 seconds. |
| 2 | 16 sources with rows, not 3. About 1,090 stations: each of the 972 survey tows counts as one. |
| 5 | About 262,000 rows since 2024, not 3,360. The provider's file is on this computer: `find data/raw -name "<SHA-256>*"`, in the folder of the repository, lists the file and a `.meta.json` with its address and time. |

**The warning,** `observation_values_outside_plausible_range`: "About 3,800 readings, 1 in 2,000, are outside the plausible
range. All are from the CMOP SATURN sensors; half are oxygen below zero, which cannot be right. They are kept as sent, and
flagged. Why the sensors report them was not examined." DATA_MODEL.md 3.2.

**"Satellite images"** is a link here. The page says 21 passed and 9 did not, step 3 says 18 and 12. Both are right: step 3
also asks for a wind reading, and three scenes fail only for that. The slideshow has the 21 without those that you rejected in
your review. Under the list, "Image rejected" is an automated check and "Rejected by a person" is you. The colours are an
uncalibrated proxy: describe the page, not the water.

**One more minute, if you like: "Crab survey".** 972 tows since 2003. In 2025: 42 tows, 7 of them without crab.

- *Is "no crab" a real zero?* Yes, if that day's catches are stored. DATA_MODEL.md 4.5.
- *Is the catch related to the river or the images?* Not examined, and not linked. REQUIREMENTS.md section 8.
