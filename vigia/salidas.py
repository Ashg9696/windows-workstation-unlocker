"""ESTADO.md: lo que G lee de un vistazo (CONTRATO.md §8)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

from . import almacen
from .contrato import Cabal, Decision, Encargo, EstadoEncargo, Vida


@dataclass(frozen=True)
class Fila:
    proyecto: str
    encargo: Encargo
    estado: EstadoEncargo
    decision: Decision | None = None


def hace(segundos: float) -> str:
    """Formato corto: 45 s · 12 min · 3 h 05 min · 2 d."""
    s = max(0, int(segundos))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {(s % 3600) // 60:02d} min"
    return f"{s // 86400} d"


def _celda(texto: object) -> str:
    return str(texto).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _agente(e: Encargo) -> str:
    return f"{e.agente.plataforma}:{e.agente.ref}"


def _avisos(est: EstadoEncargo) -> str:
    partes = []
    if est.despertares:
        partes.append(f"despertares {est.despertares}")
    if est.reaperturas:
        partes.append(f"reaperturas {est.reaperturas}")
    if est.alertado_por:
        partes.append(f"alertado {est.alertado_por}")
    if est.escalado:
        partes.append("ESCALADO")
    return " · ".join(partes) or "—"


def _proxima(d: Decision | None) -> str:
    if d is None:
        return "—"
    return f"{d.accion.value}: {d.motivo}" if d.motivo else d.accion.value


def formatear(filas: list[Fila], modo: str, ahora: float, proyectos: tuple[str, ...] = (),
              despacho: dict[str, str] | None = None) -> str:
    fecha = datetime.fromtimestamp(ahora).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    n = lambda f: sum(1 for x in filas if f(x.estado))  # noqa: E731
    out = [
        "# VIGÍA — estado", "",
        f"Fecha: {fecha} · Modo: {modo}", "",
        f"- Trabajando: {n(lambda e: e.vida is Vida.TRABAJANDO)}",
        f"- Callados: {n(lambda e: e.vida is Vida.CALLADO)}",
        f"- Detenidos: {n(lambda e: e.vida is Vida.DETENIDO)}",
        f"- Incompletos: {n(lambda e: e.cabal is Cabal.INCOMPLETO)}",
        f"- Escalados: {n(lambda e: e.escalado)}",
        "",
    ]
    por_proyecto: dict[str, list[Fila]] = {p: [] for p in proyectos}
    for f in filas:
        por_proyecto.setdefault(f.proyecto, []).append(f)
    for proyecto in sorted(por_proyecto):
        out += [f"## {proyecto}", ""]
        if despacho and despacho.get(proyecto):
            out += [despacho[proyecto], ""]
        out += ["| Encargo | Agente | Vida | Hace | Cabal | Falta | Avisos | Próxima acción |",
               "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for f in sorted(por_proyecto[proyecto], key=lambda x: x.estado.id):
            e, est = f.encargo, f.estado
            out.append("| " + " | ".join(_celda(c) for c in (
                est.id, _agente(e), est.vida.value, hace(ahora - est.desde), est.cabal.value,
                "; ".join(est.faltante) or "—", _avisos(est), _proxima(f.decision))) + " |")
        if not por_proyecto[proyecto]:
            out.append("| (sin encargos) | — | — | — | — | — | — | — |")
        out.append("")
    return "\n".join(out)


def escribir_estado_md(carpeta: str, filas: list[Fila], modo: str, ahora: float, proyectos: tuple[str, ...] = (),
                       despacho: dict[str, str] | None = None) -> None:
    almacen.escribir_atomico(os.path.join(carpeta, "ESTADO.md"), formatear(filas, modo, ahora, proyectos, despacho))
