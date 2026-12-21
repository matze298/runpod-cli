"""Unified Typer command-line application for Runpod."""

import json
import logging
import os
from pathlib import Path
from typing import Annotated

import httpx
import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table
from rich.text import Text

from runpod_cli.catalog import Cloud, ResourceKind, RunpodCatalog
from runpod_cli.detached import submit_command as detached_submit_command
from runpod_cli.diagnostics import check_configuration
from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.read_api import RunpodReadAPI
from runpod_cli.run_commands import app as runs_app
from runpod_cli.submission import submit_command

app = typer.Typer(help="Discover resources and submit workloads to Runpod.", pretty_exceptions_show_locals=False)
app.command(
    "submit-attached",
    help="Run the project's bootstrap script, retrieve outputs, and stop the Pod for log inspection.",
    epilog="Resources: Runpod console (https://www.runpod.io/console). See the package README for setup.",
)(submit_command)
app.command(
    "submit",
    help="Launch a detached run that stores its results in R2; optionally add --watch for live logs.",
)(detached_submit_command)
app.add_typer(runs_app, name="runs")


@app.callback()
def configure(
    env_file: Annotated[Path | None, typer.Option(envvar="RUNPOD_ENV_FILE", exists=True, dir_okay=False)] = None,
) -> None:
    """Load explicitly selected configuration without overriding the shell environment."""
    if env_file is not None:
        load_dotenv(env_file, override=False)


def _display(value: object) -> str:
    return "Unknown" if value is None else str(value)


def render_catalog(
    records: dict[str, list[dict[str, object]]], console: Console, *, cloud: Cloud, vcpus: int, count: int
) -> None:
    """Render hardware, availability and advertised rates using literal text cells."""
    for category, resources in records.items():
        gpu = category == "gpus"
        title = f"GPUs ({cloud}, {count} GPU)" if gpu else f"CPUs ({vcpus} vCPUs)"
        table = Table(title=title)
        table.add_column("Resource ID")
        table.add_column("VRAM (GB)" if gpu else "vCPU range")
        if not gpu:
            table.add_column("RAM GB/vCPU")
        table.add_column("Stock")
        table.add_column("USD/GPU/h" if gpu else "USD/vCPU/h", justify="right")
        for record in resources:
            price = record.get("price")
            rate = price.get(str(cloud) if gpu else "securePerVcpu") if isinstance(price, dict) else None
            stock = _display(record.get("availability"))
            style = {"HIGH": "green", "MEDIUM": "yellow", "LOW": "yellow", "NONE": "red"}.get(stock, "")
            row = [Text(_display(record.get("id")))]
            if gpu:
                row.append(Text(_display(record.get("memory"))))
            else:
                limits = record.get("vcpu")
                bounds = (
                    f"{_display(limits.get('min'))}-{_display(limits.get('max'))}"
                    if isinstance(limits, dict)
                    else "Unknown"
                )
                row.extend([Text(bounds), Text(_display(record.get("ramGbPerVcpu")))])
            row.extend([Text(stock, style=style), Text(_display(rate))])
            table.add_row(*row)
        console.print(table)
        if not resources:
            console.print("No matching catalog entries.")


def _show_resources(  # ruff: ignore[too-many-parameters] - shared CLI options.
    kind: ResourceKind,
    *,
    cloud: Cloud = Cloud.SECURE,
    vcpus: int = 2,
    count: int = 1,
    include_unavailable: bool,
    json_output: bool,
) -> None:
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY with catalog:read access."
        raise typer.BadParameter(message)
    if kind == ResourceKind.CPU and vcpus & (vcpus - 1):
        message = "CPU vCPU count must be a power of two."
        raise typer.BadParameter(message)
    try:
        with httpx.Client(timeout=20.0) as client:
            records = RunpodCatalog(client, api_key).list_resources(
                kind, cloud=cloud, vcpus=vcpus, count=count, include_unavailable=include_unavailable
            )
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    if json_output:
        typer.echo(json.dumps(records, indent=2))
    else:
        render_catalog(records, Console(), cloud=cloud, vcpus=vcpus, count=count)


@app.command("get-gpus")
def get_gpus(
    *,
    cloud: Annotated[Cloud, typer.Option(help="GPU cloud placement.")] = Cloud.SECURE,
    count: Annotated[int, typer.Option(min=1, help="Number of GPUs requested.")] = 1,
    include_unavailable: Annotated[bool, typer.Option(help="Include explicitly unavailable entries.")] = False,
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable catalog records.")] = False,
) -> None:
    """List GPU types, availability and advertised prices."""
    _show_resources(
        ResourceKind.GPU, cloud=cloud, count=count, include_unavailable=include_unavailable, json_output=json_output
    )


@app.command("get-cpus")
def get_cpus(
    *,
    vcpus: Annotated[int, typer.Option(min=2, help="CPU availability tier (power of two).")] = 2,
    include_unavailable: Annotated[bool, typer.Option(help="Include explicitly unavailable entries.")] = False,
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable catalog records.")] = False,
) -> None:
    """List CPU flavors, availability and advertised prices."""
    _show_resources(ResourceKind.CPU, vcpus=vcpus, include_unavailable=include_unavailable, json_output=json_output)


@app.command("get-pods")
def get_pods(
    *,
    json_output: Annotated[bool, typer.Option("--json", help="Emit Pod metadata as JSON.")] = False,
) -> None:
    """List existing Pods without exposing their container environment.

    Raises:
        BadParameter: API key is missing.
        Exit: Pod listing failed.
    """
    api_key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not api_key:
        message = "Set RUNPOD_API_KEY with pods:read access."
        raise typer.BadParameter(message)
    try:
        with httpx.Client(timeout=20.0) as client:
            records = RunpodReadAPI(client, api_key).list_pods()
    except SubmissionRuntimeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    if json_output:
        typer.echo(json.dumps(records, indent=2))
        return
    table = Table(title="Existing Runpod Pods")
    for title in ("ID", "Name", "Status", "Compute", "Cloud", "Data center", "USD/h"):
        table.add_column(title)
    for record in records:
        fields = ("id", "name", "status", "compute", "cloud", "dataCenterId", "cost")
        table.add_row(*(Text(_display(record.get(key))) for key in fields))
    Console().print(table)
    if not records:
        typer.echo("No Pods found.")


@app.command()
def doctor(
    project_dir: Annotated[Path, typer.Option(file_okay=False, help="Local project to validate.")] = Path(),
) -> None:
    """Validate local configuration and read-only Runpod API access.

    Raises:
        Exit: One or more checks failed.
    """
    with httpx.Client(timeout=20.0) as client:
        checks = check_configuration(project_dir, os.environ, client)
    table = Table(title="Runpod configuration checks")
    table.add_column("Check")
    table.add_column("Result")
    for name, error in checks.items():
        table.add_row(Text(name), Text(error or "OK", style="red" if error else "green"))
    Console().print(table)
    if any(checks.values()):
        raise typer.Exit(1)


def main() -> None:
    """Run the unified Runpod application.

    Raises:
        Exit: A submission or storage operation failed.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(markup=True, show_level=False, show_path=False, show_time=False)],
    )
    try:
        app()
    except (SubmissionError, SubmissionRuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


if __name__ == "__main__":
    main()
