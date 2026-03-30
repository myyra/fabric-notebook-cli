# AGENTS.md

Direct CLI for executing Microsoft Fabric notebooks from local notebook files.

## Development Commands

- Format: `ruff format`
- Type checking: `pyright`
- Lint: `ruff check`
  - Fix fixable issues with `ruff check --fix`
- Run tests: `pytest -q`
- Run integration tests: `pytest -m integration --integration-notebook-path "<notebook path>"`
