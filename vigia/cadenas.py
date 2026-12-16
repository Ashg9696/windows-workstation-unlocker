"""Encargos encadenados (CONTRATO.md §5)."""
from __future__ import annotations

from .contrato import Cabal, Encargo, EstadoEncargo, Vida


def _cerrado(e: EstadoEncargo | None) -> bool:
    return e is not None and e.vida == Vida.ENTREGADO and e.cabal == Cabal.COMPLETO


def dependencias_abiertas(encargo: Encargo, estados: dict[str, EstadoEncargo]) -> tuple[str, ...]:
    """ids de depende_de que aún no están ENTREGADO+COMPLETO (o que no existen en `estados`)."""
    return tuple(d for d in encargo.depende_de if not _cerrado(estados.get(d)))


def cadenas_trabadas(encargos: list[Encargo], estados: dict[str, EstadoEncargo]) -> dict[str, str]:
    """{id de encargo: id del antecesor que lo traba} cuando el antecesor está INCOMPLETO, ESCALADO o DETENIDO."""
    trabadas: dict[str, str] = {}
    for enc in encargos:
        for d in enc.depende_de:
            e = estados.get(d)
            if e is not None and (e.cabal == Cabal.INCOMPLETO or e.vida == Vida.DETENIDO or e.escalado):
                trabadas[enc.id] = d
                break
    return trabadas
