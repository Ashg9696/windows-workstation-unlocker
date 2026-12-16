"""Adaptador `cursor`: señal desde ~/.cursor/projects/*/agent-transcripts/<sesión>/<sesión>.jsonl (Paso 0).

Turno cerrado = última línea {"type":"turn_ended",...}. Los registros no traen hora: solo sirve la del archivo.
"""
from __future__ import annotations

import os

from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun
from ._comun import protegido

RAIZ = _comun.raiz_home(".cursor", "projects")  # las pruebas lo reemplazan


class AdaptadorCursor:
    plataforma = "cursor"
    observable = True
    puede_despertar = False

    @protegido
    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        ruta = _comun.buscar_sesion(RAIZ, encargo.agente.ref,
                                    os.path.join("*", "agent-transcripts", "{ref}", "{ref}.jsonl"),
                                    encargo.extra.get("archivo_sesion"))
        if not ruta:
            return _comun.sin_senal("sin transcripción de cursor")
        t_arch = _comun.mtime(ruta)
        lineas = [ln for ln in _comun.cola_archivo(ruta) if ln.strip()]
        ultimo = _comun.json_o_none(lineas[-1]) if lineas else None
        if ultimo is None or t_arch is None:
            return _comun.sin_senal(f"{ruta}: última línea ilegible o archivo vacío")
        if ultimo.get("type") == "turn_ended":
            if encargo.inicio is not None and t_arch <= encargo.inicio:
                return Senal(None, t_arch, False, evidencia=f"{ruta}: el turno cerrado es anterior al encargo")
            return Senal(False, t_arch, False, turno_abierto=False,
                         evidencia=f"{ruta}: turn_ended status={ultimo.get('status')}")
        if _comun.ahora() - t_arch <= _comun.VENTANA_ACTIVO_S:
            return Senal(True, t_arch, False, turno_abierto=True, evidencia=f"{ruta}: turno abierto y archivo reciente")
        return Senal(None, t_arch, False, evidencia=f"{ruta}: turno abierto pero archivo sin escribir hace >{_comun.VENTANA_ACTIVO_S} s")

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # ask_cursor corre `cursor-agent --mode ask` (solo responde, no edita ni ejecuta): no puede hacer que el
        # agente CONTINÚE trabajando, así que no hay canal de despertar (puente.py:714-729). VIGÍA alerta/escala.
        return ResultadoEnvio(False, "cursor: el puente solo ofrece modo ask (no edita); sin canal de despertar")


registrar_adaptador(AdaptadorCursor())
