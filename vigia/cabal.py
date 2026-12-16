"""Función CABAL (CONTRATO.md §5 y §6)."""
from __future__ import annotations

from . import registro
from .contrato import Cabal, Encargo, Proyecto, ResultadoComprobacion

SIEMPRE = ("entregables", "resultado-lanzador", "acuse")


def _una(nombre: str, encargo: Encargo, proyecto: Proyecto, ahora: float) -> ResultadoComprobacion:
    try:
        registro.cargar_todo()
        if nombre in SIEMPRE:
            tipo, definicion = nombre, {}
        else:
            definicion = proyecto.comprobaciones.get(nombre)
            if definicion is None:
                return ResultadoComprobacion(nombre, None, (), "comprobación no permitida")
            tipo = definicion.get("tipo")
        impl = registro.COMPROBACIONES.get(tipo)
        if impl is None:
            return ResultadoComprobacion(nombre, None, (), f"tipo de comprobación desconocido: {tipo}")
        r = impl.revisar(encargo, proyecto, definicion, ahora)
        return r if r.nombre == nombre else ResultadoComprobacion(nombre, r.ok, r.faltante, r.evidencia)
    except Exception as exc:  # noqa: BLE001
        return ResultadoComprobacion(nombre, None, (), f"excepción: {type(exc).__name__}: {exc}")


def revisar(encargo: Encargo, proyecto: Proyecto, ahora: float) -> list[ResultadoComprobacion]:
    """Corre cada comprobación nombrada en el encargo, resolviendo el nombre contra proyecto.comprobaciones.
    Un nombre que el proyecto no define devuelve ok=None con evidencia 'comprobación no permitida'."""
    return [_una(n, encargo, proyecto, ahora) for n in encargo.comprobaciones]


def evaluar(resultados: list[ResultadoComprobacion]) -> tuple[Cabal, tuple[str, ...]]:
    """Alguna con ok=False -> (INCOMPLETO, todos los faltantes). Ninguna falla y alguna None -> (NO_MEDIDO, ...).
    Todas True (o lista vacía) -> (COMPLETO, ())."""
    if any(r.ok is False for r in resultados):
        faltantes = sorted({f for r in resultados if r.ok is False for f in r.faltante})
        return Cabal.INCOMPLETO, tuple(faltantes)
    if any(r.ok is None for r in resultados):
        return Cabal.NO_MEDIDO, ()
    return Cabal.COMPLETO, ()
