"""Tests for merging bars into year files. No .dbn files needed."""

import pandas as pd
import pyarrow.parquet as pq
import pytest

from futures_data_store.normalize import merge_bars, write_year

from .conftest import _make_rth_bars

OLDER, NEWER = 1_000, 2_000


@pytest.fixture
def downloads():
    """Two downloads of the same day that overlap on minutes 100 to 199.

    older: minutes 0 to 199. newer: minutes 100 to 389, with one corrected
    close (minute 150) and a different instrument_id on every row.
    """
    day = _make_rth_bars("2026-12-08", instrument_id=100)
    older = day.iloc[:200].assign(downloaded_at_ns=OLDER)
    newer = day.iloc[100:].assign(downloaded_at_ns=NEWER, instrument_id=200)
    newer.loc[150, "close"] += 5.0
    return older, newer


def _write(path, *frames):
    for df in frames:
        write_year(path, df)
    with pq.ParquetFile(path) as f:
        return f.read().to_pandas()


def test_merge_order_does_not_matter(tmp_path, downloads):
    """Either run order must produce byte-identical files, even with conflicts."""
    older, newer = downloads
    a, b = tmp_path / "a" / "bars.parquet", tmp_path / "b" / "bars.parquet"
    _write(a, older, newer)
    _write(b, newer, older)
    assert a.read_bytes() == b.read_bytes()


def test_merge_no_duplicates_and_sorted(tmp_path, downloads):
    """One row per minute, in time order, even if the input is shuffled."""
    older, newer = downloads
    out = _write(tmp_path / "bars.parquet", older, newer.sample(frac=1, random_state=0))
    assert len(out) == 390
    assert out["ts"].is_unique
    assert out["ts"].is_monotonic_increasing
    assert str(merge_bars(out, newer)["ts"].dtype) == "datetime64[ns, UTC]"


def test_merge_keeps_existing_rows_outside_overlap(tmp_path, downloads):
    """Regression: a second download used to replace the whole year file."""
    older, newer = downloads
    out = _write(tmp_path / "bars.parquet", older, newer)
    pd.testing.assert_frame_equal(out.iloc[:100], older.iloc[:100], check_dtype=False)


def test_merge_newer_download_wins(downloads):
    """In the overlap the newer row wins as a whole, including instrument_id."""
    older, newer = downloads
    for out in (merge_bars(older, newer), merge_bars(newer, older)):
        assert out.loc[150, "close"] == newer.loc[150, "close"]
        assert (out["instrument_id"].iloc[:100] == 100).all()
        assert (out["instrument_id"].iloc[100:] == 200).all()


def test_merge_equal_download_times_ignores_order(downloads):
    """With equal download times the winner is still independent of order."""
    older, newer = downloads
    older = older.assign(downloaded_at_ns=NEWER)
    pd.testing.assert_frame_equal(merge_bars(older, newer), merge_bars(newer, older))


def test_merge_pre_v022_file_counts_as_oldest(tmp_path, downloads):
    """Files without downloaded_at_ns still merge, and lose any conflict."""
    older, newer = downloads
    path = tmp_path / "bars.parquet"
    older.drop(columns="downloaded_at_ns").to_parquet(path, index=False)
    out = _write(path, newer)
    assert len(out) == 390
    assert out.loc[150, "close"] == newer.loc[150, "close"]


def test_write_same_bars_twice_is_byte_identical(tmp_path, downloads):
    """Merging the same download again must not change the file."""
    older, _ = downloads
    path = tmp_path / "year=2026" / "bars.parquet"
    _write(path, older)
    once = path.read_bytes()
    _write(path, older)
    assert path.read_bytes() == once
