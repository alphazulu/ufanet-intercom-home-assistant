"""Reap child processes before callers release media resources."""

import asyncio
from contextlib import suppress


async def async_communicate(
    process: asyncio.subprocess.Process, timeout: float
) -> tuple[bytes, bytes]:
    """Stop and drain a process on timeout or task cancellation."""
    try:
        return await asyncio.wait_for(process.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        with suppress(ProcessLookupError):
            process.kill()
        await process.communicate()
        raise
