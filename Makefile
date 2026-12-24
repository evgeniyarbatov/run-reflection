# Uses uv (https://docs.astral.sh/uv) for dependency management — uv sync creates/updates .venv; run commands via uv run, no manual activation.
DATA_ROOT ?= $(HOME)/Documents/data
REPO_NAME := $(notdir $(CURDIR))
DATA_DIR  ?= $(DATA_ROOT)/$(REPO_NAME)
JOURNAL_DIR ?= $(DATA_DIR)/journal

export DATA_DIR
export JOURNAL_DIR

BOUNDARY_POLY = osm/ho-chi-minh-city.poly
OSM_URL = https://download.geofabrik.de/asia/vietnam-latest.osm.pbf

DOTFILES_MK := $(HOME)/gitRepo/dotfiles/make/osm-country.mk

OSM_DIR := $(DATA_DIR)/osm
export OSM_DIR

.PHONY: country osm-country-fetch

ifneq ($(wildcard $(DOTFILES_MK)),)
include $(DOTFILES_MK)
else
COUNTRY_OSM_FILE ?= $(notdir $(OSM_URL))

country osm-country-fetch:
	@echo "error: '$@' needs evgeniyarbatov/dotfiles (private helper); not found at $(DOTFILES_MK)." >&2
	@echo "Fetch manually: download $(OSM_URL) into $(OSM_DIR)/$(COUNTRY_OSM_FILE), then retry." >&2
	@exit 1
endif

TERRAFORM_DIR = terraform

.DEFAULT_GOAL := help

# Entry point: analyze + reflect.
run: all

setup:
	@mkdir -p $(DATA_DIR)/raw $(DATA_DIR)/activities $(JOURNAL_DIR)
	@uv sync --dev

system-deps:
	@command -v osmconvert >/dev/null || brew install osmfilter

city: system-deps
	@osmconvert $(OSM_DIR)/$(COUNTRY_OSM_FILE) -B=$(BOUNDARY_POLY) -o=$(OSM_DIR)/city.osm.pbf
	@osmium cat --overwrite $(OSM_DIR)/city.osm.pbf -o $(OSM_DIR)/city.osm

# Enrichment only (GPX → DATA_DIR/activities). Idempotent; scripts skip existing fields.
analyze: setup
	@uv run python -m scripts.activity
	@uv run python -m scripts.weather_traffic
	@uv run python -m scripts.uniqueness
	@uv run python -m scripts.context
	@uv run python -m scripts.poi

# Full daily path: drop GPX in DATA_DIR/raw, then `make`.
reflect: analyze
	@uv run python -m scripts.describe

all: reflect

SCENERY_EXTRACTS ?= $(OSM_DIR)/singapore.osm.pbf $(wildcard $(DATA_ROOT)/geo-stack/clip/*.osm.pbf)

backfill-setup: setup
	@mkdir -p $(DATA_DIR)/reference
	@curl -sSfL -o $(DATA_DIR)/reference/cities15000.zip https://download.geonames.org/export/dump/cities15000.zip
	@unzip -oq $(DATA_DIR)/reference/cities15000.zip -d $(DATA_DIR)/reference
	@curl -sSfL -o $(DATA_DIR)/reference/countryInfo.txt https://download.geonames.org/export/dump/countryInfo.txt
	@scripts/backfill/build_scenery.sh $(OSM_DIR)/scenery $(SCENERY_EXTRACTS)

backfill-facts: setup
	@uv run python -m scripts.backfill.tracks
	@uv run python -m scripts.backfill.facts

backfill-pilot: backfill-facts
	@uv run python -m scripts.backfill.write --pilot 12
	@uv run python -m scripts.backfill.wiki

# Resumable: notes already written are kept.
backfill: backfill-facts
	@uv run python -m scripts.backfill.write
	@uv run python -m scripts.backfill.wiki

test: setup
	@uv run python -m pytest

deploy: test
	@cd $(TERRAFORM_DIR) && terraform init -input=false && terraform apply -auto-approve

lock:
	@uv lock

help:
	@echo "run          - analyze + reflect"
	@echo "make         - drop GPX in $(DATA_DIR)/raw, then this (analyze + reflect → $(JOURNAL_DIR))"
	@echo "analyze      - enrichment pipeline only"
	@echo "reflect      - analyze + journal reflection"
	@echo "backfill-setup - place names and scenery for the backfill (once)"
	@echo "backfill-pilot - 12 sample notes from the Strava export"
	@echo "backfill     - notes for every exported run → $(DATA_DIR)/wiki"
	@echo "setup        - uv sync --dev"
	@echo "system-deps  - brew install osmfilter (osmconvert) if missing"
	@echo "city         - build city OSM extract from country extract"
	@echo "test         - run pytest"
	@echo "deploy       - test + terraform apply"
	@echo "lock         - refresh uv.lock"

.PHONY: all backfill backfill-setup backfill-facts backfill-pilot setup system-deps city analyze reflect test deploy lock help
