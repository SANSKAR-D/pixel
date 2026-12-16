"""Pixel coding backend interfaces and event models."""

from .backend import CodingBackend
from .events import (
    CodingEvent,
    CodingEventType,
    Diff,
    TaskHandle,
    TaskStatus,
    VerificationCheck,
    VerificationResult,
)
from .opencode_backend import OpenCodeBackend, PermissionDecision, PermissionHandler
from .verify import attach_verification_to_diff, detect_verify_commands, run_worktree_verification
from .workspace import (
    WorktreeInfo,
    apply_worktree,
    create_worktree,
    diff_worktree,
    revert_worktree,
)

__all__ = [
    "CodingBackend",
    "CodingEvent",
    "CodingEventType",
    "Diff",
    "OpenCodeBackend",
    "PermissionDecision",
    "PermissionHandler",
    "TaskHandle",
    "TaskStatus",
    "VerificationCheck",
    "VerificationResult",
    "WorktreeInfo",
    "apply_worktree",
    "attach_verification_to_diff",
    "create_worktree",
    "detect_verify_commands",
    "diff_worktree",
    "revert_worktree",
    "run_worktree_verification",
]
