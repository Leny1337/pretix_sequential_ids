MODULE := pretix_sequential_ids
LNGS := $(shell find $(MODULE)/locale/ -mindepth 1 -maxdepth 1 -type d -printf "-l %f ")

PYTHON ?= $(if $(wildcard .venv/bin/python),$(abspath .venv/bin/python),python)
DJANGO := DJANGO_SETTINGS_MODULE=pretix.testutils.settings $(PYTHON) -m django

PO_FILES := $(shell find $(MODULE)/locale -name "*.po")

all: localecompile

dev:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --allow-existing && uv pip install --python .venv -e . --group dev; \
	else \
		python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -e . --group dev; \
	fi

test: localecompile
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m black --check .
	$(PYTHON) -m isort -c .
	$(PYTHON) -m flake8 .

format:
	$(PYTHON) -m isort .
	$(PYTHON) -m black .

# compilemessages would also compile pretix' own locales.
localecompile: $(PO_FILES:.po=.mo)

%.mo: %.po
	msgfmt --check -o $@ $<

localegen:
	cd $(MODULE) && $(DJANGO) makemessages --no-wrap --add-location file --keep-pot -i build -i dist -i "*egg*" $(LNGS)

build: localecompile
	$(PYTHON) -m build

clean:
	rm -rf build dist *.egg-info .pytest_cache
	find $(MODULE) tests -name "*.mo" -delete
	find $(MODULE) tests -name __pycache__ -type d -exec rm -rf {} +

.PHONY: all dev test lint format localecompile localegen build clean
