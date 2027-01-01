from __future__ import annotations

import gzip
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import fitdecode
import numpy as np
import pytest

from scripts.backfill import facts as facts_module
from scripts.backfill import tracks, wiki, write
from scripts.backfill.facts import (
    History,
    Run,
    Trait,
    climb_phrase,
    light_phrase,
    pace_phrase,
    resample,
    scenery_order,
    shape_phrase,
)
from scripts.backfill.places import Gazetteer
from scripts.backfill.privacy import problems

START = datetime(2021, 3, 14, 22, 0, tzinfo=UTC)
TCX = b"""   <?xml version="1.0"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
<Activities><Activity Sport="Running"><Lap><Track>
<Trackpoint><Time>2021-03-14T22:00:00Z</Time><Position><LatitudeDegrees>1.5</LatitudeDegrees>
<LongitudeDegrees>104.5</LongitudeDegrees></Position><AltitudeMeters>12</AltitudeMeters>
<HeartRateBpm><Value>140</Value></HeartRateBpm></Trackpoint>
<Trackpoint><Time>2021-03-14T22:00:01Z</Time></Trackpoint>
</Track></Lap></Activity></Activities></TrainingCenterDatabase>"""


def straight_run(name: str, start: datetime, lat: float = 1.5, metres: int = 6000) -> Run:
    points = [
        {"lat": lat, "lon": 104.5 + i * 30 / 111_280, "time": start + timedelta(seconds=10 * i)}
        for i in range(metres // 30)
    ]
    run = resample(name, points)
    assert run
    return run


def example_facts(**changes: Any) -> dict[str, Any]:
    return {
        "id": "998877",
        "order": 0,
        "month": "2021-03",
        "place": "Singapore",
        "distance": "modest",
        "duration": "under an hour",
        "light": "in the dark from start to finish",
        "pace": "held an even pace",
        "stops": "never came to a standstill",
        "climb": "flat",
        "shape": "a loop back to the start",
        "scenery": ["mostly beside a river"],
        "ground": "entirely familiar ground",
        "repeats": "a route covered many times before",
        "gap": None,
        "place_history": None,
        "earlier_run": None,
        **changes,
    }


def example_note(text: str = "I kept beside the river in the dark.") -> dict[str, Any]:
    return {"lenses": {"Memory": text, "Archivist": text, "Contrarian": text}, "residue": text}


def test_tcx_keeps_heart_rate_and_survives_the_gpx_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "1.tcx.gz"
    source.write_bytes(gzip.compress(TCX))
    points = tracks.read_track(source)
    assert len(points) == 1
    assert points[0]["hr"] == 140
    assert tracks.read_gpx(tracks.to_gpx(points)) == points


def test_fit_positions_become_degrees() -> None:
    class Field:
        def __init__(self, name: str, value: Any) -> None:
            self.name, self.value = name, value

    class Message:
        name = "record"
        fields = [
            Field("position_lat", 2**30),
            Field("position_long", -(2**29)),
            Field("timestamp", START),
            Field("heart_rate", 150),
        ]

    class Reader:
        def __init__(self, _: Any) -> None: ...
        def __enter__(self) -> list[Message]:
            return [Message()]

        def __exit__(self, *_: Any) -> None: ...

    with (
        patch.object(fitdecode, "FitReader", Reader),
        patch.object(fitdecode, "FitDataMessage", Message),
    ):
        points = tracks.read_fit(b"")
    assert (points[0]["lat"], points[0]["lon"], points[0]["hr"]) == (90, -45, 150)


def test_gps_jump_does_not_add_distance() -> None:
    points = [
        {"lat": 1.5 + i * 0.0003, "lon": 104.5, "time": START + timedelta(seconds=10 * i)}
        for i in range(50)
    ]
    clean = resample("a", points)
    points[20] = {**points[20], "lat": 40.0}
    jumped = resample("a", points)
    assert clean and jumped
    assert jumped.metres[-1] == pytest.approx(clean.metres[-1], rel=0.01)


def test_history_ignores_the_future_and_partial_matches() -> None:
    history = History()
    first = straight_run("first", START)
    assert history.look_back(first, "Singapore")["earlier_run"] is None
    history.add(first, "Singapore", Trait(6000, 3, "in the dark", set()))
    again = history.look_back(straight_run("again", START + timedelta(days=1)), "Singapore")
    assert again["earlier_run"] == "first"
    short = straight_run("short", START + timedelta(days=1), metres=2000)
    assert history.look_back(short, "Singapore")["earlier_run"] is None
    elsewhere = straight_run("far", START + timedelta(days=40), lat=1.8)
    later = history.look_back(elsewhere, "Singapore")
    assert later["ground"] == "ground not covered on any earlier run"
    assert later["gap"] == "the first run after a long break"


def test_unusual_compares_with_recent_runs_only() -> None:
    history = History()
    usual = Trait(6000, 3, "in the dark", {"a park"})
    history.traits = [Trait(90_000, 9, "in full daylight", {"the sea"})]
    history.traits += [usual] * facts_module.RECENT_RUNS
    assert history.unusual(Trait(6100, 2, "in full daylight", {"the sea"})) == [
        "longer than any recent run",
        "slower than almost every recent run",
        "recent runs rarely began in full daylight, this one did",
        "no recent run went beside the sea, this one did",
    ]
    assert history.unusual(usual) == []


def test_scenery_order_is_silent_when_unclear() -> None:
    river = np.arange(40) >= 20
    park = np.arange(40) < 10
    assert scenery_order({"a river": river, "a park": park}) == "a park, then a river"
    assert scenery_order({"a river": river, "a canal": river}) is None


def test_track_phrases() -> None:
    run = straight_run("a", START)
    assert shape_phrase(run).startswith("one way")
    assert pace_phrase(run, np.diff(run.metres) / facts_module.STEP_S) == "held an even pace"
    # 22:00 UTC is 06:00 in Singapore, an hour before sunrise.
    assert light_phrase(run) == "in the dark from start to finish"
    assert climb_phrase(None, 5000) is None
    assert climb_phrase(300, 10_000) == "hilly"


def test_gazetteer_names_only_large_cities(tmp_path: Path) -> None:
    def city(name: str, lat: float, country: str, people: int, zone: str) -> str:
        row = ["1", name, name, "", str(lat), "104", "P", "PPL", country]
        return "\t".join([*row, "", "", "", "", "", str(people), "", "", zone, ""])

    (tmp_path / "cities15000.txt").write_text(
        "\n".join(
            [
                city("Suburb", 1.05, "SG", 20_000, "Asia/Singapore"),
                city("Big", 1.2, "SG", 5_000_000, "Asia/Singapore"),
                city("Village", 20, "VN", 20_000, "Asia/Ho_Chi_Minh"),
            ]
        )
    )
    (tmp_path / "countryInfo.txt").write_text("#x\nSG\t\t\t\tSingapore\t\nVN\t\t\t\tVietnam\t\n")
    gazetteer = Gazetteer(tmp_path)
    assert gazetteer.locate(1.05, 104).name == "Big"
    village = gazetteer.locate(20, 104)
    assert (village.name, village.timezone) == ("Vietnam", "Asia/Ho_Chi_Minh")


@pytest.mark.parametrize(
    "text",
    [
        "I left at 5 in the dark.",
        "I passed Marina Bay in the dark.",
        "My heart climbed while the pace held.",
        "I ran home.",
        "I followed the lake.",
        "Write to me@example.com.",
    ],
)
def test_privacy_rejects(text: str) -> None:
    assert problems(text, "light: in the dark; scenery: mostly beside a river")


def test_privacy_accepts_supported_text() -> None:
    text = "I kept beside the river in the dark. The pace held; I never stopped."
    assert problems(text, "light: in the dark; scenery: mostly beside a river") == []


def test_blank_facts_never_reach_the_prompt() -> None:
    facts = example_facts(climb=None, scenery=[])
    assert write.fact_lines(facts, ["climb", "scenery", "shape"]) == (
        "- shape: a loop back to the start"
    )


def test_known_order_replaces_the_unordered_scenery() -> None:
    fields = ["scenery_order|scenery"]
    unordered = write.fact_lines(example_facts(), fields)
    ordered = write.fact_lines(example_facts(scenery_order="a park, then a river"), fields)
    assert unordered == "- scenery: mostly beside a river"
    assert ordered == "- scenery order: a park, then a river"
    assert problems("I passed the river, then stopped.", unordered)
    assert not problems("I passed the park, then the river.", ordered)


def test_rejected_text_is_retried_then_dropped() -> None:
    voice = {"facts": ["light"], "ask": "?"}
    with patch.object(write, "ask", side_effect=["It rained.", "I ran in the dark."]):
        assert write.reflect("", voice, example_facts(), 0) == "I ran in the dark."
    with patch.object(write, "ask", return_value="It rained.") as ask:
        assert write.reflect("", voice, example_facts(), 0) is None
    assert ask.call_count == write.ATTEMPTS


def test_wiki_exposes_no_ids_or_dates_and_holds_back_bad_notes() -> None:
    runs = [
        example_facts(id="111222"),
        example_facts(id="333444", order=1, earlier_run="111222"),
        example_facts(id="555666", order=2),
    ]
    notes = {
        "111222": example_note(),
        "333444": example_note(),
        "555666": example_note("I ran home past Marina Bay."),
    }
    pages = wiki.build(runs, notes)
    assert "2021-03-run-3" not in pages
    assert "(2021-03-run-1)" in pages["2021-03-run-2"]
    text = "\n".join([*pages, *pages.values()])
    assert not re.search(r"111222|333444|555666|Marina|\d{4}-\d\d-\d\d|\d\d:\d\d", text)
    links = {target for page in pages.values() for target in re.findall(r"\]\(([^)]+)\)", page)}
    assert links <= set(pages)
