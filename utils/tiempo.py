"""Reloj de negocio centralizado para America/Lima."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def ahora_lima():
    """Devuelve la hora actual de negocio; los tests pueden sustituirla."""
    try:
        return datetime.now(ZoneInfo("America/Lima"))
    except ZoneInfoNotFoundError:
        return datetime.now(timezone(timedelta(hours=-5)))
