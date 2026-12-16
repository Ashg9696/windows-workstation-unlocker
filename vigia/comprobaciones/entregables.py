"""Comprobación `entregables`: como vivo.entregado, pero diciendo QUÉ archivo falla y por qué."""
from __future__ import annotations

import os

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


class Entregables:
    tipo = "entregables"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            if not encargo.entregables:
                return _comun.no_medido(self.tipo, "el encargo no declara entregables")
            faltan: list[str] = []
            for e in encargo.entregables:
                if not os.path.isfile(e.ruta):
                    faltan.append(f"falta el archivo {e.ruta}")
                    continue
                if os.path.getsize(e.ruta) < e.min_bytes:
                    faltan.append(f"{e.ruta} pesa menos de {e.min_bytes} bytes")
                    continue
                if encargo.inicio is not None and os.path.getmtime(e.ruta) <= encargo.inicio:
                    faltan.append(f"{e.ruta} es anterior al inicio del encargo")
                    continue
                if e.centinela is not None and _comun.ultima_linea(e.ruta) != e.centinela.strip():
                    faltan.append(f"{e.ruta} no termina en la línea «{e.centinela}»")
            if faltan:
                return _comun.resultado(self.tipo, False, tuple(faltan), f"{len(faltan)} de {len(encargo.entregables)} entregables fallan")
            return _comun.resultado(self.tipo, True, (), f"{len(encargo.entregables)} entregables completos")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Entregables())
