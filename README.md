# data-eng-lab

Three data pipelines, hand-written stage by stage, each ending with a stage that breaks it on purpose to prove the data stays correct.

| Project | Kind | Source → sink |
|---|---|---|
| `harvest/` | Batch | arXiv metadata (Kaggle snapshot + nightly OAI-PMH) → Iceberg → dbt marts |
| `pulse/` | Streaming | Bluesky Jetstream → Go producer → Redpanda → Quix Streams → Iceberg |
| `mirror/` | Change data capture | Postgres → Debezium → Redpanda → Iceberg upserts and deletes |

Every stage answers at least one of five questions: what happens if it **runs twice**, **crashes halfway**, sees **changed upstream records**, needs **reprocessing**, or **silently stops**?

## Start here

**Current stage: h1 Bootstrap load.** Read [`stages/h1_bootstrap/README.md`](stages/h1_bootstrap/README.md): the task, one-time setup, steps that each turn a check green, the contract, what each check means, and the review questions.

## How the stages work

This repo works like a "build your own X" course. Each stage is published under `stages/` the week before it starts: a brief (`README.md`) and black-box checks (fixtures, expected outputs, invariants such as "a second run changes nothing"). The checks never show an implementation.

Every push runs all published checks in GitHub Actions. Checks that need the real dataset or the local Docker stack skip in CI and run on the laptop with an environment flag, as each brief explains.

```bash
uv run --project stages pytest stages -v      # all published checks
```

**Don't edit `stages/`.** Written answers for each stage go in `answers/<stage>.md`.

## Layout

```
stages/        published briefs + checks (read-only)
harvest/       batch project (you create it in h1)
pulse/         streaming project (from p1)
mirror/        CDC project (from m1)
answers/       answers/<stage>.md, one per stage
compose.yaml   shared Docker stack, added when a stage first needs it
```

All code outside `stages/` is written by hand, without AI autocomplete.
