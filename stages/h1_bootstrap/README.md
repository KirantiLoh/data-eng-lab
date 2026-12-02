# Stage h1: Bootstrap load

> **Harvest, week 1** · lesson 0001 · one weekend build block (4–5 h)
>
> Answers question 4: *the logic changes, so how do you reprocess?* Keep the source exactly as it came in, and make everything else rebuildable from it.

## Your task

Harvest keeps a correct copy of all of arXiv's metadata. Before the nightly increments (h2), it needs a starting point: the Kaggle snapshot, about 2.9 million papers in one JSON-lines file (that figure is from memory; the full-dump check prints the real one).

Write a Python command-line tool, `harvest`, with two subcommands:

- `load-raw` copies every line of the dump, **unchanged**, into an Iceberg table `raw.arxiv_lines`.
- `build-clean` reads **only** that raw table and splits every line into exactly one of two tables: `clean.papers` (typed, validated, one row per paper) or `clean.papers_quarantine` (the original line plus a reason code).

No line is ever dropped. `clean` is derived data, so you can delete it and rebuild it from `raw` at any time, even after the dump file is gone.

When you finish, every h1 check passes, and `answers/h1.md` explains your choices.

## Before you start (once)

1. **Get the dump.** Sign in to Kaggle (free), open [Cornell-University/arxiv](https://www.kaggle.com/datasets/Cornell-University/arxiv), and download it (the Download button gives you a zip). Unzip it onto the **Linux disk**, not `/mnt/c`:

   ```bash
   mkdir -p ~/data/arxiv
   unzip /mnt/c/Users/Acer/Downloads/<the zip>.zip -d ~/data/arxiv
   ls -lh ~/data/arxiv        # expect arxiv-metadata-oai-snapshot.json
   ```

   Write down the file size and the dataset's "Updated" date from the Kaggle page. They go in your answers.
2. **Look at a record.** Run `head -n 1 ~/data/arxiv/arxiv-metadata-oai-snapshot.json | python3 -m json.tool`. Compare it with line 1 of `stages/h1_bootstrap/fixtures/papers.jsonl`.
3. **Check the fixture against the real dump**, before you write any code:

   ```bash
   HARVEST_FULL=1 uv run --project stages pytest stages -k dump_shape -s
   ```

   If `test_h1_dump_shape` fails, the contract below is wrong, not you: tell Claude.

## Steps

Work through these in order. Each step names the checks it turns green. Run `uv run --project stages pytest stages -v` from the repo root after each one.

| # | Do this | Turns green |
|---|---|---|
| 1 | Run the shape check above. | `test_h1_dump_shape` |
| 2 | Create the `harvest/` uv project with a `harvest` command and the two subcommands. They can do nothing yet. The checks now fail on missing tables instead of a missing project. | (none yet) |
| 3 | `load-raw`: write every line of `--source` into `raw.arxiv_lines`. | `test_h1_raw_keeps_every_line`, `test_h1_raw_schema` |
| 4 | `build-clean`: create `clean.papers` with the columns in the contract. | `test_h1_clean_schema` |
| 5 | Apply the rules. Valid lines go to `clean.papers`, the rest to `clean.papers_quarantine` with a reason. | `test_h1_clean_values`, `test_h1_quarantine_reasons`, `test_h1_nothing_lost` |
| 6 | Choose a partitioning for `clean.papers`. | `test_h1_clean_is_partitioned` |
| 7 | Make `build-clean` replace its output rather than add to it, and read nothing but `raw`. | `test_h1_clean_rebuilds_from_raw_alone` |
| 8 | Run both commands on the real dump (see "Real-dump check" below). | `test_h1_full_dump` |
| 9 | Query `clean.papers` and the raw JSON file with DuckDB for review question 3. Fill in `answers/h1.md`. | (reviewed by Claude) |
| 10 | Commit, push, and wait for CI to go green. Paste the commit link into lesson 0001's **Submit h1** box. | (reviewed by Claude) |

## Contract

### Commands

Run from the repo root:

```bash
uv run --project harvest harvest load-raw --source <file.jsonl> --warehouse <dir>
uv run --project harvest harvest build-clean --warehouse <dir>
```

Both create `<dir>` if it's missing. Exit 0 on success, even when some lines are quarantined.

### Catalog

A PyIceberg **SQL catalog named `harvest`**, stored in SQLite at `<dir>/catalog.db`, with table data under `<dir>` (`warehouse=file://<absolute dir>`). The checks open it like this:

```python
SqlCatalog("harvest", uri=f"sqlite:///{dir}/catalog.db", warehouse=f"file://{dir}")
```

Partitioned writes with transforms such as `year(...)` need PyIceberg's `pyiceberg-core` extra: `pyiceberg[sql-sqlite,pyarrow,pyiceberg-core]`.

### `raw.arxiv_lines` (written by `load-raw`; each run replaces it)

| Column | Type | Meaning |
|---|---|---|
| `line_no` | int or long | 1 for the first line of the file, then 2, 3, … |
| `line` | string | The line's exact text, without its `\n` |

Extra columns (for example `source_file`, `loaded_at`) are fine. A **line** is the text between two `\n` characters. A final `\n` does not start an extra empty line. A blank line in the middle of the file is still a line.

### `clean.papers` (written by `build-clean`; each run replaces it)

| Column | Type | Rule |
|---|---|---|
| `line_no` | int or long | The raw line it came from |
| `id` | string | As given, e.g. `0704.0001` or `hep-th/9901001` |
| `title` | string | Whitespace collapsed: every run of spaces, tabs and newlines becomes one space, ends trimmed |
| `authors` | string | The `authors` string, whitespace collapsed |
| `categories` | list&lt;string&gt; | `categories` split on whitespace, in order |
| `primary_category` | string | The first of `categories` |
| `abstract` | string | Whitespace collapsed |
| `doi` | string, nullable | Whitespace collapsed; null when missing or empty |
| `first_submitted` | timestamptz | The earliest `versions[].created`, in UTC |
| `latest_version` | int or long | The largest N among `versions[].version` (`"v7"` → 7) |
| `update_date` | date | `update_date` |

Extra columns are fine. The table must have a **partition spec** (your choice).

### `clean.papers_quarantine` (written by `build-clean`; each run replaces it)

| Column | Type | Meaning |
|---|---|---|
| `line_no` | int or long | The raw line |
| `line` | string | The raw line, verbatim |
| `reason` | string | One of the codes below |

### Rules, checked in this order (the first that applies wins)

| Reason | When |
|---|---|
| `bad_json` | The line is not a JSON object: blank, truncated, an array, … |
| `missing_field` | `id`, `title`, `authors`, `categories`, `abstract` or `update_date` is absent, null, or empty after collapsing whitespace; or `versions` is not a non-empty list |
| `bad_id` | `id` matches neither `^\d{4}\.\d{4,5}$` (new style) nor `^[a-z][a-z-]*(\.[A-Z]{2})?/\d{7}$` (old style) |
| `bad_value` | A `versions[].created` is not an RFC 2822 date such as `Mon, 2 Apr 2007 19:18:42 GMT`, a `versions[].version` is not `v` + a number, or `update_date` is not `YYYY-MM-DD` |
| `duplicate_id` | An earlier line (lower `line_no`) with the same `id` already made it into `clean.papers` |

Every raw line ends up in exactly one of the two tables. Unknown extra keys in a record are ignored.

### The fixture

`fixtures/papers.jsonl` has 23 lines. Lines 1, 2, 3, 5, 7 and 9 are real arXiv records (from arXiv's OAI-PMH `arXivRaw` feed, reshaped like the Kaggle file). Line 21 is made up. The rest are broken on purpose, one or more per reason. `fixtures/expected_clean.jsonl` and `fixtures/expected_quarantine.jsonl` are the answers.

## The checks

| Check | What it verifies | If it fails |
|---|---|---|
| `test_h1_dump_shape` (laptop) | The real dump's first record has exactly the fixture's keys, and its dates parse | The contract is out of date: tell Claude |
| `test_h1_raw_keeps_every_line` | One raw row per line, `line_no` 1..N, the text byte-for-byte equal | A reader that skips blank lines, strips whitespace, or re-serialises JSON |
| `test_h1_raw_schema` | `line_no` and `line` exist with the right types | Column names or types |
| `test_h1_clean_schema` | Every contract column exists with the right type; `categories` is a list of strings | The message names the column |
| `test_h1_clean_values` | The 8 clean rows equal `expected_clean.jsonl`, field by field | The message names the paper and the field. Usually whitespace, time zone, or version parsing |
| `test_h1_quarantine_reasons` | The 15 quarantined lines, their reasons, and their verbatim text | Rule order, or the duplicate rule |
| `test_h1_nothing_lost` | clean + quarantine = raw, with no overlap | A line went to both tables, or to neither |
| `test_h1_clean_is_partitioned` | `clean.papers` has a partition spec | Add one |
| `test_h1_clean_rebuilds_from_raw_alone` | With the source file deleted, `build-clean` still works, and running it twice changes nothing | It reads the dump, or appends instead of replacing |
| `test_h1_full_dump` (laptop) | On the real dump: raw rows = lines, clean + quarantine = raw, at most 1% quarantined, peak memory under 3 GiB | Read the printed numbers. Over 1%? Look at a few quarantined lines. Memory? Don't hold the whole file at once |

### Real-dump check (laptop only)

The two real-dump checks skip in CI. On your laptop:

```bash
HARVEST_FULL=1 HARVEST_DUMP=~/data/arxiv/arxiv-metadata-oai-snapshot.json \
  uv run --project stages pytest stages -k full_dump -v -s
```

It loads the whole dump into a temporary warehouse and prints the counts, run times and peak memory. Expect it to take tens of minutes. Copy the printed line into your answers.

## Rules

- Your code goes in `harvest/`. **Don't edit `stages/`**: CI runs the published copy.
- Write it by hand, with no AI autocomplete. Any libraries are fine (DuckDB, PyArrow, Polars, plain `json`…).
- The dump and your warehouses stay out of git and on the Linux disk. `.gitignore` already covers `data/` and `warehouse/`.

## Review questions (`answers/h1.md`)

1. **(DDIA ch. 1, "Systems of Record and Derived Data")** Which of your three tables is the system of record inside Harvest, and which are derived? What does `test_h1_clean_rebuilds_from_raw_alone` prove, in the book's terms? Why store raw lines verbatim instead of parsed JSON?
2. Which partitioning did you choose for `clean.papers`? How many partitions does it make on the real dump, which queries does it speed up, and what would go wrong if you partitioned by `id` or by `primary_category` instead?
3. **(DDIA ch. 4, "Column-Oriented Storage")** With DuckDB, count papers per year whose primary category is `cs.LG`, once from `clean.papers` and once straight from the JSON file (`read_json`). Paste both queries and timings, and explain the difference using the chapter.
4. Suppose `load-raw` crashes at line 2,000,000. What is in `raw.arxiv_lines` afterwards, and what does a rerun do? (h2 and h3 fix this properly. Describe what happens today, honestly.)
5. Paste the real-dump numbers: the Kaggle "Updated" date and file size, lines, clean, quarantine count by reason, run times, peak memory.
6. DDIA ch. 4 splits a modern warehouse into a storage format, a table format, a catalog and a query engine. Name the tool you used for each, and one managed cloud equivalent of each.

## Grading

Checks 60% · explaining the concepts 25% · design 15%. For design, Claude looks at whether you stream the dump instead of loading it whole, whether raw stays untouched, whether load and clean are clearly separate steps, and whether the rules live in one readable place.
