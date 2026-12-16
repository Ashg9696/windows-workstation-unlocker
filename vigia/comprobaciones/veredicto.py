"""Comprobación `veredicto`: existe un archivo de veredicto posterior a la entrega."""
from __future__ import annotations

import os

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


def _entrega_mtime(encargo: Encargo) -> float | None:
    ts = [t for t in (_comun.mtime(e.ruta) for e in encargo.entregables) if t is not None]
    return max(ts) if ts else None


class Veredicto:
    tipo = "veredicto"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            patron = definicion.get("patron")
            if not patron:
                return _comun.no_medido(self.tipo, "la definición no trae «patron»")
            try:
                ruta = patron.format(frente=encargo.extra.get("frente", ""), clase=encargo.extra.get("clase", ""), id=encargo.id)
            except (KeyError, IndexError, ValueError) as exc:
                return _comun.no_medido(self.tipo, f"patrón inválido: {exc}")
            plazo = float(definicion.get("plazo_s", 1800))
            entrega = _entrega_mtime(encargo)
            if entrega is None:
                return _comun.no_medido(self.tipo, "no se puede fechar la entrega")
            if not os.path.isfile(ruta):
                if ahora - entrega > plazo:
                    return _comun.resultado(self.tipo, False, (f"falta el veredicto {ruta}",), f"sin veredicto pasado el plazo de {int(plazo)} s")
                return _comun.no_medido(self.tipo, f"aún sin veredicto, dentro del plazo de {int(plazo)} s")
            if os.path.getmtime(ruta) < entrega:
                return _comun.resultado(self.tipo, False, ("el veredicto es anterior a la entrega",), f"{ruta} es más viejo que la entrega")
            acepta = definicion.get("acepta")
            if acepta:
                with open(ruta, encoding="utf-8", errors="replace") as f:
                    texto = f.read()
                if not any(a in texto for a in acepta):
                    return _comun.resultado(self.tipo, False, (f"el veredicto {ruta} no es de los aceptados: {', '.join(acepta)}",), "veredicto no aceptado")
            return _comun.resultado(self.tipo, True, (), f"veredicto vigente en {ruta}")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Veredicto())
