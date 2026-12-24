from __future__ import annotations

import csv
import gzip
import io
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

import defusedxml.ElementTree as DefusedET
import fitdecode

from scripts.utils import env_path, parse_iso

Point = dict[str, Any]

BACKFILL_DIR = env_path("DATA_DIR", "data") / "backfill"
GPX_DIR = BACKFILL_DIR / "gpx"
STRAVA_EXPORT = env_path("STRAVA_EXPORT", str(Path.home() / "Documents" / "strava-data"))
SEMICIRCLE_DEGREES = 180 / 2**31
WORKERS = max(1, (os.cpu_count() or 2) // 2)


def _number(text: str | None) -> float | None:
    return float(text) if text and text.strip() else None


def _point(
    lat: float,
    lon: float,
    time: datetime,
    ele: float | None,
    hr: float | None,
    cad: float | None,
) -> Point:
    return {"lat": lat, "lon": lon, "time": time, "ele": ele, "hr": hr, "cad": cad}


def read_gpx(data: bytes) -> list[Point]:
    points: list[Point] = []
    for node in DefusedET.fromstring(data.lstrip()).iterfind(".//{*}trkpt"):
        time = node.findtext("{*}time")
        if time:
            points.append(
                _point(
                    float(node.attrib["lat"]),
                    float(node.attrib["lon"]),
                    parse_iso(time.strip()),
                    _number(node.findtext("{*}ele")),
                    _number(node.findtext(".//{*}hr")),
                    _number(node.findtext(".//{*}cad")),
                )
            )
    return points


def read_tcx(data: bytes) -> list[Point]:
    points: list[Point] = []
    # Strava pads TCX exports with leading whitespace, which is invalid before an XML declaration.
    for node in DefusedET.fromstring(data.lstrip()).iterfind(".//{*}Trackpoint"):
        lat = node.findtext("{*}Position/{*}LatitudeDegrees")
        lon = node.findtext("{*}Position/{*}LongitudeDegrees")
        time = node.findtext("{*}Time")
        if lat and lon and time:
            cadence = node.findtext("{*}Cadence") or node.findtext(".//{*}RunCadence")
            points.append(
                _point(
                    float(lat),
                    float(lon),
                    parse_iso(time.strip()),
                    _number(node.findtext("{*}AltitudeMeters")),
                    _number(node.findtext("{*}HeartRateBpm/{*}Value")),
                    _number(cadence),
                )
            )
    return points


def read_fit(data: bytes) -> list[Point]:
    points: list[Point] = []
    with fitdecode.FitReader(io.BytesIO(data)) as reader:
        for frame in reader:
            if not isinstance(frame, fitdecode.FitDataMessage) or frame.name != "record":
                continue
            row = {field.name: field.value for field in frame.fields}
            lat, lon, time = (row.get(k) for k in ("position_lat", "position_long", "timestamp"))
            if lat is None or lon is None or not isinstance(time, datetime):
                continue
            altitude = row.get("enhanced_altitude", row.get("altitude"))
            points.append(
                _point(
                    lat * SEMICIRCLE_DEGREES,
                    lon * SEMICIRCLE_DEGREES,
                    time,
                    altitude,
                    row.get("heart_rate"),
                    row.get("cadence"),
                )
            )
    return points


READERS = {".gpx": read_gpx, ".tcx": read_tcx, ".fit": read_fit}


def read_track(path: Path) -> list[Point]:
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
        path = path.with_suffix("")
    points = READERS[path.suffix](data)
    for point in points:
        time = point["time"]
        point["time"] = (time if time.tzinfo else time.replace(tzinfo=UTC)).astimezone(UTC)
    # A lost fix is recorded as 0,0.
    points = [p for p in points if abs(p["lat"]) > 1e-6 or abs(p["lon"]) > 1e-6]
    return sorted(points, key=lambda point: point["time"])


def to_gpx(points: list[Point]) -> bytes:
    rows = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="run-reflection" xmlns="http://www.topografix.com/GPX/1/1"'
        ' xmlns:t="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"><trk><trkseg>',
    ]
    for p in points:
        lat, lon = quoteattr(f"{p['lat']:.7f}"), quoteattr(f"{p['lon']:.7f}")
        row = f"<trkpt lat={lat} lon={lon}>"
        if p["ele"] is not None:
            row += f"<ele>{p['ele']:.1f}</ele>"
        row += f"<time>{p['time'].isoformat().replace('+00:00', 'Z')}</time>"
        sensors = "".join(
            f"<t:{key}>{p[key]:.0f}</t:{key}>" for key in ("hr", "cad") if p[key] is not None
        )
        if sensors:
            row += (
                f"<extensions><t:TrackPointExtension>{sensors}"
                "</t:TrackPointExtension></extensions>"
            )
        rows.append(row + "</trkpt>")
    rows.append("</trkseg></trk></gpx>")
    return "\n".join(rows).encode()


def run_id(path: Path) -> str:
    return path.name.split(".")[0]


def exported_runs(export: Path) -> list[dict[str, str]]:
    with (export / "activities.csv").open(encoding="utf-8", newline="") as handle:
        return [
            row
            for row in csv.DictReader(handle)
            if row["Activity Type"] == "Run" and row["Filename"]
        ]


def run_files(export: Path) -> list[Path]:
    return [export / row["Filename"] for row in exported_runs(export)]


def elevation_gains(export: Path) -> dict[str, float]:
    return {
        run_id(Path(row["Filename"])): float(row["Elevation Gain"])
        for row in exported_runs(export)
        if row["Elevation Gain"]
    }


def import_run(source: Path) -> str:
    target = GPX_DIR / f"{run_id(source)}.gpx.gz"
    if target.exists():
        return "already imported"
    points = read_track(source)
    if len(points) < 2:
        return "no GPS"
    partial = target.with_suffix(".part")
    partial.write_bytes(gzip.compress(to_gpx(points)))
    partial.rename(target)
    return "imported"


def main() -> None:
    GPX_DIR.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(WORKERS) as pool:
        outcomes = Counter(pool.map(import_run, run_files(STRAVA_EXPORT), chunksize=4))
    print(dict(outcomes))


if __name__ == "__main__":
    main()
