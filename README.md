# fabric-notebook

Execute whole Microsoft Fabric notebooks or selected cells directly from local notebook files against Fabric runtime.

## What It Does

`fabric-notebook` works from a local checkout of a Fabric project. Every execution-oriented command takes an explicit notebook path, resolves the matching local notebook artifact from `.platform` metadata, and talks to Fabric directly through session REST calls plus kernel-channel WebSocket traffic.

There is no public proxy server mode in this CLI.

## Requirements

- Python 3.12+
- `uv`
- A local checkout of the Fabric project you want to execute
- A `.fabric-notebook.yml` file in that project root

Create `.fabric-notebook.yml` in the Fabric project root:

```yaml
workspace_name: My Workspace Name
workspace_dir: path/to/fabric/project
```

`workspace_dir` is optional. When set, relative notebook paths and `session list`
path mapping are rooted at that repository subdirectory instead of the checkout
root.

## Authentication

```bash
uv run fabric-notebook auth login
uv run fabric-notebook auth status
uv run fabric-notebook auth logout
```

If you prefer to inject a token directly, set `AAD` in the environment. The value may include or omit the `Bearer ` prefix.

## Notebook Paths

Accepted inputs:

- path to a `.Notebook/` directory
- path to `notebook-content.ipynb`
- path to `notebook-content.py`

Resolution rules:

- if the input is a directory, prefer `notebook-content.ipynb`, otherwise use `notebook-content.py`
- if both source files exist, use `.ipynb` unless `--source-format py|ipynb` is passed
- if `workspace_dir` is configured, relative paths are resolved from that subdirectory
- CLI state is keyed by the canonical absolute source path

## Commands

```text
fabric-notebook auth login
fabric-notebook auth status
fabric-notebook auth logout

fabric-notebook cells list <notebook-path>
fabric-notebook cells show <notebook-path> --index CELL_INDEX
fabric-notebook cells show <notebook-path> --id CELL_ID

fabric-notebook session start <notebook-path> [--wait]
fabric-notebook session status <notebook-path>
fabric-notebook session close <notebook-path>
fabric-notebook session list

fabric-notebook run <notebook-path>
fabric-notebook run <notebook-path> --index CELL_INDEX
```

`CELL_INDEX` supports:

- `2`
- `2..4`
- `2,3,6`

## Notes

- `run` creates or reuses the matching Fabric session automatically and waits until the kernel is ready before executing cells.
- `session list` shows visible Fabric notebook sessions in the configured workspace and includes a local path when one can be mapped from the current checkout.
- `cells show --id` only works when the source notebook has a real stable cell id. Fabric `notebook-content.py` sources are index-based.
