"""Ayudas compartidas por las comprobaciones de CABAL (no registra nada)."""
from __future__ import annotations

import os

from ..contrato import ResultadoComprobacion


def resultado(nombre: str, ok: bool | None, faltante: tuple[str, ...] = (), evidencia: str = "") -> ResultadoComprobacion:
    return ResultadoComprobacion(nombre=nombre, ok=ok, faltante=tuple(faltante), evidencia=evidencia)


def no_medido(nombre: str, evidencia: str) -> ResultadoComprobacion:
    return resultado(nombre, None, (), evidencia)


def por_excepcion(nombre: str, exc: BaseException) -> ResultadoComprobacion:
    return no_medido(nombre, f"excepción: {type(exc).__name__}: {exc}")


def mtime(ruta: str) -> float | None:
    try:
        return os.path.getmtime(ruta)
    except OSError:
        return None


def ultima_linea(ruta: str, tope: int = 65536) -> str:
    """Última línea no vacía (sin espacios a los lados) leyendo solo la cola del archivo."""
    with open(ruta, "rb") as f:
        f.seek(0, os.SEEK_END)
        tam = f.tell()
        f.seek(max(0, tam - tope))
        cola = f.read()
    texto = cola.decode("utf-8", errors="replace").lstrip("﻿")
    for linea in reversed(texto.splitlines()):
        if linea.strip():
            return linea.strip()
    return ""
