# Shared OSM country extract: ~/.cache/osm refreshed when older than 7 days.
# Set OSM_URL (or URL) before including this file.

OSM_MK_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
OSM_CACHE_DIR ?= $(HOME)/.cache/osm
OSM_FETCH ?= $(OSM_MK_DIR)../bin/fetch-osm

OSM_URL ?= $(URL)
COUNTRY_OSM_FILE ?= $(notdir $(OSM_URL))
OSM_DIR ?= osm
OSM_COUNTRY_LINK_DIR ?= $(OSM_DIR)

COUNTRY_OSM_PATH := $(OSM_CACHE_DIR)/$(COUNTRY_OSM_FILE)
OSM_COUNTRY_LINK := $(OSM_COUNTRY_LINK_DIR)/$(COUNTRY_OSM_FILE)

.PHONY: osm-country-fetch country
osm-country-fetch:
	@$(OSM_FETCH) "$(OSM_URL)"
	@mkdir -p "$(OSM_COUNTRY_LINK_DIR)"
	@ln -sfn "$(COUNTRY_OSM_PATH)" "$(OSM_COUNTRY_LINK)"

country: osm-country-fetch
