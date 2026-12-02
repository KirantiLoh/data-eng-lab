"""Stage h1 (Bootstrap load): black-box checks. Don't edit; CI runs this copy.

The fixture checks run everywhere. The real-dump checks run only on your laptop:
    HARVEST_FULL=1 HARVEST_DUMP=~/data/arxiv/arxiv-metadata-oai-snapshot.json \
        uv run --project stages pytest stages -k h1 -v
"""
import json
import os
import resource
import shutil
import subprocess
import time
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.types import DateType, IntegerType, ListType, LongType, StringType, TimestamptzType

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "papers.jsonl"
FULL = os.environ.get("HARVEST_FULL") == "1"
DUMP = Path(os.path.expanduser(os.environ.get("HARVEST_DUMP", "~/data/arxiv/arxiv-metadata-oai-snapshot.json")))
INT = (IntegerType, LongType)

CLEAN_SCHEMA = {
    "line_no": INT,
    "id": (StringType,),
    "title": (StringType,),
    "authors": (StringType,),
    "categories": (ListType,),
    "primary_category": (StringType,),
    "abstract": (StringType,),
    "doi": (StringType,),
    "first_submitted": (TimestamptzType,),
    "latest_version": INT,
    "update_date": (DateType,),
}
REQUIRED_CLEAN = set(CLEAN_SCHEMA) - {"doi"}
REASONS = {"bad_json", "missing_field", "bad_id", "bad_value", "duplicate_id"}


# ---------- helpers ----------

def harvest(*args, timeout=600):
    """Run `uv run --project harvest harvest <args>` from the repo root, as the contract says."""
    if not (REPO / "harvest" / "pyproject.toml").exists():
        pytest.fail("harvest/pyproject.toml does not exist yet (brief, step 2)")
    cmd = ["uv", "run", "--project", str(REPO / "harvest"), "harvest", *map(str, args)]
    p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        tail = "\n".join((p.stdout + p.stderr).strip().splitlines()[-25:])
        pytest.fail(f"`harvest {' '.join(map(str, args))}` exited {p.returncode}:\n{tail}")
    return p


def catalog(wh: Path) -> SqlCatalog:
    db = wh / "catalog.db"
    assert db.exists(), f"no catalog at {db}: the SQLite catalog must live at <warehouse>/catalog.db"
    return SqlCatalog("harvest", uri=f"sqlite:///{db}", warehouse=f"file://{wh}")


def table(wh: Path, name: str):
    cat = catalog(wh)
    assert cat.table_exists(name), f"table {name} not found in catalog 'harvest' (found: {all_tables(cat)})"
    return cat.load_table(name)


def all_tables(cat):
    return [".".join(t) for ns in cat.list_namespaces() for t in cat.list_tables(ns)]


def rows(wh: Path, name: str) -> list[dict]:
    return table(wh, name).scan().to_arrow().to_pylist()


def lines_of(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    parts = text.split("\n")
    return parts[:-1] if text.endswith("\n") else parts


def count_lines(path: Path) -> int:
    n, last = 0, b"\n"
    with open(path, "rb") as f:
        while chunk := f.read(1 << 24):
            n += chunk.count(b"\n")
            last = chunk[-1:]
    return n + (last != b"\n")


def norm(r: dict) -> dict:
    """Make a clean row comparable with the expected JSON."""
    out = {}
    for k in CLEAN_SCHEMA:
        v = r.get(k)
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


def contents(wh: Path):
    clean = sorted((norm(r) for r in rows(wh, "clean.papers")), key=lambda r: r["line_no"])
    quar = sorted(((r["line_no"], r["reason"], r["line"]) for r in rows(wh, "clean.papers_quarantine")))
    return clean, quar


def expected(name):
    return [json.loads(l) for l in lines_of(HERE / "fixtures" / name)]


@pytest.fixture(scope="module")
def wh(tmp_path_factory):
    """Load the fixture once: load-raw, then build-clean."""
    wh = tmp_path_factory.mktemp("warehouse")
    src = tmp_path_factory.mktemp("src") / "papers.jsonl"
    shutil.copy(FIXTURE, src)
    harvest("load-raw", "--source", src, "--warehouse", wh)
    harvest("build-clean", "--warehouse", wh)
    return wh


# ---------- fixture checks (CI) ----------

def test_h1_raw_keeps_every_line(wh):
    want = lines_of(FIXTURE)
    got = sorted((r["line_no"], r["line"]) for r in rows(wh, "raw.arxiv_lines"))
    assert len(got) == len(want), f"raw.arxiv_lines has {len(got)} rows, the file has {len(want)} lines"
    assert [n for n, _ in got] == list(range(1, len(want) + 1)), "line_no must be 1..N, once each"
    for (n, line), w in zip(got, want):
        assert line == w, f"line {n} was changed on the way into raw: {line[:80]!r} != {w[:80]!r}"


def test_h1_raw_schema(wh):
    s = table(wh, "raw.arxiv_lines").schema()
    names = {f.name: f for f in s.fields}
    for col, types in {"line_no": INT, "line": (StringType,)}.items():
        assert col in names, f"raw.arxiv_lines needs a `{col}` column"
        assert isinstance(names[col].field_type, types), f"raw.arxiv_lines.{col} is {names[col].field_type}"


def test_h1_clean_schema(wh):
    s = table(wh, "clean.papers").schema()
    names = {f.name: f for f in s.fields}
    for col, types in CLEAN_SCHEMA.items():
        assert col in names, f"clean.papers needs a `{col}` column"
        ft = names[col].field_type
        assert isinstance(ft, types), f"clean.papers.{col} is {ft}, expected {[t.__name__ for t in types]}"
    assert isinstance(names["categories"].field_type.element_type, StringType), "categories must be list<string>"


def test_h1_clean_values(wh):
    got = {r["id"]: norm(r) for r in rows(wh, "clean.papers")}
    want = {r["id"]: r for r in expected("expected_clean.jsonl")}
    assert sorted(got) == sorted(want), f"clean ids differ.\n  missing: {sorted(set(want) - set(got))}\n  extra: {sorted(set(got) - set(want))}"
    for pid, w in want.items():
        for k, v in w.items():
            assert got[pid][k] == v, f"{pid}.{k}: got {got[pid][k]!r}, expected {v!r}"


def test_h1_quarantine_reasons(wh):
    s = {f.name for f in table(wh, "clean.papers_quarantine").schema().fields}
    assert {"line_no", "line", "reason"} <= s, f"clean.papers_quarantine needs line_no, line, reason (has {sorted(s)})"
    got = {r["line_no"]: r for r in rows(wh, "clean.papers_quarantine")}
    want = {r["line_no"]: r["reason"] for r in expected("expected_quarantine.jsonl")}
    assert all(r["reason"] in REASONS for r in got.values()), f"reason must be one of {sorted(REASONS)}"
    assert sorted(got) == sorted(want), f"quarantined lines differ.\n  missing: {sorted(set(want) - set(got))}\n  extra: {sorted(set(got) - set(want))}"
    src = lines_of(FIXTURE)
    for n, reason in want.items():
        assert got[n]["reason"] == reason, f"line {n}: reason {got[n]['reason']!r}, expected {reason!r}"
        assert got[n]["line"] == src[n - 1], f"line {n}: quarantine must keep the original line verbatim"


def test_h1_nothing_lost(wh):
    raw = {r["line_no"] for r in rows(wh, "raw.arxiv_lines")}
    clean = [r["line_no"] for r in rows(wh, "clean.papers")]
    quar = [r["line_no"] for r in rows(wh, "clean.papers_quarantine")]
    assert len(clean) == len(set(clean)) and len(quar) == len(set(quar)), "a line_no appears twice"
    assert not set(clean) & set(quar), f"lines both clean and quarantined: {sorted(set(clean) & set(quar))}"
    assert set(clean) | set(quar) == raw, f"lines in raw but in neither table: {sorted(raw - set(clean) - set(quar))}"


def test_h1_clean_is_partitioned(wh):
    spec = table(wh, "clean.papers").spec()
    assert spec.fields, "clean.papers has no partition spec. Pick one and explain it in answers/h1.md"


def test_h1_clean_rebuilds_from_raw_alone(tmp_path):
    """Derived data can be re-created from the system of record: here, raw."""
    src = tmp_path / "src" / "papers.jsonl"
    src.parent.mkdir()
    shutil.copy(FIXTURE, src)
    wh = tmp_path / "warehouse"
    harvest("load-raw", "--source", src, "--warehouse", wh)
    src.unlink()  # the dump is gone: build-clean may read only raw
    harvest("build-clean", "--warehouse", wh)
    first = contents(wh)
    harvest("build-clean", "--warehouse", wh)
    assert contents(wh) == first, "a second build-clean changed clean.papers or the quarantine (did it append?)"


# ---------- real-dump checks (laptop only) ----------

full = pytest.mark.skipif(not FULL, reason="set HARVEST_FULL=1 (and HARVEST_DUMP) to run against the real Kaggle dump")


@full
def test_h1_dump_shape():
    """Run this before writing code: does the fixture look like the real dump?"""
    assert DUMP.exists(), f"no dump at {DUMP}; set HARVEST_DUMP"
    with open(DUMP, encoding="utf-8") as f:
        first = json.loads(f.readline())
    fixture_keys = set(json.loads(lines_of(FIXTURE)[0]))
    assert set(first) == fixture_keys, (
        f"the dump's keys differ from the fixture's. Tell Claude; the contract needs fixing.\n"
        f"  only in dump: {sorted(set(first) - fixture_keys)}\n  only in fixture: {sorted(fixture_keys - set(first))}")
    v = first["versions"][0]
    assert set(v) >= {"version", "created"}, f"versions[0] looks like {v}"
    parsedate_to_datetime(v["created"])
    date.fromisoformat(first["update_date"])
    print(f"\nfirst record: id={first['id']} created={v['created']!r} update_date={first['update_date']!r}")


@full
def test_h1_full_dump(tmp_path):
    assert DUMP.exists(), f"no dump at {DUMP}; set HARVEST_DUMP"
    n = count_lines(DUMP)
    wh = tmp_path / "warehouse"
    t0 = time.monotonic()
    harvest("load-raw", "--source", DUMP, "--warehouse", wh, timeout=3 * 3600)
    t1 = time.monotonic()
    harvest("build-clean", "--warehouse", wh, timeout=3 * 3600)
    t2 = time.monotonic()
    peak_gib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 2**20
    raw = table(wh, "raw.arxiv_lines").scan(selected_fields=("line_no",)).to_arrow().num_rows
    clean = table(wh, "clean.papers").scan(selected_fields=("line_no",)).to_arrow().num_rows
    quar = table(wh, "clean.papers_quarantine").scan(selected_fields=("line_no",)).to_arrow().num_rows
    print(f"\nlines={n:,} raw={raw:,} clean={clean:,} quarantine={quar:,} "
          f"load-raw={t1 - t0:.0f}s build-clean={t2 - t1:.0f}s peak RSS={peak_gib:.2f} GiB")
    assert raw == n, f"raw has {raw:,} rows, the dump has {n:,} lines"
    assert clean + quar == raw, f"clean {clean:,} + quarantine {quar:,} != raw {raw:,}"
    assert quar <= raw // 100, f"{quar:,} quarantined (>1%): check your rules against a few quarantined lines"
    assert peak_gib < 3.0, f"peak memory {peak_gib:.2f} GiB, limit 3 GiB (WSL has 6 GB): don't hold the whole dump in memory"
