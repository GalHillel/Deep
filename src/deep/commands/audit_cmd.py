"""
deep.commands.audit_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep audit [show|report]``: the log of repository operations.
"""

from __future__ import annotations
from deep.core.errors import DeepCLIException

import datetime

from deep.core.audit import AuditLog
from deep.core.constants import DEEP_DIR
from deep.core.repository import find_repo

from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.panel import Panel

def run(args) -> None:
    console = Console()
    audit_command = getattr(args, "audit_command", "show") or "show"
    
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        console.print(f"[red]Deep: error: {exc}[/red]")
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    audit = AuditLog(dg_dir)

    if audit_command == "report":
        console.print("[blue]⚓️ Generating the audit report...[/blue]")
        report_text = audit.export_report()
        console.print(Panel(escape(report_text), title="⚓️ DEEP AUDIT REPORT", border_style="cyan"))
        return

    # Default: show entries
    try:
        entries = audit.read_all()
    except Exception as e:
        console.print(f"[red]Deep: error: Failed to read audit log: {e}[/red]")
        raise DeepCLIException(1)

    if not entries:
        console.print("[yellow]⚓️ No audit entries recorded.[/yellow]")
        return
        
    table = Table(title="⚓️ RECENT SECURITY EVENTS", title_style="bold green")
    table.add_column("TIMESTAMP", style="cyan")
    table.add_column("User", style="green")
    table.add_column("Action", style="magenta")
    table.add_column("Details")
    
    # Show last 50 entries
    for e in entries[-50:]:
        ts = datetime.datetime.fromtimestamp(e.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        table.add_row(ts, escape(e.user), escape(e.action), escape(e.details))
    
    console.print(table)
