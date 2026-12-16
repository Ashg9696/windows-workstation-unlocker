"""Adaptador `cli-despachado` (CONTRATO.md §4): señal desde pid, archivos del lanzador y su resultado."""
from __future__ import annotations

import json
from typing import Any

from .. import procesos
from ..contrato import Config, Encargo, ResultadoEnvio, Senal
from ..registro import registrar_adaptador
from . import _comun
from ._comun import mtime, protegido

TEXTO_ERROR_MAX = 4000
# Paso 0: solo `claude -p` está demostrado mudo hasta terminar. Para el resto el crecimiento de .salida.txt
# es NO MEDIDO, y lo no medido es silencio_informa=False.
SILENCIO_INFORMA = {"claude-code": False}


def _posterior(ruta: str | None, inicio: float | None) -> float | None:
    """Fecha de modificación del archivo si es posterior a `inicio` (con inicio None no cuenta ninguno)."""
    t = mtime(ruta)
    return t if (t is not None and inicio is not None and t > inicio) else None


def _cola(ruta: str | None, inicio: float | None) -> str:
    if _posterior(ruta, inicio) is None:
        return ""
    with open(ruta, "rb") as f:  # type: ignore[arg-type]
        return f.read().decode("utf-8", "replace")


def _resultado_dice_no_entrego(ruta: str | None, inicio: float | None) -> bool:
    if _posterior(ruta, inicio) is None:
        return False
    try:
        with open(ruta, encoding="utf-8-sig") as f:  # type: ignore[arg-type]
            r = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(r, dict) and r.get("entrega") is False


class AdaptadorCliDespachado:
    plataforma = "cli-despachado"
    observable = True
    puede_despertar = False

    @protegido
    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        x: dict[str, Any] = encargo.extra
        inicio = encargo.inicio
        pid, incierto = x.get("pid"), bool(x.get("pid_incierto"))

        if not isinstance(pid, int) or isinstance(pid, bool):
            vivo, ev = (None, "sin pid, aún no parte") if inicio is None else (False, "sin pid registrado tras el inicio")
        elif incierto:
            existe = procesos.vivo(pid)
            vivo = False if existe is False else None
            ev = f"pid {pid} incierto: " + ("no existe" if existe is False else "existe o no medible, no se afirma")
        else:
            vivo = procesos.vivo(pid, inicio)
            ev = f"pid {pid}: " + {True: "vivo", False: "no vive", None: "no medible"}[vivo]

        actividad = [t for t in (_posterior(x.get(k), inicio) for k in ("salida_txt", "error_txt", "corriendo")) if t]
        ultima = max(actividad) if actividad else None

        texto = None
        if vivo is False or _resultado_dice_no_entrego(x.get("resultado"), inicio):
            junto = _cola(x.get("error_txt"), inicio) + _cola(x.get("salida_txt"), inicio)
            texto = junto[-TEXTO_ERROR_MAX:] or None

        return Senal(
            vivo=vivo, ultima_actividad=ultima,
            silencio_informa=SILENCIO_INFORMA.get(str(x.get("herramienta")), False),
            texto_error=texto, evidencia=ev,
        )

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        # Un CLI abierto por el despachador no recibe mensajes: su vía es PEDIR_REAPERTURA (despierta.ejecutar).
        return ResultadoEnvio(False, "cli-despachado: no se le manda mensaje; su vía es pedir la reapertura")


registrar_adaptador(AdaptadorCliDespachado())
