"""Pixel-run verification: detect and run test/lint commands in a worktree."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Literal

from pixel.config import PixelConfig, load_config

from .events import Diff, VerificationCheck, VerificationResult

DEFAULT_MAX_VERIFY_BYTES = 8_192

_TEST_CMD_RE = re.compile(
    r"^(?:uv\s+run\s+)?(?:pytest|python\s+-m\s+(?:pytest|unittest)|npm\s+test|pnpm\s+test)\b[^\n#]*"
)
_LINT_CMD_RE = re.compile(r"^(?:uv\s+run\s+)?(?:ruff\s+check\b[^\n#]*|npm\s+run\s+lint\b[^\n#]*)")


def _extract_agents_md_commands(agents_md: Path) -> tuple[str | None, str | None]:
    if not agents_md.is_file():
        return None, None
    test_cmd: str | None = None
    lint_cmd: str | None = None
    for raw_line in agents_md.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip().lstrip("$ ").strip("`").strip()
        if not line:
            continue
        # Handle chained commands like `uv run ruff check . && uv run ruff format --check .`
        parts = [p.strip() for p in line.split("&&")]
        for part in parts:
            if test_cmd is None and _TEST_CMD_RE.match(part):
                test_cmd = part
            if lint_cmd is None and _LINT_CMD_RE.match(part):
                lint_cmd = part
        if test_cmd is not None and lint_cmd is not None:
            break
    return test_cmd, lint_cmd


def detect_verify_commands(
    worktree: Path,
    *,
    config: PixelConfig | None = None,
) -> tuple[str | None, str | None]:
    """Detect `(test_command, lint_command)` from config, `AGENTS.md`, or repo files."""
    cfg = config if config is not None else load_config()
    test_cmd = cfg.verification.test_command
    lint_cmd = cfg.verification.lint_command

    if test_cmd is None or lint_cmd is None:
        md_test, md_lint = _extract_agents_md_commands(worktree / "AGENTS.md")
        if test_cmd is None:
            test_cmd = md_test
        if lint_cmd is None:
            lint_cmd = md_lint

    if test_cmd is None:
        if (worktree / "pyproject.toml").is_file() or (worktree / "tests").is_dir():
            test_cmd = "pytest -q"
        elif (worktree / "package.json").is_file():
            try:
                pkg = json.loads((worktree / "package.json").read_text(encoding="utf-8"))
                if isinstance(pkg.get("scripts"), dict) and "test" in pkg["scripts"]:
                    test_cmd = "npm test"
            except (OSError, json.JSONDecodeError):
                pass

    return test_cmd, lint_cmd


def _run_check(
    kind: Literal["test", "lint"],
    command: str,
    worktree: Path,
    *,
    timeout_seconds: float,
    max_bytes: int = DEFAULT_MAX_VERIFY_BYTES,
) -> VerificationCheck:
    try:
        proc = subprocess.run(
            command,
            cwd=worktree,
            shell=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
        raw_out = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
        returncode = proc.returncode
        ok = returncode == 0
    except subprocess.TimeoutExpired as exc:
        raw_out = f"Command timed out after {timeout_seconds}s: {exc}"
        returncode = -1
        ok = False

    encoded = raw_out.encode("utf-8")
    truncated = len(encoded) > max_bytes
    output = encoded[:max_bytes].decode("utf-8", errors="replace") if truncated else raw_out
    return VerificationCheck(
        kind=kind,
        command=command,
        ok=ok,
        returncode=returncode,
        output=output,
        truncated=truncated,
    )


def run_worktree_verification(
    worktree: Path,
    *,
    config: PixelConfig | None = None,
) -> VerificationResult:
    """Run detected test and lint commands inside `worktree` and return structured results."""
    cfg = config if config is not None else load_config()
    test_cmd, lint_cmd = detect_verify_commands(worktree, config=cfg)

    checks: list[VerificationCheck] = []
    if test_cmd:
        checks.append(
            _run_check(
                "test",
                test_cmd,
                worktree,
                timeout_seconds=cfg.verification.timeout_seconds,
            )
        )
    if lint_cmd:
        checks.append(
            _run_check(
                "lint",
                lint_cmd,
                worktree,
                timeout_seconds=cfg.verification.timeout_seconds,
            )
        )

    if not checks:
        return VerificationResult(ok=True, checks=[], summary="No test or lint commands detected.")

    overall_ok = all(c.ok for c in checks)
    parts = [f"{c.kind}: {'PASS' if c.ok else 'FAIL'} ({c.command})" for c in checks]
    return VerificationResult(ok=overall_ok, checks=checks, summary="; ".join(parts))


def attach_verification_to_diff(
    diff: Diff,
    worktree: Path,
    *,
    config: PixelConfig | None = None,
) -> Diff:
    """Run verification in `worktree` and attach the `VerificationResult` to `diff`."""
    result = run_worktree_verification(worktree, config=config)
    return diff.model_copy(update={"verification": result})
