# Backfill

Turns a Strava export into wiki pages using only GPS tracks, with no weather or traffic.

`tracks` (GPX, TCX, FIT → one GPX format) → `facts` (words, no numbers) → `write` (local model) → `wiki` (pages)

- `STRAVA_EXPORT` points at the unpacked export (default `~/Documents/strava-data`).
- `REFLECTION_MODEL` picks the Ollama model (default `qwen2.5:14b`).
- `SCENERY_EXTRACTS` lists the OSM extracts to read; runs outside them get no scenery.
- History facts compare a run only with earlier runs.
- Climb uses Strava's corrected gain because raw watch altitude is too noisy.
- Notes already written are kept. To rewrite one, delete its file in `$DATA_DIR/backfill/notes`.

## Privacy

- Pages carry month and city at most. Places without a city of 300,000 people nearby show the country.
- Coordinates, dates, clock times, street names, heart rate, Strava ids, titles and descriptions never reach the model or a page.
- Scenery within 500 m of the start and end is ignored.
- Every sentence is checked for digits, names, addresses, health, home, people and details the track cannot know. Rejected text is retried, then dropped.
- `wiki` checks stored notes again and holds back any page that fails.
- Place lookup and the model run on this machine. Only public reference files are downloaded.
- Publish `$DATA_DIR/wiki` only. `$DATA_DIR/backfill` holds full tracks and ids.
