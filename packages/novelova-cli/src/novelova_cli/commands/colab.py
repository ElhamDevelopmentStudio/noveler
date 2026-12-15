import json
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import typer
from rich.prompt import Prompt

from novelova_cli.client import NovelovaClient, NovelovaCliError
from novelova_cli.commands.projects import _resolve_project_id
from novelova_cli.output import (
    output_result,
    print_error,
    print_panel,
    print_success,
    print_table,
)

app = typer.Typer(help="Server-side Google Colab GPU pool management and remote job dispatch")


def _read_local_colab_token_json(profile: str = "default") -> str | None:
    """Read local Google Colab OAuth2 token JSON from isolated profile, legacy file, or OS keyring."""
    clean = (profile or "default").strip()
    candidates: list[Path] = []
    if clean and clean.lower() != "default":
        candidates.append(
            Path.home()
            / ".novelova"
            / "colab_profiles"
            / clean
            / ".config"
            / "colab-cli"
            / "token.json"
        )
    else:
        candidates.append(Path.home() / ".config" / "colab-cli" / "token.json")

    for path in candidates:
        if path.is_file():
            raw = path.read_text(encoding="utf-8").strip()
            if raw:
                return raw

    if clean.lower() == "default":
        # 1. Try keyring in current Python environment
        try:
            import keyring  # type: ignore

            val = keyring.get_password("google-colab-cli", "oauth_token")
            if val:
                return val.strip()
        except Exception:
            pass

        # 2. Fallback: read via macOS Keychain (`security`) if on macOS
        if sys.platform == "darwin":
            try:
                res = subprocess.run(
                    [
                        "security",
                        "find-generic-password",
                        "-s",
                        "google-colab-cli",
                        "-a",
                        "oauth_token",
                        "-w",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip()
            except Exception:
                pass

    return None


@app.command("list")
def list_accounts(
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """List all configured server-side Google Colab accounts and compute unit balances."""
    client = NovelovaClient()
    try:
        accounts = client.get("/profile/colab/accounts")
        if json_output:
            output_result(accounts, is_json=True)
            return

        columns = [
            "ID",
            "Label",
            "GPU",
            "Status",
            "Balance (CU)",
            "Active VMs",
            "Priority",
            "Active",
        ]
        rows = []
        for a in accounts:
            bal = a.get("compute_units_balance")
            bal_str = f"{bal:.2f}" if isinstance(bal, (int, float)) else "—"
            rows.append(
                [
                    a.get("id"),
                    a.get("label"),
                    a.get("default_gpu", "T4"),
                    a.get("status"),
                    bal_str,
                    str(a.get("active_assignments", 0)),
                    str(a.get("priority", 1)),
                    "✓ Yes" if a.get("is_active") else "✗ No",
                ]
            )
        print_table("Google Colab Server-Side GPU Pool", columns, rows)
    except NovelovaCliError as e:
        print_error(f"Failed to list Colab accounts: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("add")
def add_account(
    label: str = typer.Option(None, "--label", "-l", help="Display label for this Colab account"),
    file: Path = typer.Option(None, "--file", "-f", help="Path to Google OAuth2 token.json file"),
    credentials_json: str = typer.Option(
        None, "--credentials-json", help="Raw Google OAuth2 credentials JSON string"
    ),
    gpu: str = typer.Option(
        "T4", "--gpu", "-g", help="Default GPU accelerator (T4, L4, A100, H100)"
    ),
    priority: int = typer.Option(1, "--priority", "-p", help="Dispatch priority (1 = highest)"),
    verify: bool = typer.Option(
        True, "--verify/--no-verify", help="Verify OAuth2 token against Google Colab before saving"
    ),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Add a Google Colab account to your Novelova server-side GPU pool."""
    if not label:
        label = Prompt.ask("Enter a label for this Colab account", default="primary-colab")

    raw_json = credentials_json
    if not raw_json and file is not None:
        if not file.is_file():
            print_error(f"Credentials file not found: {file}", is_json=json_output)
            raise typer.Exit(1)
        raw_json = file.read_text(encoding="utf-8").strip()

    if not raw_json:
        raw_json = Prompt.ask("Paste Google Colab OAuth2 token JSON", password=True)

    # Quick local JSON sanity check
    try:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict) or not parsed.get("refresh_token"):
            raise ValueError("Missing refresh_token")
    except Exception as exc:
        print_error(f"Invalid OAuth2 credentials JSON: {exc}", is_json=json_output)
        raise typer.Exit(1)

    client = NovelovaClient()
    try:
        payload = {
            "label": label.strip(),
            "credentials_json": raw_json.strip(),
            "default_gpu": gpu.strip().upper(),
            "priority": priority,
            "is_active": True,
            "verify_first": verify,
        }
        res = client.post("/profile/colab/accounts", json_data=payload)
        if json_output:
            output_result(res, is_json=True)
        else:
            bal = res.get("compute_units_balance")
            bal_note = f" — {bal:.2f} CU" if isinstance(bal, (int, float)) else ""
            print_success(
                f"Colab account '{res.get('label')}' ({res.get('default_gpu')}) added to server pool "
                f"(ID: {res.get('id')}{bal_note})."
            )
    except NovelovaCliError as e:
        print_error(f"Failed to add Colab account: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("login")
def oauth_login(
    label: str = typer.Option(
        None, "--label", "-l", help="Optional label (defaults to your Google email)"
    ),
    gpu: str = typer.Option(
        "T4", "--gpu", "-g", help="Default GPU accelerator (T4, L4, A100, H100)"
    ),
    priority: int = typer.Option(1, "--priority", "-p", help="Dispatch priority (1 = highest)"),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Print OAuth URL instead of opening browser"
    ),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Connect a Google Colab account to your Novelova server pool via Google OAuth2."""
    client = NovelovaClient()
    try:
        start_res = client.get("/profile/colab/oauth/start")
        auth_url = start_res.get("auth_url")
        state = start_res.get("state")
        if not auth_url:
            print_error("Server did not return an OAuth authorization URL.", is_json=json_output)
            raise typer.Exit(1)

        if not no_browser:
            webbrowser.open(auth_url)

        typer.echo("\nOpen this URL in your browser to authorize Google Colab:\n")
        typer.echo(f"  {auth_url}\n")
        code = Prompt.ask("Paste the authorization code shown by Google").strip()
        if not code:
            print_error("Authorization code cannot be empty.", is_json=json_output)
            raise typer.Exit(1)

        payload: dict[str, Any] = {
            "code": code,
            "state": state,
            "default_gpu": gpu.strip().upper(),
            "priority": priority,
            "is_active": True,
        }
        if label:
            payload["label"] = label.strip()

        res = client.post("/profile/colab/oauth/exchange", json_data=payload)
        if json_output:
            output_result(res, is_json=True)
        else:
            bal = res.get("compute_units_balance")
            bal_note = f" | Balance: {bal:.2f} CU" if isinstance(bal, (int, float)) else ""
            print_success(
                f"Connected Google Colab account '{res.get('label')}' ({res.get('default_gpu')}, "
                f"ID: {res.get('id')}{bal_note})."
            )
    except NovelovaCliError as e:
        print_error(f"Google Colab OAuth login failed: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("import-local")
def import_local_account(
    label: str = typer.Option(
        "primary-colab", "--label", "-l", help="Label for this Colab account"
    ),
    profile: str = typer.Option(
        "default",
        "--profile",
        help="Local colab-cli profile ('default' uses OS keyring / ~/.config/colab-cli/token.json)",
    ),
    gpu: str = typer.Option(
        "T4", "--gpu", "-g", help="Default GPU accelerator (T4, L4, A100, H100)"
    ),
    priority: int = typer.Option(1, "--priority", "-p", help="Dispatch priority (1 = highest)"),
    verify: bool = typer.Option(True, "--verify/--no-verify", help="Verify token before saving"),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Import your existing local `colab login` OAuth2 token into your Novelova server profile."""
    raw_json = _read_local_colab_token_json(profile=profile)
    if not raw_json:
        print_error(
            f"Could not find local Colab OAuth2 token for profile '{profile}'. "
            "Run `colab login` first or pass `--file /path/to/token.json` to `novelova colab add`.",
            is_json=json_output,
        )
        raise typer.Exit(1)

    client = NovelovaClient()
    try:
        payload = {
            "label": label.strip(),
            "credentials_json": raw_json,
            "default_gpu": gpu.strip().upper(),
            "priority": priority,
            "is_active": True,
            "verify_first": verify,
        }
        res = client.post("/profile/colab/accounts", json_data=payload)
        if json_output:
            output_result(res, is_json=True)
        else:
            bal = res.get("compute_units_balance")
            bal_note = f" | Balance: {bal:.2f} CU" if isinstance(bal, (int, float)) else ""
            print_success(
                f"Imported local Colab profile '{profile}' as '{res.get('label')}' "
                f"({res.get('default_gpu')}, ID: {res.get('id')}{bal_note})."
            )
    except NovelovaCliError as e:
        print_error(f"Failed to import local Colab token: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("test")
def test_account(
    account_id: str = typer.Argument(..., help="Colab account ID to test"),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Verify OAuth2 token and fetch live Google Colab compute unit balance."""
    client = NovelovaClient()
    try:
        res = client.post(f"/profile/colab/accounts/{account_id}/test")
        if json_output:
            output_result(res, is_json=True)
        else:
            if res.get("success"):
                print_success(f"Colab account test PASSED: {res.get('message', 'Valid')}")
            else:
                print_error(
                    f"Colab account test FAILED: {res.get('message', 'Invalid credentials')}"
                )
    except NovelovaCliError as e:
        print_error(f"Test request failed: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("delete")
def delete_account(
    account_id: str = typer.Argument(..., help="Colab account ID to remove"),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Remove a Google Colab account from your server-side GPU pool."""
    client = NovelovaClient()
    try:
        client.delete(f"/profile/colab/accounts/{account_id}")
        if json_output:
            output_result({"deleted_account_id": account_id}, is_json=True)
        else:
            print_success(f"Colab account '{account_id}' removed from pool.")
    except NovelovaCliError as e:
        print_error(f"Failed to delete Colab account: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("status")
def pool_status(
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Display overall server-side Google Colab GPU pool capacity and compute units."""
    client = NovelovaClient()
    try:
        summary = client.get("/profile/colab/summary")
        if json_output:
            output_result(summary, is_json=True)
            return

        content = (
            f"Configured Accounts: [bold]{summary.get('total_accounts', 0)}[/bold]\n"
            f"Active Accounts: [bold green]{summary.get('active_accounts', 0)}[/bold green]\n"
            f"Available Now: [bold cyan]{summary.get('available_accounts', 0)}[/bold cyan] "
            f"(In Use: {summary.get('in_use_accounts', 0)}, Exhausted: {summary.get('exhausted_accounts', 0)})\n"
            f"Total Compute Units: [green]{summary.get('total_compute_units', 0.0):.2f} CU[/green]"
        )
        print_panel("Google Colab Server-Side GPU Pool Status", content)
    except NovelovaCliError as e:
        print_error(f"Failed to get Colab pool status: {e.message}", is_json=json_output)
        raise typer.Exit(1)


@app.command("voice-design")
def trigger_server_voice_design(
    project: str = typer.Option(..., "--project", "-p", help="Project ID or name"),
    account_id: str = typer.Option(
        None, "--account-id", "-a", help="Specific server-side Colab account ID (optional)"
    ),
    character_ids: list[str] = typer.Option(
        None, "--character-id", "-c", help="Character ID(s) to design (omit for all unassigned)"
    ),
    auto_assign: bool = typer.Option(
        True, "--auto-assign/--no-auto-assign", help="Auto-assign voices"
    ),
    wait: bool = typer.Option(True, "--wait/--no-wait", help="Wait for server job to finish"),
    download_dir: Path = typer.Option(
        None, "--download-dir", "-o", help="Download generated WAV files locally once finished"
    ),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON"),
) -> None:
    """Trigger a server-side Qwen3-TTS VoiceDesign job on your Colab GPU pool and optionally download results."""
    client = NovelovaClient()
    try:
        project_id = _resolve_project_id(client, project)
        payload: dict[str, Any] = {
            "project_id": project_id,
            "compute_provider": "colab",
            "auto_assign": auto_assign,
        }
        if account_id:
            payload["colab_account_id"] = account_id
        if character_ids:
            payload["character_ids"] = list(character_ids)

        job = client.post("/voice-design/start", json_data=payload)
        job_id = job.get("id")
        if not wait:
            if json_output:
                output_result(job, is_json=True)
            else:
                print_success(f"Server-side Colab VoiceDesign job started: {job_id}")
            return

        if not json_output:
            print_success(
                f"Dispatched VoiceDesign job {job_id} on server-side Google Colab GPU. Polling progress..."
            )

        while True:
            time.sleep(5)
            job = client.get(f"/voice-design/{job_id}")
            status = job.get("status")
            if not json_output:
                typer.echo(
                    f"  [{status}] {job.get('completed_characters', 0)}/{job.get('total_characters', 0)} "
                    f"— {job.get('current_step') or ''}"
                )
            if status in ("completed", "failed", "cancelled"):
                break

        if download_dir and job.get("status") == "completed":
            download_dir.mkdir(parents=True, exist_ok=True)
            with httpx.Client(timeout=60.0) as dl_client:
                for item in job.get("results") or []:
                    url = item.get("audio_url")
                    if not url:
                        continue
                    safe_name = (
                        "".join(
                            ch if ch.isalnum() or ch in ("-", "_") else "_"
                            for ch in (
                                item.get("voice_name") or item.get("character_name") or "voice"
                            )
                        ).strip("_")
                        or "voice"
                    )
                    out_path = download_dir / f"{safe_name}.wav"
                    resp = dl_client.get(url)
                    if resp.status_code == 200:
                        out_path.write_bytes(resp.content)
                        if not json_output:
                            print_success(f"Downloaded {out_path}")

        if json_output:
            output_result(job, is_json=True)
        elif job.get("status") == "completed":
            print_success(f"Server-side Colab VoiceDesign job {job_id} completed!")
        else:
            print_error(
                f"VoiceDesign job {job_id} ended with status '{job.get('status')}': {job.get('error_message')}"
            )
            raise typer.Exit(1)
    except NovelovaCliError as e:
        print_error(f"Colab VoiceDesign failed: {e.message}", is_json=json_output)
        raise typer.Exit(1)
