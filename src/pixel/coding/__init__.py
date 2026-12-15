"""Pixel coding backend interfaces and event models."""

from .backend import CodingBackend
from .events import CodingEvent, CodingEventType, Diff, TaskHandle, TaskStatus

__all__ = [
    "CodingBackend",
    "CodingEvent",
    "CodingEventType",
    "Diff",
    "TaskHandle",
    "TaskStatus",
]
