"""Provides standalone methods for common data manipulation, core-budget resolution, and AI agent call guarding."""

from .standalone_methods import (
    ensure_list,
    error_format,
    chunk_iterable,
    guard_agent_call,
    resolve_worker_count,
    convert_array_to_bytes,
    convert_bytes_to_array,
    convert_bytes_to_scalar,
    convert_scalar_to_bytes,
    resolve_parallel_job_capacity,
)

__all__ = [
    "chunk_iterable",
    "convert_array_to_bytes",
    "convert_bytes_to_array",
    "convert_bytes_to_scalar",
    "convert_scalar_to_bytes",
    "ensure_list",
    "error_format",
    "guard_agent_call",
    "resolve_parallel_job_capacity",
    "resolve_worker_count",
]
