"""Piezas comunes de los adaptadores. `observar` nunca lanza: ante un error devuelve Senal(vivo=None)."""
from __future__ import annotations

import glob
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..fuentes._util import UUID

_reloj = time.time  # las pruebas lo reemplazan
VENTANA_ACTIVO_S = 600  # archivo de sesión escrito hace menos que esto = hay actividad medida
VENTANA_MUDO_S = 900    # turno abierto y sin ninguna escritura por más que esto = el agente se detuvo


def ahora() -> float:
    return _reloj()


def sin_senal(evidencia: str = "sin señal observable") -> Senal:
    return Senal(vivo=None, ultima_actividad=None, silencio_informa=False, evidencia=evidencia)


def f4_pendiente(*_a: Any, **_k: Any) -> ResultadoEnvio:
    return ResultadoEnvio(False, "F4 pendiente")


def protegido(observar: Callable[[Any, Encargo, Config], Senal]) -> Callable[[Any, Encargo, Config], Senal]:
    def envoltura(self: Any, encargo: Encargo, cfg: Config) -> Senal:
        try:
            return observar(self, encargo, cfg)
        except Exception as e:  # noqa: BLE001 — contrato: observar nunca lanza
            return sin_senal(f"error: {type(e).__name__}: {e}")
    return envoltura


def mtime(ruta: str | os.PathLike[str] | None) -> float | None:
    try:
        return os.stat(ruta).st_mtime if ruta else None
    except OSError:
        return None


def mtime_mas_nuevo(carpeta: str | None, tope: int = 2000) -> float | None:
    """Fecha de modificación más nueva entre los archivos bajo `carpeta` (recursivo). None si no existe,
    no es carpeta o no tiene archivos. Revisa como máximo `tope` archivos. Nunca lanza."""
    try:
        if not carpeta or not os.path.isdir(carpeta):
            return None
        mejor: float | None = None
        revisados = 0
        for base, _dirs, archivos in os.walk(carpeta):
            for nombre in archivos:
                if revisados >= tope:
                    return mejor
                revisados += 1
                try:
                    t = os.stat(os.path.join(base, nombre)).st_mtime
                except OSError:
                    continue
                if mejor is None or t > mejor:
                    mejor = t
        return mejor
    except OSError:
        return None


def cola_archivo(ruta: str, max_bytes: int = 200_000) -> list[str]:
    """Líneas completas del final del archivo (descarta la primera si el corte cayó a mitad)."""
    with open(ruta, "rb") as f:
        f.seek(0, os.SEEK_END)
        tam = f.tell()
        f.seek(max(0, tam - max_bytes))
        texto = f.read().decode("utf-8", "replace")
    lineas = texto.splitlines()
    return lineas[1:] if tam > max_bytes and lineas else lineas


def buscar_sesion(patron_raiz: str, ref: str, plantilla: str, sobreescribe: str | None = None) -> str | None:
    """Ubica el archivo de sesión de `ref` (solo si es un UUID, para no abrir globs arbitrarios)."""
    if sobreescribe:
        return sobreescribe if os.path.isfile(sobreescribe) else None
    if not UUID.match(ref or ""):
        return None
    hallados = glob.glob(os.path.join(patron_raiz, plantilla.format(ref=ref)))
    hallados = [h for h in hallados if os.path.isfile(h)]
    return max(hallados, key=lambda h: os.stat(h).st_mtime) if hallados else None


def a_epoca(valor: Any) -> float | None:
    if not isinstance(valor, str):
        return None
    try:
        return datetime.fromisoformat(valor.strip()).timestamp()
    except ValueError:
        return None


def json_o_none(linea: str) -> dict[str, Any] | None:
    try:
        v = json.loads(linea)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def raiz_home(*partes: str) -> str:
    return str(Path.home().joinpath(*partes))
