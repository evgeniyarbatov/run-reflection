from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from scripts.backfill.facts import FACTS_DIR
from scripts.backfill.places import DATA_DIR
from scripts.backfill.privacy import problems
from scripts.backfill.write import NOTES_DIR, fact_lines
from scripts.utils import load_json

WIKI_DIR = DATA_DIR / "wiki"
MIN_LENSES = 3
# The only facts a reader sees; month and place are as precise as a page gets.
SHOWN = ["distance", "duration", "light", "shape", "climb", "scenery", "ground"]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def note_problems(note: dict[str, Any], facts: dict[str, Any]) -> list[str]:
    """Check stored notes again, so tightening the rules also covers notes already written."""
    everything = fact_lines(facts, [key for key in facts if key not in {"id", "order"}])
    texts = [*note["lenses"].values(), note["residue"] or ""]
    found = [problem for text in texts for problem in problems(text, everything)]
    if len(note["lenses"]) < MIN_LENSES:
        found.append("too few lenses survived")
    return found


def page_names(runs: list[dict[str, Any]]) -> dict[str, str]:
    """Number runs within their month, so page names carry neither a date nor a Strava id."""
    counts: dict[str, int] = defaultdict(int)
    names = {}
    for facts in runs:
        counts[facts["month"]] += 1
        names[facts["id"]] = f"{facts['month']}-run-{counts[facts['month']]}"
    return names


def link(name: str, text: str) -> str:
    return f"[{text}]({name})"


def note_page(
    facts: dict[str, Any], note: dict[str, Any], names: dict[str, str], published: set[str]
) -> str:
    year = facts["month"][:4]
    lines = [f"# {names[facts['id']]}", ""]
    lines += [f"{link(year, year)} · {link(slug(facts['place']), facts['place'])}", ""]
    if note["residue"]:
        lines += [f"> {note['residue']}", ""]
    for lens, text in note["lenses"].items():
        lines += [f"**{lens}:** {text}", ""]
    lines += ["## What the track shows", "", fact_lines(facts, SHOWN), ""]
    earlier = facts["earlier_run"]
    if earlier in published:
        lines += [f"Earlier on this route: {link(names[earlier], names[earlier])}", ""]
    return "\n".join(lines)


def index_page(title: str, runs: list[dict[str, Any]], pages: dict[str, tuple[str, str]]) -> str:
    lines = [f"# {title}", ""]
    for facts in runs:
        name, residue = pages[facts["id"]]
        lines.append(f"- {link(name, name)}" + (f": {residue}" if residue else ""))
    return "\n".join([*lines, ""])


def build(facts: list[dict[str, Any]], notes: dict[str, dict[str, Any]]) -> dict[str, str]:
    facts = sorted(facts, key=lambda run: run["order"])
    names = page_names(facts)
    runs = [run for run in facts if run["id"] in notes]
    held = {run["id"]: note_problems(notes[run["id"]], run) for run in runs}
    runs = [run for run in runs if not held[run["id"]]]
    published = {run["id"] for run in runs}
    pages = {run["id"]: (names[run["id"]], notes[run["id"]]["residue"] or "") for run in runs}

    years: dict[str, list[dict[str, Any]]] = defaultdict(list)
    places: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in runs:
        years[run["month"][:4]].append(run)
        places[run["place"]].append(run)
    by_size = sorted(places, key=lambda place: (-len(places[place]), place))
    contents = [
        "## Years",
        "",
        *(f"- {link(year, year)} ({len(years[year])})" for year in sorted(years)),
        "",
        "## Places",
        "",
        *(f"- {link(slug(place), place)} ({len(places[place])})" for place in by_size),
        "",
    ]
    wiki = {
        "Home": "\n".join(
            [
                "# Run reflections",
                "",
                "Several voices reading the same GPS track and disagreeing about it. "
                "Written by a local language model from the track alone.",
                "",
                *contents,
            ]
        ),
        "_Sidebar": "\n".join([link("Home", "Home"), "", *contents]),
    }
    wiki |= {year: index_page(year, runs, pages) for year, runs in years.items()}
    wiki |= {slug(place): index_page(place, runs, pages) for place, runs in places.items()}
    wiki |= {names[run["id"]]: note_page(run, notes[run["id"]], names, published) for run in runs}
    for run_id, reasons in held.items():
        if reasons:
            print(f"held back {names[run_id]}: {'; '.join(reasons)}")
    return wiki


def write_wiki(wiki: dict[str, str], target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for page in target.glob("*.md"):
        if page.stem not in wiki:
            page.unlink()
    for name, text in wiki.items():
        (target / f"{name}.md").write_text(text, encoding="utf-8")


def main() -> None:
    facts = [load_json(path) for path in FACTS_DIR.glob("*.json")]
    notes = {path.stem: load_json(path) for path in NOTES_DIR.glob("*.json")}
    wiki = build(facts, notes)
    write_wiki(wiki, WIKI_DIR)
    print(f"{len(wiki)} pages in {WIKI_DIR}")


if __name__ == "__main__":
    main()
