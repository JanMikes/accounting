.PHONY: setup check lint fmt types test test-fast leak serve

setup:            ## install deps + enable the leak-guard git hooks
	uv sync
	git config core.hooksPath .githooks

check: lint types test leak   ## everything CI runs (+ local private-data scan)

lint:
	uv run ruff format --check .
	uv run ruff check .

fmt:
	uv run ruff format .
	uv run ruff check --fix .

types:
	uv run mypy

test:
	uv run pytest --cov=accounting --cov-report=term-missing:skip-covered

test-fast:        ## skip real WeasyPrint rendering
	uv run pytest -m "not pdf"

leak:             ## scan tree + history for private values from your data dir
	uv run python tools/leak_guard.py --history

serve:
	uv run accounting serve
