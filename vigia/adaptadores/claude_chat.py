"""Adaptador `claude-chat`: señal desde el JSONL de la sesión en ~/.claude/projects (Paso 0, docs/PASO0-senales.md).

Turno cerrado = último registro assistant/user con message.stop_reason end_turn o stop_sequence.
Solo afirma vida si el turno está abierto Y el archivo se escribió hace <= VENTANA_ACTIVO_S; si no, no afirma nada.
F6: la última escritura es la más nueva entre el JSONL y su carpeta hermana <uuid>/ (tool-results, subagentes).
Turno abierto y sin escribir hace > VENTANA_MUDO_S (y posterior al inicio del encargo) = vivo False (el agente se detuvo).
"""
from __future__ import annotations

import os

from .. import despierta
from ..fuentes._util import UUID
from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun
from ._comun import protegido

RAIZ = _comun.raiz_home(".claude", "projects")  # las pruebas lo reemplazan
CIERRES = ("end_turn", "stop_sequence")


def ultimo_turno(lineas: list[str]) -> tuple[bool, float | None] | None:
    """(cerrado, hora del registro) del último mensaje de la sesión principal; None si no hay ninguno."""
    for linea in reversed(lineas):
        e = _comun.json_o_none(linea)
        if not e or e.get("type") not in ("assistant", "user") or e.get("isSidechain"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        cerrado = e["type"] == "assistant" and msg.get("stop_reason") in CIERRES
        return cerrado, _comun.a_epoca(e.get("timestamp"))
    return None


DESACOPLADO = "[[PUENTE desacoplado]]\n"


def carpeta_de_sesion(ruta: str | None) -> str | None:
    """Carpeta de trabajo de la sesión: el primer registro del JSONL que trae `cwd` y existe."""
    if not ruta:
        return None
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            for i, linea in enumerate(f):
                if i >= 200:
                    break
                e = _comun.json_o_none(linea)
                if e and isinstance(e.get("cwd"), str) and os.path.isdir(e["cwd"]):
                    return e["cwd"]
    except OSError:
        pass
    return None


class AdaptadorClaudeChat:
    plataforma = "claude-chat"
    observable = True
    puede_despertar = True

    @protegido
    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        ruta = _comun.buscar_sesion(RAIZ, encargo.agente.ref, os.path.join("*", "{ref}.jsonl"),
                                    encargo.extra.get("archivo_sesion"))
        if not ruta:
            return _comun.sin_senal("sin archivo de sesión de claude")
        t_arch = _comun.mtime(ruta)
        ultimo = ultimo_turno(_comun.cola_archivo(ruta))
        if ultimo is None or t_arch is None:
            return _comun.sin_senal(f"{ruta}: sin registros de turno")
        cerrado, t_reg = ultimo
        hora = t_reg if t_reg is not None else t_arch
        if cerrado:
            if encargo.inicio is not None and hora <= encargo.inicio:
                return Senal(None, t_arch, False, evidencia=f"{ruta}: el turno cerrado es anterior al encargo")
            return Senal(False, t_arch, False, turno_abierto=False, evidencia=f"{ruta}: turno cerrado (stop_reason)")
        carpeta = ruta[:-len(".jsonl")] if ruta.lower().endswith(".jsonl") else None
        t_carp = _comun.mtime_mas_nuevo(carpeta)
        t_act = t_arch if t_carp is None else max(t_arch, t_carp)
        mudo = _comun.ahora() - t_act
        if mudo <= _comun.VENTANA_ACTIVO_S:
            return Senal(True, t_act, False, turno_abierto=True, evidencia=f"{ruta}: turno abierto y archivo reciente")
        if mudo <= _comun.VENTANA_MUDO_S:
            return Senal(None, t_act, False, evidencia=f"{ruta}: turno abierto pero archivo sin escribir hace >{_comun.VENTANA_ACTIVO_S} s")
        if encargo.inicio is not None and t_act <= encargo.inicio:
            return Senal(None, t_act, False, evidencia=f"{ruta}: turno abierto, pero la última escritura es anterior al encargo")
        return Senal(False, t_act, False, turno_abierto=True,
                     evidencia=f"{ruta}: turno abierto y sin escribir hace {int(mudo)} s (> {_comun.VENTANA_MUDO_S} s)")

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # Va con la directiva `desacoplado` del puente: sin ella el agente reanudado muere a los 180 s y retiene el
        # candado del puente mientras trabaja. El puente deja orden y salida en <carpeta de la sesión>/_salidas/.
        # ask_claude(resume_session_id=<UUID>) reanuda ESA sesión con `claude -p -r`; solo se acepta un UUID
        # (un alias iría al buzón del coordinador web y 'new'/'latest' abrirían o tocarían otra sesión).
        if not UUID.match(encargo.agente.ref or ""):
            return ResultadoEnvio(False, f"ref no es un UUID de sesión: {encargo.agente.ref!r}"[:300])
        # El puente solo conoce la carpeta de los chats que tiene listados; se la pasamos nosotros, leída del
        # propio JSONL de la sesión (sin carpeta, `claude -r` no encuentra la conversación).
        ruta = _comun.buscar_sesion(RAIZ, encargo.agente.ref, os.path.join("*", "{ref}.jsonl"),
                                    encargo.extra.get("archivo_sesion"))
        return despierta.resultado_de(despierta.canal(cfg).ask_claude(
            DESACOPLADO + mensaje, resume_session_id=encargo.agente.ref, cwd=carpeta_de_sesion(ruta), espera_s=5))


registrar_adaptador(AdaptadorClaudeChat())
