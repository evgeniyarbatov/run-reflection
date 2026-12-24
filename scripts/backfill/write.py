from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from scripts.backfill.facts import FACTS_DIR
from scripts.backfill.privacy import problems
from scripts.backfill.tracks import BACKFILL_DIR
from scripts.utils import load_json, write_json

NOTES_DIR = BACKFILL_DIR / "notes"
PROMPTS_PATH = Path("prompts/backfill.yaml")
DEFAULT_MODEL = "qwen2.5:14b"
ATTEMPTS = 4


def reflection_model() -> str:
    return os.getenv("REFLECTION_MODEL", DEFAULT_MODEL)


def fact_lines(facts: dict[str, Any], fields: list[str]) -> str:
    """List only the facts that exist; "a|b" means b stands in when a is missing."""
    lines = []
    for choice in fields:
        field = next((name for name in choice.split("|") if facts.get(name)), None)
        if field:
            value = facts[field]
            text = "; ".join(value) if isinstance(value, list) else value
            lines.append(f"- {field.replace('_', ' ')}: {text}")
    return "\n".join(lines)


def ask(system: str, prompt: str, seed: int) -> str:
    host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    request = urllib.request.Request(  # noqa: S310
        f"{host}/api/chat",
        json.dumps(
            {
                "model": reflection_model(),
                "stream": False,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "options": {"temperature": 0.7, "seed": seed, "num_predict": 120},
            }
        ).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as response:  # noqa: S310
        content: str = json.load(response)["message"]["content"]
    return " ".join(content.split()).strip('"“” ')


def reflect(system: str, voice: dict[str, Any], facts: dict[str, Any], seed: int) -> str | None:
    known = fact_lines(facts, voice["facts"])
    for attempt in range(ATTEMPTS):
        text = ask(system, f"FACTS\n{known}\n\n{voice['ask']}", seed * ATTEMPTS + attempt)
        rejected = problems(text, known)
        if not rejected:
            return text
        print(f"  retry ({'; '.join(rejected)}): {text}")
    return None


def write_note(facts: dict[str, Any], prompts: dict[str, Any]) -> dict[str, Any]:
    seed = facts["order"]
    lenses = {
        name: text
        for name, voice in prompts["lenses"].items()
        if (text := reflect(prompts["system"], voice, facts, seed))
    }
    residue = reflect(prompts["system"], prompts["residue"], facts, seed)
    return {"id": facts["id"], "model": reflection_model(), "lenses": lenses, "residue": residue}


def pilot(runs: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """Spread a small sample evenly over the whole record."""
    step = max(1, len(runs) // count)
    return runs[step // 2 :: step][:count]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", type=int, help="write only this many notes, spread over time")
    args = parser.parse_args()
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    prompts = yaml.safe_load(PROMPTS_PATH.read_text(encoding="utf-8"))
    runs = sorted((load_json(p) for p in FACTS_DIR.glob("*.json")), key=lambda f: f["order"])
    if args.pilot:
        runs = pilot(runs, args.pilot)
    for facts in runs:
        path = NOTES_DIR / f"{facts['id']}.json"
        if path.exists():
            continue
        began = time.monotonic()
        write_json(path, write_note(facts, prompts))
        print(f"{facts['month']} {facts['place']}: {time.monotonic() - began:.0f}s", flush=True)


if __name__ == "__main__":
    main()
