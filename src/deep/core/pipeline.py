"""
deep.core.pipeline
~~~~~~~~~~~~~~~~~~

Runs the jobs of ``.deepci.yml`` (or ``.deep/pipeline.json``) one after
another and keeps their results in ``.deep/pipelines/runs``.

.. code-block:: yaml

    jobs:
      - name: test
        command: python -m pytest
        timeout: 600        # seconds, optional

Jobs run on the working directory as it is now, through the system shell and
with your environment: a pipeline is as trusted as any script in the project.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from deep.core.errors import DeepError
from deep.utils.utils import AtomicWriter

CONFIG_FILE = ".deepci.yml"
DEFAULT_TIMEOUT = 600
MAX_OUTPUT = 200_000


@dataclass
class PipelineJob:
    name: str
    command: str
    status: str = "pending"  # pending, running, success, failed, skipped
    duration: float = 0.0
    output: str = ""
    timeout: float = DEFAULT_TIMEOUT


@dataclass
class PipelineRun:
    run_id: str
    commit_sha: str
    jobs: List[PipelineJob] = field(default_factory=list)
    status: str = "pending"
    start_time: float = field(default_factory=time.time)
    github_run_id: Optional[int] = None


class PipelineRunner:
    """Creates, runs and lists pipeline runs."""

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.runs_dir = dg_dir / "pipelines" / "runs"

    def load_config(self) -> List[Dict[str, Any]]:
        """The configured jobs; empty if there is no configuration.

        Raises:
            DeepError: The configuration is invalid. A typo must not turn
                into a pipeline that succeeds without running anything.
        """
        for path in (self.dg_dir.parent / CONFIG_FILE, self.dg_dir / "pipeline.json"):
            if not path.exists():
                continue
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8"))  # JSON is valid YAML
            except (yaml.YAMLError, UnicodeDecodeError) as e:
                raise DeepError(f"{path.name} is not valid: {e}") from e
            jobs = data.get("jobs") if isinstance(data, dict) else data
            if not isinstance(jobs, list):
                raise DeepError(f"{path.name} must contain a list of 'jobs'")
            for number, job in enumerate(jobs, 1):
                if not isinstance(job, dict) or not job.get("name") or not job.get("command"):
                    raise DeepError(f"{path.name}: job {number} needs a 'name' and a 'command'")
            return jobs
        return []

    def create_run(self, commit_sha: str) -> PipelineRun:
        jobs = [PipelineJob(name=str(j["name"]), command=str(j["command"]),
                            timeout=float(j.get("timeout", DEFAULT_TIMEOUT))) for j in self.load_config()]
        base = run_id = f"run_{int(time.time())}_{commit_sha[:7]}"
        number = 2
        while (self.runs_dir / f"{run_id}.json").exists():
            run_id = f"{base}_{number}"
            number += 1
        run = PipelineRun(run_id=run_id, commit_sha=commit_sha, jobs=jobs)
        self.save_run(run)
        return run

    def save_run(self, run: PipelineRun) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        with AtomicWriter(self.runs_dir / f"{run.run_id}.json", mode="w") as f:
            f.write(json.dumps(asdict(run), indent=2))

    def run_pipeline(self, run: PipelineRun, env: Optional[Dict[str, str]] = None) -> None:
        """Run the jobs in order. After a failure the rest are skipped."""
        run.status = "running"
        failed = False
        for job in run.jobs:
            if failed:
                job.status = "skipped"
                continue
            job.status = "running"
            self.save_run(run)
            self._run_job(run, job, env or {})
            failed = job.status == "failed"
        run.status = "failed" if failed else "success"
        self.save_run(run)

    def _run_job(self, run: PipelineRun, job: PipelineJob, env: Dict[str, str]) -> None:
        start = time.perf_counter()
        environment = {**os.environ, "CI": "true", "DEEP_COMMIT": run.commit_sha, **env}
        try:
            result = subprocess.run(job.command, shell=True, cwd=str(self.dg_dir.parent), env=environment,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=job.timeout)
            output = result.stdout
            job.status = "success" if result.returncode == 0 else "failed"
            note = "" if result.returncode == 0 else f"\n[exit code {result.returncode}]"
        except subprocess.TimeoutExpired as e:
            output, job.status, note = e.stdout or b"", "failed", f"\n[stopped after {job.timeout:g}s]"
        except OSError as e:
            output, job.status, note = b"", "failed", str(e)
        job.output = output.decode("utf-8", "replace")[-MAX_OUTPUT:] + note
        job.duration = time.perf_counter() - start

    def list_runs(self) -> List[PipelineRun]:
        """All runs, newest first."""
        runs = []
        for path in self.runs_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data["jobs"] = [PipelineJob(**job) for job in data.get("jobs", [])]
                runs.append(PipelineRun(**data))
            except (ValueError, TypeError, OSError):
                continue  # damaged, or from an incompatible version
        return sorted(runs, key=lambda r: (r.start_time, r.run_id), reverse=True)
