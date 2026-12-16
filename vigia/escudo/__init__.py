"""Escudo de host Windows integrado en VIGÍA (CONTRATO.md §16, F7)."""
from __future__ import annotations

from . import gestor, profunda, reglas, sonda
from .gestor import Gestor, paso
from .reglas import DEFECTO, Foto, Hallazgo, Proc, validar_escudo

__all__ = [
    "DEFECTO",
    "Foto",
    "Gestor",
    "Hallazgo",
    "Proc",
    "gestor",
    "paso",
    "profunda",
    "reglas",
    "sonda",
    "validar_escudo",
]
