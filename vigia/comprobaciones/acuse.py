"""Comprobación `acuse` (Astras): estado ENTREGO, o TERMINADO con un acuse ENTREGO del mismo ticket."""
from __future__ import annotations

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


class Acuse:
    tipo = "acuse"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            estado = encargo.extra.get("estado_astra")
            ticket = encargo.extra.get("ticket")
            if estado is None:
                return _comun.no_medido(self.tipo, "el encargo no trae estado_astra")
            if estado == "ENTREGO":
                return _comun.resultado(self.tipo, True, (), "estado ENTREGO")
            if estado == "TERMINADO":
                # Tras un aviso de VIGÍA la Astra puede acusar el ticket original: el puente lo anota en el
                # historial como "ticket no vigente". Es la entrega del mismo encargo y cuenta.
                propios = set(encargo.extra.get("tickets_encargo") or ()) | {ticket}
                filas = list(encargo.extra.get("acuses") or []) + list(encargo.extra.get("historial") or [])
                ultimo = encargo.extra.get("ultimo_acuse")
                if isinstance(ultimo, dict):
                    filas.append(ultimo)
                for f in filas:
                    if isinstance(f, dict) and f.get("estado") == "ENTREGO" and f.get("ticket") in propios:
                        return _comun.resultado(self.tipo, True, (), f"acuse ENTREGO del ticket {f.get('ticket')}")
                return _comun.resultado(self.tipo, False, (f"falta el acuse ENTREGO del ticket {ticket}",), "TERMINADO sin acuse ENTREGO del mismo ticket")
            return _comun.resultado(self.tipo, False, (f"la Astra no entregó (estado {estado})",), f"estado {estado}")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Acuse())
