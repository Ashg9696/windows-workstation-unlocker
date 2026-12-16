"""Comprobación `resultado-lanzador`: el X.resultado.json existe, es posterior a inicio y dice entrega: true."""
from __future__ import annotations

import json
import os

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun

NOMBRE = "resultado-lanzador"


class ResultadoLanzador:
    tipo = NOMBRE

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            ruta = encargo.extra.get("resultado")
            if not ruta:
                return _comun.no_medido(NOMBRE, "el encargo no trae la ruta del resultado del lanzador")
            if not os.path.isfile(ruta):
                return _comun.resultado(NOMBRE, False, (f"falta el resultado del lanzador {ruta}",), "archivo ausente")
            if encargo.inicio is not None and os.path.getmtime(ruta) <= encargo.inicio:
                return _comun.resultado(NOMBRE, False, (f"el resultado del lanzador {ruta} es anterior al inicio del encargo",), "resultado viejo")
            try:
                with open(ruta, encoding="utf-8-sig") as f:
                    datos = json.load(f)
            except (ValueError, OSError) as exc:
                return _comun.no_medido(NOMBRE, f"resultado ilegible: {exc}")
            if not isinstance(datos, dict) or "entrega" not in datos:
                return _comun.no_medido(NOMBRE, "el resultado no trae la clave «entrega»")
            if datos["entrega"] is True:
                return _comun.resultado(NOMBRE, True, (), f"entrega: true en {ruta}")
            return _comun.resultado(NOMBRE, False, ("el resultado del lanzador dice entrega: false",), f"entrega: {datos['entrega']!r} en {ruta}")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(NOMBRE, exc)


registrar_comprobacion(ResultadoLanzador())
