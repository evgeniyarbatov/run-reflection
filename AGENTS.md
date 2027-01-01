# run-reflection

## Project purpose

Enrich the experience of running — not Strava captions. A linear pipeline turns GPX exports into a private journal reflection: multiple lenses that disagree, tensions between them, and one line to carry. See `ROADMAP.md` for north star and evolution plan.

## Key conventions

- **City boundary**: controlled by `BOUNDARY_POLY` in the Makefile (default `osm/ho-chi-minh-city.poly`). Switch cities via the polygon file, not by renaming pipeline outputs.
- **City OSM artifacts**: generic `city` names (`osm/city.osm.pbf`, `osm/city.osm`). Built with `make country` then `make city`.
- **Scripts run from repo root** as modules: `make <target>` or `.venv/bin/python -m scripts.<module>`.
- **Activity payload**: each run is a JSON file in `data/activities/` enriched in place by later steps. Earlier sources (`data/raw`) are not mutated.
- **Journal output**: `scripts/describe.py` writes `journal/YYYY-MM-DD.md` (one file per run date; skips existing entries).
- **Anti-quantization**: weather, traffic, distance, and duration are bucketed into words before reaching prompts. Avoid introducing raw numbers into prompt context unless explicitly required.
- **DynamoDB table**: `run-reflection-context` (Terraform default and `scripts/weather_traffic.py` constant must stay aligned).

## Documentation

Detailed docs live in `docs/`:

- [docs/architecture.md](docs/architecture.md) — pipeline, data flow, activity payload, prompts, infrastructure
- [docs/scripts.md](docs/scripts.md) — per-module behavior
- [docs/backfill.md](docs/backfill.md) — GPS-only backfill and its privacy rules
- [docs/setup.md](docs/setup.md) — first-time configuration

## Pipeline

Daily path — drop GPX into `data/raw`, then:

```bash
make   # analyze + reflect → journal/YYYY-MM-DD.md
```

One-time OSM setup: `make country && make city`. Override city: `make city BOUNDARY_POLY=osm/your-city.poly`.

`make analyze` is enrichment only; `make reflect` depends on `analyze`. Prefer bare `make`.

## Python environment

- Python 3.12, virtual env at `.venv/` via `uv` (`make setup` / `uv sync --dev`)
- Dependencies in `pyproject.toml` / `uv.lock`
- Tests: `make test` (pytest in `tests/`; fails if coverage drops)

## Design principles (when editing prompts or pipeline logic)

From `ROADMAP.md`:

1. Enrich, don't report — one strange true detail over a complete summary.
2. Perspectives should disagree — each lens notices what others ignore.
3. Data is a viewpoint, not a verdict — no grading tone.
4. Subconscious over summary — optimize for what lingers.
5. Private by default — journal between runner and runs, not audience content.

## When making changes

- Keep polygon paths configurable via Makefile / constants at top of scripts, not hardcoded city names in pipeline outputs.
- When changing DynamoDB table name, update both `terraform/variables.tf` and `scripts/weather_traffic.py`.
- When changing run steps or Makefile targets, keep bare `make` as the full daily path; keep `README.md`, `docs/`, and this file in sync.
- Preserve idempotent/skipping behavior: `weather_traffic.py` skips already-enriched fields; `describe.py` skips existing journal entries.
- Backfill pages are publishable: any new fact must stay as coarse as the rules in `docs/backfill.md`, and `scripts/backfill/privacy.py` must cover it.
- Do not commit generated data, OSM extracts, API keys, or journal entries (see `.gitignore` files under `data/`, `osm/`, `journal/`).
- Match existing style: minimal comments, focused diffs, no drive-by refactors.

## Do not

- Treat this as a Strava description generator — agent goals and output format should serve private reflection.
- Put raw metrics into prompts where the pipeline deliberately translates them to words first.
- Rename `city.osm.pbf` / `city.osm` back to city-specific filenames in pipeline outputs.
- Commit `.env` files or real API keys.

## Before you finish a change

- Search for functions, files, settings and dependencies the change left unused, and delete them. Don't comment code out.
- In the same commit, correct whatever the change made wrong in `README.md`, `docs/` and this file. Fix stale lines you come across.
- If the project's purpose or audience changed, rewrite the opening of `README.md` and this file, and propose a new GitHub description.
- Run the tests. The `upkeep` workflow also fails on broken doc links, documented `make` targets that don't exist, and unused Python code.
