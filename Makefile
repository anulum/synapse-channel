# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — developer task runner

PY ?= python
PIP ?= $(PY) -m pip
SRC := src tests benchmarks

.DEFAULT_GOAL := help

.PHONY: help install install-hooks lint fmt typecheck test cov preflight \
	preflight-fast reuse manifest manifest-check build docs docs-build bench bench-repeated vendor-watch vendor-discovery clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Install the package with its dev toolchain (editable)
	$(PIP) install -e ".[dev,benchmark]"

install-hooks: ## Install pre-commit, commit-msg, and lightweight pre-push hooks
	$(PY) -m pre_commit install

lint: ## Check style (ruff lint + format check)
	$(PY) -m ruff check $(SRC)
	$(PY) -m ruff format --check $(SRC)

fmt: ## Auto-fix style (ruff lint --fix + format)
	$(PY) -m ruff check --fix $(SRC)
	$(PY) -m ruff format $(SRC)

typecheck: ## Run strict type checking (mypy, then pyright)
	$(PY) -m mypy
	.github/pyright/node_modules/.bin/pyright --pythonpath "$$(command -v $(PY))"

test: ## Run the test suite with the coverage gate
	$(PY) -m pytest --cov=synapse_channel

cov: ## Run tests with a per-line missing-coverage report
	$(PY) -m pytest --cov=synapse_channel --cov-report=term-missing

preflight: lint typecheck test reuse manifest-check ## Full local gate before a commit

preflight-fast: lint ## Lint-only gate (fast)

reuse: ## Check SPDX/REUSE 3.x licensing compliance
	$(PY) -m reuse lint

manifest: ## Regenerate the README capability snapshot
	$(PY) tools/capability_manifest.py --update

manifest-check: ## Fail if the README capability snapshot is stale
	$(PY) tools/capability_manifest.py --check

build: ## Build the sdist and wheel
	$(PY) -m build

docs: ## Serve the documentation site locally
	$(PY) -m mkdocs serve

docs-build: ## Build the documentation site (strict)
	$(PY) -m mkdocs build --strict

bench: ## Run the committed benchmark harnesses
	$(PY) benchmarks/coordination_wire_benchmark.py
	$(PY) benchmarks/relay_token_benchmark.py
	$(PY) benchmarks/routing_benchmark.py
	$(PY) benchmarks/scalability_benchmark.py
	$(PY) benchmarks/sustained_write_benchmark.py
	$(PY) benchmarks/a2a_bridge_benchmark.py
	$(PY) benchmarks/coding_fleet_benchmark.py
	$(PY) benchmarks/verified_completion_benchmark.py
	$(PY) benchmarks/contract_conflict_benchmark.py

BENCH_RUNS ?= 5
REPEATED_HARNESSES := coordination_wire scalability sustained_write a2a_bridge coding_fleet \
	verified_completion contract_conflict

bench-repeated: ## Repeat the timed harnesses and state the uncertainty of their results
	for name in $(REPEATED_HARNESSES); do \
		$(PY) benchmarks/repeated_runs.py --runs $(BENCH_RUNS) benchmarks/$${name}_benchmark.py \
			|| exit 1; \
	done

vendor-watch: ## Check official vendor releases against verified host versions
	$(PY) tools/vendor_watch.py --strict --report build/vendor-watch-report.json

vendor-discovery: ## Review bounded public vendor and provider candidate feeds
	$(PY) tools/vendor_discovery.py --strict --report build/vendor-discovery.json \
		--next-catalog build/vendor-catalog-proposal.json

clean: ## Remove build artefacts and caches
	rm -rf build dist *.egg-info src/*.egg-info .pytest_cache .ruff_cache \
		.mypy_cache .coverage htmlcov site
	find . -type d -name __pycache__ -not -path "./.venv/*" -exec rm -rf {} +
