"""Comprobación `archivos`: todas las rutas existen y son posteriores a inicio."""
from __future__ import annotations

import os

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


class Archivos:
    tipo = "archivos"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            rutas = definicion.get("rutas")
            if not isinstance(rutas, list) or not rutas:
                return _comun.no_medido(self.tipo, "la definición no trae «rutas»")
            minimo = int(definicion.get("min_bytes", 1))
            faltan: list[str] = []
            for r in rutas:
                if not os.path.isfile(r):
                    faltan.append(f"falta el archivo {r}")
                elif os.path.getsize(r) < minimo:
                    faltan.append(f"{r} pesa menos de {minimo} bytes")
                elif encargo.inicio is not None and os.path.getmtime(r) <= encargo.inicio:
                    faltan.append(f"{r} es anterior al inicio del encargo")
            if faltan:
                return _comun.resultado(self.tipo, False, tuple(faltan), f"{len(faltan)} de {len(rutas)} archivos fallan")
            return _comun.resultado(self.tipo, True, (), f"{len(rutas)} archivos presentes")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Archivos())
