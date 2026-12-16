"""Fuente `astras` (CONTRATO.md §3): global, un encargo por sesión de Astra vigente o final reciente (< 24 h)."""
from __future__ import annotations

import re
import time
from typing import Any

from ..contrato import Agente, Config, Encargo, Proyecto
from ..registro import registrar_fuente
from ._util import UUID, a_epoca, leer_json

EN_VUELO = ("ENVIADO", "TOMADO", "RECIBIDO", "EN_CURSO", "BLOQUEO")
FINALES = ("TERMINADO", "ENTREGO", "ANULADO", "ERROR", "SIN_RESPUESTA")
VENTANA_FINALES_S = 24 * 3600

_reloj = time.time  # las pruebas lo reemplazan
# Un aviso de VIGÍA empieza así (despierta.mensaje) y el puente guarda sus primeros 160 caracteres en `resumen`.
_CONTINUA = re.compile("^VIGÍA · encargo ([^ ]+) ·")


class FuenteAstras:
    tipo = "astras"

    def encargos(self, proyecto: Proyecto | None, definicion: dict[str, Any], cfg: Config) -> list[Encargo]:
        """`proyecto=None` devuelve las de todos los proyectos; con un proyecto, solo las que le tocan."""
        conf = dict(cfg.astras or {})
        conf.update({k: v for k, v in (definicion or {}).items() if k != "tipo"})
        ruta = conf.get("estado")
        if not ruta:
            raise ValueError("astras: falta 'estado' (ruta de estado-astras.json) en Config.astras")
        datos = leer_json(ruta, "estado-astras.json")
        if not isinstance(datos, dict):
            raise ValueError(f"estado-astras.json ilegible ({ruta}): no es un diccionario")

        por_chat = conf.get("proyecto_por_chat") or {}
        por_defecto = conf.get("proyecto_por_defecto") or "sin-proyecto"
        ahora = _reloj()
        salida: list[Encargo] = []
        for sid, v in datos.items():
            if not isinstance(sid, str) or not UUID.match(sid) or not isinstance(v, dict):
                continue
            estado, ticket = v.get("estado"), v.get("ticket")
            if not ticket or estado not in EN_VUELO + FINALES:
                continue
            actualizado = a_epoca(v.get("actualizado"))
            if estado in FINALES and (actualizado is None or ahora - actualizado >= VENTANA_FINALES_S):
                continue
            chat = v.get("chat") or ""
            nombre = por_chat.get(chat, por_defecto)
            # Un aviso de VIGÍA es otro ticket del puente pero el MISMO encargo: conserva su id (y sus contadores)
            # y su proyecto. El puente guarda en `chat` lo que se le pasó al enviar (a veces el UUID y no el
            # nombre), así que el proyecto se hereda del id y no del nombre del chat.
            id_, tickets = None, [ticket]
            previo = _CONTINUA.match(v.get("resumen") if isinstance(v.get("resumen"), str) else "")
            if previo and f":astras:{sid}:" in previo.group(1):
                id_ = previo.group(1)
                nombre, _, ticket_original = id_.partition(f":astras:{sid}:")
                if ticket_original and ticket_original != ticket:
                    tickets.append(ticket_original)
            if id_ is None:
                id_ = f"{nombre}:astras:{sid}:{ticket}"
            if proyecto is not None and proyecto.nombre != nombre:
                continue
            enviado = a_epoca(v.get("enviado"))
            acuses = [a for a in (v.get("acuses") or []) if isinstance(a, dict)]
            salida.append(Encargo(
                id=id_,
                proyecto=nombre,
                fuente="astras",
                agente=Agente("codex-astra", sid),
                orden=None,
                entregables=(),
                comprobaciones=("acuse",),
                silencio_max_s=int(conf.get("silencio_max_s", 900)),
                plazo_s=int(conf.get("plazo_s", 14400)),
                inicio=enviado,
                extra={
                    "chat": chat, "ticket": ticket, "estado_astra": estado, "enviado": enviado,
                    "actualizado": actualizado,
                    "ultimo_acuse": acuses[-1] if acuses else None,
                    "acuses": acuses,  # informativo: la comprobación `acuse` necesita comparar tickets
                    "historial": [h for h in (v.get("historial") or []) if isinstance(h, dict)][-40:],
                    "tickets_encargo": tuple(tickets),  # el vigente y, si es un aviso, el del encargo original
                    "entregado_por_fuente": estado in ("ENTREGO", "TERMINADO"),
                },
            ))
        return salida


registrar_fuente(FuenteAstras())
