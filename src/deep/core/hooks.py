"""
deep.core.hooks
~~~~~~~~~~~~~~~

Repository hook system for extensibility.
Supports pre-commit, pre-push, post-merge, etc.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, List

from deep.core.errors import DeepError

class HookError(DeepError):
    """Raised when a hook fails."""
    pass

def _interpreter(hook: Path) -> List[str]:
    """What runs *hook*. Windows does not know ``#!`` lines."""
    if hook.suffix == ".py":
        return [sys.executable]
    if sys.platform != "win32" or hook.suffix:
        return []
    with hook.open("rb") as f:
        line = f.readline(200)
    if not line.startswith(b"#!"):
        return []
    words = line[2:].decode("utf-8", "replace").split()
    name = words[-1].rsplit("/", 1)[-1] if words else ""
    if name.startswith("python"):
        return [sys.executable]
    program = shutil.which(name) or shutil.which("sh")
    if program is None:
        raise HookError(f"Hook '{hook.name}' needs '{name}', which is not installed.")
    return [program]


def run_hook(dg_dir: Path, hook_name: str, args: Optional[List[str]] = None) -> bool:
    """Run a repository hook script.
    
    Hooks are located in .deep/hooks/<hook_name>.
    <hook_name>.py runs everywhere; Windows also looks for .bat, .exe and .cmd.
    
    Args:
        dg_dir: Path to the .deep directory.
        hook_name: Name of the hook (e.g., 'pre-commit').
        args: Optional list of command-line arguments.
        
    Returns:
        True if the hook succeeded or doesn't exist.
        
    Raises:
        HookError: If the hook script fails (returns non-zero).
    """
    hooks_dir = dg_dir / "hooks"
    if not hooks_dir.exists():
        return True
        
    # Find the hook script
    hook_path = None
    possible_extensions = ["", ".bat", ".exe", ".py", ".cmd"] if sys.platform == "win32" else ["", ".py"]
        
    for ext in possible_extensions:
        p = hooks_dir / f"{hook_name}{ext}"
        if p.exists() and (os.access(p, os.X_OK) or p.suffix == ".py"):
            hook_path = p
            break
            
    if not hook_path:
        return True
        
    cmd = [*_interpreter(hook_path), str(hook_path)]
        
    if args:
        cmd.extend(args)
        
    try:
        # Run the hook
        result = subprocess.run(
            cmd,
            cwd=dg_dir.parent,
            capture_output=True,
            text=True,
            env={**os.environ, "DEEP_DIR": str(dg_dir)}
        )
        
        if result.returncode != 0:
            error_msg = result.stderr or result.stdout or "Unknown error"
            raise HookError(f"Hook '{hook_name}' failed (exit {result.returncode}):\n{error_msg}")
            
        return True
    except Exception as e:
        if isinstance(e, HookError):
            raise
        raise HookError(f"Failed to execute hook '{hook_name}': {e}")
