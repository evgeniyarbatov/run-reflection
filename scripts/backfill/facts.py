from __future__ import annotations

import gzip
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt
from astral import Observer
from astral.sun import elevation as sun_elevation

from scripts.backfill.places import METRES_PER_DEGREE, BoolArray, Gazetteer, Place, Scenery
from scripts.backfill.tracks import (
    BACKFILL_DIR,
    GPX_DIR,
    STRAVA_EXPORT,
    WORKERS,
    Point,
    elevation_gains,
    read_gpx,
    run_id,
)
from scripts.utils import write_json

FACTS_DIR = BACKFILL_DIR / "facts"
STEP_S = 10
CELL_M = 100
SAMPLE_M = 50
MIN_DISTANCE_M = 1_000
MAX_SPEED_MPS = 12.0
STOPPED_MPS = 0.6
MIN_STOP_S = 30
# Scenery next to the first and last stretch hints at where a run starts and ends.
PRIVATE_ENDS_M = 500
SAME_GROUND = 0.7
RECENT_RUNS = 50

FloatArray = npt.NDArray[np.float64]
Cell = tuple[int, int]


@dataclass
class Run:
    id: str
    start: datetime
    end: datetime
    lat: FloatArray
    lon: FloatArray
    metres: FloatArray


def in_bucket(value: float, buckets: list[tuple[float, str]], last: str) -> str:
    return next((word for limit, word in buckets if value < limit), last)


def distance_word(metres: float) -> str:
    return in_bucket(
        metres / 1000,
        [(5, "short"), (9, "modest"), (15, "middling"), (25, "long"), (43, "very long")],
        "far beyond an ordinary long run",
    )


def duration_word(seconds: float) -> str:
    return in_bucket(
        seconds / 60,
        [
            (30, "brief"),
            (60, "under an hour"),
            (100, "over an hour"),
            (180, "a couple of hours"),
            (360, "several hours"),
        ],
        "most of a day",
    )


def ground_metres(lat1: Any, lon1: Any, lat2: Any, lon2: Any) -> Any:
    dy = (lat2 - lat1) * METRES_PER_DEGREE
    dx = (lon2 - lon1) * METRES_PER_DEGREE * np.cos(np.radians(lat1))
    return np.hypot(dx, dy)


def resample(identifier: str, points: list[Point]) -> Run | None:
    """Put a track on an even time grid, dropping impossible GPS jumps."""
    if len(points) < 2:
        return None
    lat = np.array([p["lat"] for p in points], dtype=float)
    lon = np.array([p["lon"] for p in points], dtype=float)
    seconds = np.array([(p["time"] - points[0]["time"]).total_seconds() for p in points])
    keep = [0]
    for i in range(1, len(points)):
        last = keep[-1]
        gap = seconds[i] - seconds[last]
        if gap > 0 and ground_metres(lat[last], lon[last], lat[i], lon[i]) / gap <= MAX_SPEED_MPS:
            keep.append(i)
    if len(keep) < max(2, len(points) // 2):
        return None
    lat, lon, seconds = lat[keep], lon[keep], seconds[keep]
    grid = np.arange(0, seconds[-1] + STEP_S, STEP_S, dtype=float)
    steps = ground_metres(lat[:-1], lon[:-1], lat[1:], lon[1:])
    return Run(
        id=identifier,
        start=points[0]["time"],
        end=points[keep[-1]]["time"],
        lat=np.interp(grid, seconds, lat),
        lon=np.interp(grid, seconds, lon),
        metres=np.interp(grid, seconds, np.concatenate([[0], np.cumsum(steps)])),
    )


def count_stops(speed: FloatArray) -> int:
    stops = spell = 0
    for still in [*(speed < STOPPED_MPS), False]:
        if still:
            spell += 1
        else:
            stops += spell * STEP_S >= MIN_STOP_S
            spell = 0
    return stops


def stops_phrase(stops: int, metres: float) -> str:
    if stops == 0:
        return "never came to a standstill"
    if stops < 3:
        return "paused only once or twice"
    if stops / (metres / 10_000) < 4:
        return "paused now and then"
    return "stopped and restarted often"


def pace_phrase(run: Run, speed: FloatArray) -> str:
    moving = speed >= STOPPED_MPS
    first_half = run.metres[1:] <= run.metres[-1] / 2
    first, second = speed[moving & first_half], speed[moving & ~first_half]
    if not len(first) or not len(second):
        return "held an even pace"
    return in_bucket(
        float(second.mean() / first.mean()),
        [
            (0.9, "slowed clearly in the second half"),
            (0.97, "eased off a little in the second half"),
            (1.03, "held an even pace"),
            (1.1, "was slightly quicker in the second half"),
        ],
        "was clearly quicker in the second half",
    )


def climb_phrase(gain: float | None, metres: float) -> str | None:
    if gain is None:
        return None
    return in_bucket(
        gain / (metres / 1000),
        [(8, "flat"), (18, "gently rolling"), (40, "hilly")],
        "mountainous",
    )


def cells(lat: FloatArray, lon: FloatArray) -> list[Cell]:
    row = np.floor(lat * METRES_PER_DEGREE / CELL_M).astype(int)
    width = np.cos(np.radians(np.floor(lat)))
    column = np.floor(lon * METRES_PER_DEGREE * width / CELL_M).astype(int)
    return list(zip(row.tolist(), column.tolist(), strict=True))


def around(cell: Cell) -> list[Cell]:
    return [(cell[0] + dy, cell[1] + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]


def shape_phrase(run: Run) -> str:
    path = cells(run.lat, run.lon)
    if run.metres[-1] / (len(set(path)) * CELL_M) > 3:
        return "laps over the same small patch of ground"
    if ground_metres(run.lat[0], run.lon[0], run.lat[-1], run.lon[-1]) > 500:
        return "one way, ending somewhere other than the start"
    middle = int(np.searchsorted(run.metres, run.metres[-1] / 2))
    outward = {near for cell in path[:middle] for near in around(cell)}
    back = path[middle:]
    if sum(cell in outward for cell in back) / len(back) > 0.75:
        return "out and back along the same way"
    return "a loop back to the start"


def light_at(run: Run, moment: datetime) -> str:
    return in_bucket(
        sun_elevation(Observer(float(run.lat[0]), float(run.lon[0])), moment),
        [(-6, "in the dark"), (0, "in twilight"), (12, "under a low sun")],
        "in full daylight",
    )


def light_phrase(run: Run) -> str:
    start, end = light_at(run, run.start), light_at(run, run.end)
    if start == end:
        return f"{start} from start to finish"
    return f"started {start}, finished {end}"


def scenery_beside(run: Run, scenery: Scenery) -> dict[str, BoolArray]:
    at = np.arange(PRIVATE_ENDS_M, run.metres[-1] - PRIVATE_ENDS_M, SAMPLE_M)
    beside = scenery.along(np.interp(at, run.metres, run.lat), np.interp(at, run.metres, run.lon))
    kept = {kind: near for kind, near in beside.items() if near.mean() >= 0.05}
    return dict(sorted(kept.items(), key=lambda item: -item[1].mean())[:3])


def scenery_phrases(beside: dict[str, BoolArray]) -> list[str]:
    return [
        in_bucket(
            float(near.mean()),
            [(0.2, f"briefly beside {kind}"), (0.5, f"for a good stretch beside {kind}")],
            f"mostly beside {kind}",
        )
        for kind, near in beside.items()
    ]


def scenery_order(beside: dict[str, BoolArray]) -> str | None:
    """Say which scenery came first, unless the kinds begin too close together to tell."""
    begins = sorted((int(near.argmax()), kind) for kind, near in beside.items())
    if len(begins) < 2:
        return None
    if any(later[0] - sooner[0] < 6 for sooner, later in pairwise(begins)):
        return None
    return ", then ".join(kind for _, kind in begins)


@dataclass
class Trait:
    metres: float
    speed: float
    light: str
    kinds: set[str]


class History:
    """Knows only the runs already added, so nothing from a run's future can reach its facts."""

    def __init__(self) -> None:
        self.visits: dict[Cell, set[str]] = defaultdict(set)
        self.sizes: dict[str, int] = {}
        self.place_last: dict[str, datetime] = {}
        self.last_end: datetime | None = None
        self.starts: dict[str, datetime] = {}
        self.traits: list[Trait] = []

    def unusual(self, trait: Trait) -> list[str]:
        """What sets this run apart from the ones just before it."""
        recent = self.traits[-RECENT_RUNS:]
        if len(recent) < RECENT_RUNS:
            return []
        rare = RECENT_RUNS * 0.06
        nearly_all = RECENT_RUNS - rare
        phrases = []
        if all(trait.metres > other.metres for other in recent):
            phrases.append("longer than any recent run")
        elif sum(trait.metres < other.metres for other in recent) >= nearly_all:
            phrases.append("shorter than almost every recent run")
        if sum(trait.speed > other.speed for other in recent) >= nearly_all:
            phrases.append("quicker than almost every recent run")
        elif sum(trait.speed < other.speed for other in recent) >= nearly_all:
            phrases.append("slower than almost every recent run")
        if sum(trait.light == other.light for other in recent) <= rare:
            phrases.append(f"recent runs rarely began {trait.light}, this one did")
        for kind in sorted(trait.kinds):
            if not any(kind in other.kinds for other in recent):
                phrases.append(f"no recent run went beside {kind}, this one did")
        return phrases

    def look_back(self, run: Run, place: str) -> dict[str, Any]:
        path = set(cells(run.lat, run.lon))
        shared = Counter(earlier for cell in path for earlier in self.visits.get(cell, ()))
        known = sum(cell in self.visits for cell in path) / len(path)
        alike = [
            (count, run_id)
            for run_id, count in shared.items()
            if count / max(len(path), self.sizes[run_id]) >= SAME_GROUND
        ]
        return {
            "ground": in_bucket(
                known,
                [
                    (0.1, "ground not covered on any earlier run"),
                    (0.5, "mostly new ground with some familiar stretches"),
                    (0.9, "mostly familiar ground with some new stretches"),
                ],
                "entirely familiar ground",
            ),
            "repeats": in_bucket(
                len(alike),
                [
                    (1, "this route has no earlier match"),
                    (4, "a route covered a few times before"),
                    (20, "a route covered many times before"),
                ],
                "a route worn in by dozens of earlier runs",
            ),
            "last_time_here": self._last_time([run_id for _, run_id in alike], run.start),
            "gap": self._gap(run.start),
            "place_history": self._place(run.start, place),
            "earlier_run": max(alike)[1] if alike else None,
        }

    def _last_time(self, alike: list[str], start: datetime) -> str | None:
        if not alike:
            return None
        since = start - max(self.starts[run_id] for run_id in alike)
        return in_bucket(
            since / timedelta(days=1),
            [(8, "this same route within the past week"), (60, "this same route weeks ago")],
            "this same route, not taken for months"
            if since < timedelta(days=365)
            else "this same route, not taken for over a year",
        )

    def _gap(self, start: datetime) -> str | None:
        if self.last_end is None:
            return "the first run in this record"
        gap = start - self.last_end
        if gap < timedelta(days=10):
            return None
        if gap < timedelta(days=28):
            return "the first run after a couple of weeks without one"
        return "the first run after a long break"

    def _place(self, start: datetime, place: str) -> str | None:
        last = self.place_last.get(place)
        if last is None:
            return "the first run in this part of the world"
        if start - last > timedelta(days=60):
            return "a return to this part of the world after a long time away from it"
        return None

    def add(self, run: Run, place: str, trait: Trait) -> None:
        path = set(cells(run.lat, run.lon))
        self.sizes[run.id] = len(path)
        for cell in path:
            for near in around(cell):
                self.visits[near].add(run.id)
        self.starts[run.id] = run.start
        self.traits.append(trait)
        self.place_last[place] = run.start
        self.last_end = max(run.end, self.last_end or run.end)


def run_facts(
    run: Run, place: Place, gain: float | None, scenery: Scenery, history: History
) -> dict[str, Any]:
    speed = np.diff(run.metres) / STEP_S
    metres = float(run.metres[-1])
    beside = scenery_beside(run, scenery)
    trait = Trait(
        metres, float(speed[speed >= STOPPED_MPS].mean()), light_at(run, run.start), set(beside)
    )
    facts = {
        "month": run.start.astimezone(ZoneInfo(place.timezone)).strftime("%Y-%m"),
        "place": place.name,
        "distance": distance_word(metres),
        "duration": duration_word((run.end - run.start).total_seconds()),
        "light": light_phrase(run),
        "pace": pace_phrase(run, speed),
        "stops": stops_phrase(count_stops(speed), metres),
        "climb": climb_phrase(gain, metres),
        "shape": shape_phrase(run),
        "scenery": scenery_phrases(beside),
        "scenery_order": scenery_order(beside),
        "unusual": history.unusual(trait),
        **history.look_back(run, place.name),
    }
    history.add(run, place.name, trait)
    return facts


def load_run(path: Path) -> Run | None:
    return resample(run_id(path), read_gpx(gzip.decompress(path.read_bytes())))


def main() -> None:
    FACTS_DIR.mkdir(parents=True, exist_ok=True)
    skipped: Counter[str] = Counter()
    with ProcessPoolExecutor(WORKERS) as pool:
        loaded = list(pool.map(load_run, sorted(GPX_DIR.glob("*.gpx.gz")), chunksize=8))
    runs = sorted((run for run in loaded if run), key=lambda run: (run.start, run.id))
    skipped["unusable track"] = len(loaded) - len(runs)

    # Raw watch altitude is too noisy to use: it makes flat city runs look mountainous.
    gains = elevation_gains(STRAVA_EXPORT)
    gazetteer, scenery, history = Gazetteer(), Scenery(), History()
    written = 0
    for run in runs:
        if run.metres[-1] < MIN_DISTANCE_M:
            skipped["under a kilometre"] += 1
            continue
        if history.last_end and run.start < history.last_end:
            skipped["overlaps another recording"] += 1
            continue
        place = gazetteer.locate(float(run.lat[0]), float(run.lon[0]))
        facts = run_facts(run, place, gains.get(run.id), scenery, history)
        facts = {"id": run.id, "order": written, **facts}
        write_json(FACTS_DIR / f"{run.id}.json", facts)
        written += 1
    print(f"facts for {written} runs; skipped {dict(skipped)}")


if __name__ == "__main__":
    main()
