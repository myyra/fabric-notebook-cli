"""Top-level CLI application wiring and process entrypoint behavior."""

from __future__ import annotations

from importlib.metadata import version
from typing import Annotated

from cyclopts import App, Group, Parameter

from fabric_notebook.cli.commands.auth import auth_app
from fabric_notebook.cli.commands.cells import cells_app
from fabric_notebook.cli.commands.run import run_command
from fabric_notebook.cli.commands.session import session_app
from fabric_notebook.cli.shared import configure_logging

cli = App(
    name="fabric-notebook",
    help="Execute whole Fabric notebooks or individual cells directly from local notebook files.",
    version=version("fabric-notebook"),
    backend="asyncio",
    help_formatter="plain",
    error_formatter=str,
    group_parameters=Group("Options"),
)

root_options_group = Group("Options")
cli["--help"].group = root_options_group
cli["--version"].group = root_options_group
cli.meta.group_parameters = Group("Global Options", sort_key=0)

cli.command(auth_app)
cli.command(cells_app)
cli.command(session_app)
cli.command(run_command, name="run", help="Execute a local notebook or a selected subset of its cells.")


@cli.meta.default
def cli_launcher(
    *tokens: Annotated[
        str,
        Parameter(show=False, allow_leading_hyphen=True),
    ],
    debug: Annotated[
        bool,
        Parameter(help="Enable verbose debug logging.", negative=()),
    ] = False,
) -> None:
    """Parse global options before dispatching to the main CLI app."""
    configure_logging(debug=debug)
    cli(tokens)


def main() -> None:
    """Run the public CLI through the meta-app entrypoint."""
    cli.meta()


__all__ = ["cli", "main"]
