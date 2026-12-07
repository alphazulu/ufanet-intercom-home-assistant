"""Experimental direct download of UCAMS archive clips."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
from pathlib import Path
import struct
from typing import Any
from uuid import uuid4

from aiohttp import ClientError, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import UfanetApi, UfanetApiError, UfanetResponseError

_LOGGER = logging.getLogger(__name__)
_DOWNLOAD_MIN_DURATION_SECONDS = 20
_DOWNLOAD_MAX_BYTES = 16 * 1024**3
_DOWNLOAD_CHUNK_BYTES = 1024**2
_REQUIRED_BOXES = {b"ftyp", b"moov", b"mdat"}


async def async_try_direct_mp4(
    hass: HomeAssistant,
    api: UfanetApi,
    camera_number: str,
    archive: dict[str, Any],
    output: Path,
) -> bool:
    """Commit a complete MP4 or let the caller use the regular HLS export."""
    duration = int(archive["duration"])
    # UCAMS rejects download-token requests for shorter clips, including
    # clips shortened by the end of a contiguous recording range.
    if duration < _DOWNLOAD_MIN_DURATION_SECONDS:
        return False

    temporary = output.with_name(f".{output.name}.{uuid4().hex}.part.mp4")
    stage = "download_token"
    http_status: int | None = None
    try:
        url = await api.async_get_direct_mp4_url(
            camera_number,
            start=int(archive["start"]),
            duration=duration,
            archive_url=archive["url"],
        )
        stage = "media_request"
        timeout = ClientTimeout(total=max(90, min(900, duration * 2 + 60)), sock_connect=10, sock_read=30)
        session = async_get_clientsession(hass)
        async with session.get(
            url, allow_redirects=False, timeout=timeout,
            headers={"Accept-Encoding": "identity"}, auto_decompress=False,
        ) as response:
            http_status = response.status
            if response.status != 200:
                raise UfanetResponseError("UCAMS direct download was rejected")
            length = response.content_length
            if length is not None and length > _DOWNLOAD_MAX_BYTES:
                raise UfanetResponseError("UCAMS direct download exceeds the size limit")

            stage = "media_signature"
            prefix = await response.content.readexactly(8)
            if prefix[4:] != b"ftyp":
                raise UfanetResponseError("UCAMS direct download is not an MP4 file")
            received = len(prefix)
            await _async_append(hass, temporary, prefix)
            stage = "media_transfer"
            async for chunk in response.content.iter_chunked(_DOWNLOAD_CHUNK_BYTES):
                received += len(chunk)
                if received > _DOWNLOAD_MAX_BYTES:
                    raise UfanetResponseError("UCAMS direct download exceeds the size limit")
                await _async_append(hass, temporary, chunk)
            if length is not None and received != length:
                raise UfanetResponseError("UCAMS direct download is incomplete")

        stage = "mp4_validation"
        await hass.async_add_executor_job(_validate_mp4, temporary, received)
        await hass.async_add_executor_job(temporary.replace, output)
    except (UfanetApiError, ClientError, TimeoutError, asyncio.IncompleteReadError) as err:
        # aiohttp and provider exception messages can contain signed URLs.
        _LOGGER.debug(
            "Direct UCAMS MP4 export unavailable (%s); stage=%s; http_status=%s; using HLS export",
            type(err).__name__, stage, http_status,
        )
        return False
    except OSError:
        raise HomeAssistantError("Unable to save the Ufanet archive MP4 to Home Assistant Media") from None
    finally:
        with suppress(OSError):
            await hass.async_add_executor_job(temporary.unlink, True)
    return True


async def _async_append(hass: HomeAssistant, path: Path, chunk: bytes) -> None:
    # Drain an in-progress write before cancellation can remove the partial file.
    write = hass.async_add_executor_job(_append, path, chunk)
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        with suppress(OSError):
            await write
        raise


def _append(path: Path, chunk: bytes) -> None:
    with path.open("ab") as file:
        file.write(chunk)


def _validate_mp4(path: Path, length: int) -> None:
    """Reject truncated or incomplete MP4 containers without decoding the video."""
    boxes = set()
    with path.open("rb") as file:
        offset = 0
        while offset < length:
            header = file.read(8)
            if len(header) != 8:
                raise UfanetResponseError("UCAMS direct download has a truncated MP4 header")
            size, box = struct.unpack(">I4s", header)
            header_size = 8
            if size == 1:  # Extended size for large boxes.
                extended = file.read(8)
                if len(extended) != 8:
                    raise UfanetResponseError("UCAMS direct download has a truncated MP4 box")
                size = int.from_bytes(extended, "big")
                header_size += 8
            elif size == 0:  # The final box extends to EOF.
                size = length - offset
            if size < header_size or offset + size > length:
                raise UfanetResponseError("UCAMS direct download has an invalid MP4 box size")
            if box in _REQUIRED_BOXES and size > header_size:
                boxes.add(box)
            offset += size
            file.seek(offset)
    if boxes != _REQUIRED_BOXES:
        raise UfanetResponseError("UCAMS direct download has no complete MP4 movie")
