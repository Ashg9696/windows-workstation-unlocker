"""Adaptador `antigravity`: NO observable (Paso 0): hay transcript.jsonl pero no se demostró un marcador de fin de turno."""
from __future__ import annotations

from .. import despierta
from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun


class AdaptadorAntigravity:
    plataforma = "antigravity"
    observable = False
    puede_despertar = True

    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        return _comun.sin_senal()

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # ask_antigravity corre `agy --print --conversation <id>` y bloquea hasta que termina: se acota a 60 s.
        canal = despierta.canal(cfg)
        return despierta.resultado_de(despierta.con_tope(
            lambda: canal.ask_antigravity(mensaje, conversation_id=encargo.agente.ref)))


registrar_adaptador(AdaptadorAntigravity())
