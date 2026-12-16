"""Registros de piezas enchufables. Agregar una fuente, plataforma o comprobación = registrar una clase aquí
desde su propio módulo; el lazo no se toca. Lo escribió el coordinador: no se modifica."""
from __future__ import annotations

from .contrato import Adaptador, Comprobacion, Fuente

FUENTES: dict[str, Fuente] = {}
ADAPTADORES: dict[str, Adaptador] = {}
COMPROBACIONES: dict[str, Comprobacion] = {}


def registrar_fuente(f: Fuente) -> Fuente:
    FUENTES[f.tipo] = f
    return f


def registrar_adaptador(a: Adaptador) -> Adaptador:
    ADAPTADORES[a.plataforma] = a
    return a


def registrar_comprobacion(c: Comprobacion) -> Comprobacion:
    COMPROBACIONES[c.tipo] = c
    return c


def cargar_todo() -> None:
    """Importa los paquetes para que cada módulo registre sus piezas. Idempotente."""
    from . import fuentes, adaptadores, comprobaciones  # noqa: F401
