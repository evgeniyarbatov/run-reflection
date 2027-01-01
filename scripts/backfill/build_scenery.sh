#!/usr/bin/env bash
set -euo pipefail
out=$1
shift
mkdir -p "$out"
for extract in "$@"; do
  name=$(basename "$extract" .osm.pbf)
  osmium tags-filter --overwrite -o "$out/$name.filtered.osm.pbf" "$extract" \
    nwr/natural=water,wood,coastline wr/water w/waterway=river,canal \
    wr/leisure=park,garden,nature_reserve wr/landuse=forest
  osmium export --overwrite -f geojsonseq --geometry-types=linestring,polygon \
    -o "$out/$name.geojsonseq" "$out/$name.filtered.osm.pbf"
done
