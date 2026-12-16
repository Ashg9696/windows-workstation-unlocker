"""Adaptador `grok-bot`: NO observable (Paso 0). La única lectura posible llama al servicio (puente.leer_hilo_grok)."""
from __future__ import annotations

from .. import despierta
from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun


class AdaptadorGrokBot:
    plataforma = "grok-bot"
    observable = False
    puede_despertar = True

    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        return _comun.sin_senal()

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # El puente reporta Grok Bot sin credenciales suficientes: si el canal responde error, ok=False y el
        # encargo escala tras agotar los avisos.
        return despierta.resultado_de(despierta.canal(cfg).ask_grok(mensaje, target=encargo.agente.ref, espera_s=5))


registrar_adaptador(AdaptadorGrokBot())
