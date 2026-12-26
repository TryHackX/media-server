"""What a token of the bridge opens: the check every route begins with."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from concurrent.futures import Executor
from typing import Any

from fastapi import HTTPException, Request

from .config import AppConfig
from .disks import on_disk
from .paths import PathAccessError, ResolvedItem, resolve_grant
from .security import TokenError, TransferGrant, open_grant

WEEK_SECONDS = 604800


def open_token(token: str, config: AppConfig, *, resuming: bool = False) -> TransferGrant:
    try:
        return open_grant(
            token,
            key=config.security.transfer_key,
            clock_skew_seconds=config.security.clock_skew_seconds,
            resuming=resuming,
        )
    except TokenError as exc:
        raise HTTPException(status_code=403, detail="Nieprawidłowe lub wygasłe uprawnienie") from exc


def require_use(grant: TransferGrant, kind: str, *uses: str) -> None:
    """Refuse a grant issued for another route: also a thumbnail's token is one of kind ``file``."""
    if grant.kind != kind or not grant.allows(*uses):
        raise HTTPException(status_code=403, detail="Nieprawidłowy rodzaj uprawnienia")


async def granted_file(grant: TransferGrant, config: AppConfig, disks: Mapping[str, Executor]) -> ResolvedItem:
    """The file a grant names, checked on its disk by the disk's own threads (disks.py)."""
    disk = disks.get(grant.items[0].root)
    try:
        item = (await on_disk(disk, resolve_grant, grant, config.roots))[0]
    except PathAccessError as exc:
        raise HTTPException(status_code=404, detail="Plik jest niedostępny") from exc
    return dataclasses.replace(item, disk=disk)


def number(request: Request, name: str, default: str, kind: Callable[[str], Any], low: float, high: float) -> Any:
    """A number out of the address, within its limits: "nan" and "inf" are within none."""
    try:
        value = kind(request.query_params.get(name, default))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {name}") from exc
    if not low <= value <= high:
        raise HTTPException(status_code=422, detail=f"Invalid {name}")
    return value
