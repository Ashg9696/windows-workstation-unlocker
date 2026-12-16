"""Utilidades comunes de las fuentes: JSON utf-8-sig, fechas ISO a UTC, remapeo de rutas."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any

UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def leer_json(ruta: str, que: str) -> Any:
    """Lee JSON con utf-8-sig. Cualquier problema lanza ValueError con texto claro."""
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        raise ValueError(f"{que}: no existe {ruta}") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"{que} ilegible ({ruta}): {e}") from e


def a_epoca(valor: Any) -> float | None:
    """ISO 8601 -> segundos UTC. Sin zona se toma como hora local de la máquina. None si no parsea."""
    if not isinstance(valor, str) or not valor.strip():
        return None
    try:
        return datetime.fromisoformat(valor.strip()).timestamp()
    except ValueError:
        return None


def remapear(ruta: str, remapeo: dict[str, str] | None) -> str:
    """Cambia el prefijo viejo por el nuevo (sin distinguir mayúsculas ni tipo de barra)."""
    if not isinstance(ruta, str):
        return ruta
    plano = ruta.replace("\\", "/")
    for viejo, nuevo in (remapeo or {}).items():
        v = viejo.replace("\\", "/").rstrip("/")
        if plano.lower() == v.lower() or plano.lower().startswith(v.lower() + "/"):
            return os.path.normpath(nuevo.rstrip("\\/") + plano[len(v):])
    return os.path.normpath(plano) if re.match(r"^[A-Za-z]:/", plano) else ruta
