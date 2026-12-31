# Changelog

## v0.2.2 (2026-12-31)

1. **Fixed: normalize overwrote stored bars**: every raw file wrote to `year=YYYY/bars.parquet`, replacing what was there.
   - Symptom: a second download covering the same year silently deleted the bars from the first one.
   - Fix: new bars are merged with the existing year file, with one row per timestamp, sorted by `ts`. `instrument_id` is kept. Normalizing the same raw files again gives byte-identical Parquet.
   - When two downloads disagree on a minute, the newer download wins (Databento can correct data) and a warning logs how many bars differed.
   - New Parquet column `downloaded_at_ns` (int64) records which download each row came from, so processing order does not matter. It is the raw file's modified time, so preserve that time when copying raw files. Older Parquet files without the column still work and count as the oldest. `get_bars()` output does not change.

2. **Defensive: UTC label in `get_bars()`**: `ts` now goes through `pd.to_datetime(..., utc=True)` after the query. The new dtype test already passed without this change, so no bug was reproduced. Tested with Python 3.11.9, duckdb 1.5.6, pandas 3.0.6, pyarrow 26.0.0, numpy 2.4.6.

3. **Tests**:
   - Added merge tests that need no `.dbn` files, and a UTC dtype test.
   - The `has_real_data` skip marker now respects `EDGE_LAB_DATA_DIR`.
   - `test_rolls_detected` now counts rolls in 2019 to 2024 only. It expected exactly 24 rolls in all stored data, so it failed once 2026 bars were added.

## v0.2.1 (2026-12-25)

Patch release for `to_arrays()`. Output for `get_bars()` DataFrames is unchanged.

1. **Wrong `ts_ns` for some inputs**: the code assumed pandas stored microseconds and always multiplied by 1000.
   - Symptom: nanosecond timestamps silently overflowed int64 to a negative number, and second or millisecond timestamps came out too small. No error was raised. Timestamps without a timezone raised a `TypeError` in the `session_date` step.
   - Fix: convert to UTC (timestamps without a timezone are treated as UTC), then convert explicitly to nanoseconds with `.dt.as_unit("ns")`.

2. **Slow `session_date`**: the session date was computed row by row with `.apply`.
   - Symptom: `to_arrays()` took about 35 s on the full ES history (2.1M bars).
   - Fix: vectorized with the `.dt` accessor. The same call now takes about 0.55 s.

3. **Tests**: added synthetic tests for `ts_ns` with s, ms, us and ns timestamps, timestamps without a timezone, and the 18:00 ET session boundary.

## v0.2.0 (2026-10-22)

### MUST FIX (blocks Week 2)

1. **Data directory resolution**: `PROCESSED_DIR` no longer uses `Path(__file__).parents[2]` which breaks in non-editable installs. New resolution chain: explicit `data_dir` argument > `EDGE_LAB_DATA_DIR` env var > repo-relative fallback. `FileNotFoundError` names the env var.

2. **Timezone determinism**: DuckDB connections now force `SET TimeZone = 'UTC'`. `get_bars()` returns UTC timestamps regardless of machine timezone. Previously returned local-zone timestamps (hour 9 on ET machines, hour 13 on UTC machines).

3. **Contract rolls**:
   - Switched from `.c.0` (calendar roll) to `.v.0` (volume roll) symbology. Fixes 0-bar gap on every quarterly expiry Friday (23 missing trading days).
   - `normalize.py` now keeps `instrument_id` through to Parquet.
   - Quality report includes roll dates, old/new instrument IDs, and price jumps.

4. **`to_arrays()` contract for C++ engine**: Now returns `ts_ns` (int64 nanoseconds since epoch UTC), `open/high/low/close/volume` (float64), `instrument_id` (int64), `session_date` (int32 YYYYMMDD, CME convention: bars at/after 18:00 ET belong to next day). All C-contiguous.

### SHOULD FIX

5. **Out-of-order check**: Now checks physical Parquet file order instead of post-`ORDER BY` order. Added test with swapped-row fixture.

6. **Half-day dates**: `QualityReport.half_day_dates` stores the actual dates. Test asserts 2023-11-24 (Black Friday) is flagged.

7. **Synthetic test fixtures**: 21 tests run against `tmp_path` Parquet fixtures without real data. Real-data tests marked `@has_real_data` and skip when data is absent.

8. **SQL injection prevention**: Queries use DuckDB `$param` placeholders instead of f-strings. Symbol validated against allowlist (`ES`, `NQ`).

### NITS

- Queries now include a `year` predicate for real Hive partition pruning.
- README and CLAUDE.md updated to match code (UTC timestamps, `.v.0` symbology, `EDGE_LAB_DATA_DIR`, `instrument_id`).
- `.claude/settings.local.json` removed from git and added to `.gitignore`.
- README notes that Databento's `end` is exclusive (last day is 2024-12-30, not 2024-12-31).

## v0.1.0 (2026-10-17)

Initial release: Databento ingest, Parquet normalization, DuckDB query, quality checks, 14 tests passing.
