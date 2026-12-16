"""Adaptador `codex-astra` (CONTRATO.md §4): observa solo desde `encargo.extra`, sin llamar al puente."""
from __future__ import annotations

from .. import despierta
from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun
from ._comun import protegido

PLAZO_PERDIDO_S = 180  # estado_astras.PLAZO_PERDIDO_S
ABIERTOS = ("TOMADO", "RECIBIDO", "EN_CURSO")


class AdaptadorCodexAstra:
    plataforma = "codex-astra"
    observable = True
    puede_despertar = True

    @protegido
    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        x = encargo.extra
        estado = x.get("estado_astra")
        enviado, actualizado = x.get("enviado"), x.get("actualizado")
        ev = f"estado-astras.json: estado={estado}"
        if estado == "ENVIADO":
            if not isinstance(enviado, (int, float)):
                return _comun.sin_senal(ev + ", sin hora de envío")
            edad = _comun.ahora() - enviado
            if edad <= PLAZO_PERDIDO_S:
                return Senal(None, None, False, evidencia=f"{ev}, enviado hace {int(edad)} s (espera el acuse)")
            return Senal(False, None, False, evidencia=f"{ev}, sin tomar tras {int(edad)} s: mensaje perdido")
        if estado in ABIERTOS:
            ultima = actualizado if isinstance(actualizado, (int, float)) else enviado
            return Senal(True, ultima, True, turno_abierto=True, evidencia=ev)
        if estado == "BLOQUEO":
            return Senal(True, actualizado if isinstance(actualizado, (int, float)) else enviado, False,
                         espera_permiso=True, evidencia=ev)
        if estado in ("ERROR", "SIN_RESPUESTA", "ANULADO"):
            return Senal(False, None, False, evidencia=ev)
        if estado in ("ENTREGO", "TERMINADO"):
            return Senal(None, None, False, evidencia=ev + " (lo resuelve entregado_por_fuente)")
        return _comun.sin_senal(ev + " (estado desconocido)")

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # ask_astra(chat=<id de sesión>): el puente anula nada; con reemplazar=False responde ASTRA_OCUPADA si hay
        # un mensaje en vuelo (protocolo G 21-oct) y entonces no se envía. Jamás reemplazar=True.
        nombre = encargo.extra.get("chat")
        chat = nombre if isinstance(nombre, str) and nombre.strip() else encargo.agente.ref
        return despierta.resultado_de(
            despierta.canal(cfg).ask_astra(mensaje, chat=chat, espera_s=5, reemplazar=False))


registrar_adaptador(AdaptadorCodexAstra())
