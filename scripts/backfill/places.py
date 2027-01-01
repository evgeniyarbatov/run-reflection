from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import shapely
from shapely.geometry import shape

from scripts.utils import env_path

DATA_DIR = env_path("DATA_DIR", "data")
REFERENCE_DIR = DATA_DIR / "reference"
SCENERY_DIR = DATA_DIR / "osm" / "scenery"
METRES_PER_DEGREE = 111_320
CITY_RADIUS_KM = 30
# Naming a smaller town would narrow down where a run happened, so those get the country only.
CITY_MIN_POPULATION = 300_000
NEARBY_M = 50

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Place:
    name: str
    timezone: str


class Gazetteer:
    """Offline lookup, so no coordinate is ever sent to a geocoding service."""

    def __init__(self, reference_dir: Path = REFERENCE_DIR) -> None:
        with (reference_dir / "countryInfo.txt").open(encoding="utf-8") as handle:
            rows = [line.split("\t") for line in handle if not line.startswith("#")]
        self.countries = {row[0]: row[4] for row in rows}
        with (reference_dir / "cities15000.txt").open(encoding="utf-8", newline="") as handle:
            cities = list(csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE))
        self.names = [row[2] for row in cities]
        self.country = np.array([row[8] for row in cities])
        self.population = np.array([int(row[14]) for row in cities])
        self.timezones = [row[17] for row in cities]
        self.lat = np.array([float(row[4]) for row in cities])
        self.lon = np.array([float(row[5]) for row in cities])

    def locate(self, lat: float, lon: float) -> Place:
        km = (
            np.hypot(self.lat - lat, (self.lon - lon) * np.cos(np.radians(lat)))
            * METRES_PER_DEGREE
            / 1000
        )
        nearest = int(km.argmin())
        country = self.country[nearest]
        nearby = (km <= CITY_RADIUS_KM) & (self.country == country)
        biggest = int(np.where(nearby, self.population, -1).argmax())
        named = nearby[biggest] and self.population[biggest] >= CITY_MIN_POPULATION
        name = self.names[biggest] if named else self.countries[country]
        return Place(name, self.timezones[nearest])


def scenery_kind(tags: dict[str, str]) -> str | None:
    if tags.get("natural") == "coastline":
        return "the sea"
    if tags.get("waterway") == "river" or tags.get("water") == "river":
        return "a river"
    if tags.get("waterway") == "canal" or tags.get("water") == "canal":
        return "a canal"
    if tags.get("natural") == "water":
        return "a lake or pond"
    if tags.get("natural") == "wood" or tags.get("landuse") == "forest":
        return "woodland"
    if tags.get("leisure") in {"park", "garden", "nature_reserve"}:
        return "a park"
    return None


class Scenery:
    def __init__(self, scenery_dir: Path = SCENERY_DIR) -> None:
        self.kinds: list[str] = []
        shapes = []
        for path in sorted(scenery_dir.glob("*.geojsonseq")):
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    feature = json.loads(line.lstrip("\x1e"))
                    kind = scenery_kind(feature["properties"])
                    if kind:
                        self.kinds.append(kind)
                        shapes.append(shape(feature["geometry"]))
        self.tree = shapely.STRtree(shapes)

    def along(self, lat: FloatArray, lon: FloatArray) -> dict[str, BoolArray]:
        """For each kind of scenery, which of the route's points lie beside it."""
        if not self.kinds or not len(lat):
            return {}
        hits, features = self.tree.query(
            shapely.points(lon, lat),
            predicate="dwithin",
            distance=NEARBY_M / METRES_PER_DEGREE,
        )
        beside: dict[str, BoolArray] = {}
        for hit, feature in zip(hits, features, strict=True):
            beside.setdefault(self.kinds[feature], np.zeros(len(lat), dtype=bool))[hit] = True
        return beside
