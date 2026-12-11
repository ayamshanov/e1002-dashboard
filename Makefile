# Project commands. `make help` lists them.
VENV   ?= server/.venv
PY     := $(VENV)/bin/python
PORT   ?= 8000
URL    ?= http://localhost:$(PORT)
ESPHOME ?= esphome

.DEFAULT_GOAL := help
.PHONY: help setup run test test-fast check-layout screenshots firmware-config firmware-build firmware-flash clean

help:            ## list the commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-16s %s\n", $$1, $$2}'

setup:           ## create the venv, install dependencies and Chromium (rendering/tests)
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q -r server/requirements-dev.txt
	$(PY) -m playwright install chromium

run:             ## local server with the emulator: http://localhost:8000 (DEV=1: settings without a token)
	cd server && DEV=1 DATA_DIR=./data ../$(PY) -m uvicorn app.main:app --port $(PORT)

test:            ## all tests (needs Chromium: make setup)
	cd server && ../$(PY) -m pytest

test-fast:       ## fast tests without a browser (~2 s)
	cd server && ../$(PY) -m pytest -m "not browser"

check-layout:    ## layout check against a live service: make check-layout URL=https://host DEVICE=e1002
	cd server && ../$(PY) tools/check_layout.py $(URL) $(or $(DEVICE),demo) ""

screenshots:     ## regenerate docs/screenshots (needs a running `make run` and internet for weather/transit)
	cd server && ../$(PY) tools/make_screenshots.py $(URL) ../docs/screenshots

firmware-config: ## validate the firmware YAML (needs firmware/secrets.yaml; see secrets.example.yaml)
	cd firmware && $(ESPHOME) config e1002.yaml

firmware-build:  ## build the firmware → firmware/.esphome/build/e1002/build/firmware.ota.bin
	cd firmware && $(ESPHOME) compile e1002.yaml

firmware-flash:  ## flash over USB (first time and after changing partitions.csv): make firmware-flash PORT_DEV=/dev/cu.usbserial-110
	cd firmware && $(ESPHOME) upload e1002.yaml --device $(PORT_DEV)

clean:           ## remove temporary files
	rm -rf server/.pytest_cache server/data firmware/.esphome
	find . -name __pycache__ -prune -exec rm -rf {} +
