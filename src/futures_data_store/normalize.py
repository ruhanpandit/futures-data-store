"""Convert raw Databento .dbn.zst files to partitioned Parquet.

Output layout:
    data/processed/{symbol}/year={YYYY}/bars.parquet

Timestamps are stored in UTC. Conversion to America/New_York
happens at query time (query.py), keeping the stored data unambiguous
across DST transitions.

Each year file is merged with what is already on disk, never replaced.
When two downloads disagree on the same minute, the newer download wins,
because Databento can correct data after the fact. The downloaded_at_ns
column records which download each row came from, so the result does not
depend on the order in which raw files are processed.
"""

import logging
import os
import re
from pathlib import Path

import databento as db
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from futures_data_store.paths import resolve_data_dir, resolve_raw_dir

logger = logging.getLogger(__name__)

# Map raw filenames back to clean symbol names
# ES_v_0_2019-01-01_2024-12-31.dbn.zst --> ES
# ES_c_0_2019-01-01_2024-12-31.dbn.zst --> ES (legacy)
FILENAME_PATTERN = re.compile(r"^([A-Z]+)_[cv]_0_")

VALUE_COLS = ["open", "high", "low", "close", "volume", "instrument_id"]

# Fixed schema so a merged file has the same column types as a fresh one
BARS_SCHEMA = pa.schema([
    ("ts", pa.timestamp("ns", tz="UTC")),
    ("open", pa.float64()),
    ("high", pa.float64()),
    ("low", pa.float64()),
    ("close", pa.float64()),
    ("volume", pa.uint64()),
    ("instrument_id", pa.uint32()),
    ("downloaded_at_ns", pa.int64()),
])


def _extract_symbol(filename: str) -> str:
    """Extract symbol name (ES, NQ) from raw filename."""
    match = FILENAME_PATTERN.match(filename)
    if not match:
        raise ValueError(f"Cannot extract symbol from filename: {filename}")
    return match.group(1)


def merge_bars(existing: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Combine two sets of bars into one row per minute, sorted by ts.

    The row with the larger downloaded_at_ns wins, whichever argument it is
    in. Rows without downloaded_at_ns (files written before v0.2.2) count as
    the oldest.
    """
    frames = [
        df if "downloaded_at_ns" in df.columns else df.assign(downloaded_at_ns=0)
        for df in (existing, new)
    ]
    # Give ts one exact dtype first: mixing units or UTC objects makes concat
    # fall back to slow object dtype
    frames = [
        df.assign(ts=pd.to_datetime(df["ts"], utc=True).dt.as_unit("ns")) for df in frames
    ]
    combined = pd.concat(frames, ignore_index=True)

    distinct = combined.drop_duplicates(["ts", *VALUE_COLS])
    conflicts = int(distinct["ts"].duplicated().sum())
    if conflicts:
        logger.warning(
            "  %d overlapping bars differ between downloads, kept the newer ones", conflicts
        )

    # VALUE_COLS only break ties between downloads with the same timestamp,
    # so the winner never depends on argument order
    combined = combined.sort_values(["ts", "downloaded_at_ns", *VALUE_COLS])
    return combined.drop_duplicates("ts", keep="last")[BARS_SCHEMA.names].reset_index(drop=True)


def write_year(out_path: Path, new: pd.DataFrame) -> int:
    """Merge new bars into a year file, creating it if needed.

    Returns the number of rows in the resulting file.
    """
    existing = new.iloc[:0]
    if out_path.exists():
        # ParquetFile reads only this file; pq.read_table could also add a
        # year column taken from the year=YYYY directory name
        with pq.ParquetFile(out_path) as f:
            existing = f.read().to_pandas()
    merged = merge_bars(existing, new)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(merged, schema=BARS_SCHEMA, preserve_index=False)
    # Drop pandas metadata so equal bars always give equal bytes
    table = table.replace_schema_metadata(None)
    # Write to a temp file first so a crash cannot destroy the existing bars
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    pq.write_table(table, tmp_path)
    os.replace(tmp_path, out_path)
    return len(merged)


def normalize_file(raw_path: Path, output_dir: Path | None = None) -> list[Path]:
    """Merge a single .dbn.zst file into the partitioned Parquet files.

    The raw file's modified time is used as its download time, because the
    file itself does not record one.

    Returns list of written Parquet file paths.
    """
    if output_dir is None:
        output_dir = resolve_data_dir("processed")
    symbol = _extract_symbol(raw_path.name)
    logger.info("Normalizing %s from %s ...", symbol, raw_path.name)

    # Read raw Databento file into a DataFrame
    store = db.DBNStore.from_file(str(raw_path))
    df = store.to_df()

    logger.info("  Raw rows: %d", len(df))

    # The index is the timestamp (ts_event). Move it to a column.
    df = df.reset_index()
    df = df.rename(columns={"ts_event": "ts"})

    # Keep OHLCV bars + instrument_id (needed for contract roll detection)
    keep_cols = ["ts", "open", "high", "low", "close", "volume", "instrument_id"]
    df = df[keep_cols]

    # Ensure timestamps are UTC
    if df["ts"].dt.tz is None:
        df["ts"] = df["ts"].dt.tz_localize("UTC")

    df["downloaded_at_ns"] = raw_path.stat().st_mtime_ns

    # Partition by year
    df["year"] = df["ts"].dt.year

    written: list[Path] = []
    for year, group in df.groupby("year"):
        out_path = output_dir / symbol / f"year={year}" / "bars.parquet"

        # Drop the year column before writing (it's encoded in the path)
        n_rows = write_year(out_path, group.drop(columns=["year"]))

        logger.info("  Wrote %s (%d new rows, %d total)", out_path, len(group), n_rows)
        written.append(out_path)

    return written


def normalize_all(
    raw_dir: Path | None = None,
    output_dir: Path | None = None,
) -> list[Path]:
    """Normalize all .dbn.zst files in the raw directory."""
    if raw_dir is None:
        raw_dir = resolve_raw_dir()
    raw_files = sorted(raw_dir.glob("*.dbn.zst"))
    if not raw_files:
        raise FileNotFoundError(f"No .dbn.zst files found in {raw_dir}")

    all_written: list[Path] = []
    for raw_path in raw_files:
        all_written.extend(normalize_file(raw_path, output_dir))

    logger.info("Normalization complete: %d Parquet files written", len(all_written))
    return all_written


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    paths = normalize_all()
    print(f"\nWrote {len(paths)} Parquet file(s):")
    for p in paths:
        print(f"  {p}")
