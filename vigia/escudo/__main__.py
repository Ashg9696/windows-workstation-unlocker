"""CLI de diagnóstico en solo lectura del escudo de host (`python -m vigia.escudo diagnostico --config <ruta>`)."""
from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any

from .. import config as config_mod
from . import gestor, profunda, reglas, sonda
from .reglas import GB


def diagnosticar_en_memoria(
    cfg_escudo: dict[str, Any] | None,
    tomar_foto_fn=None,
    profunda_leer_fn=None,
    pid_propio: int | None = None,
) -> tuple[str, list[reglas.Hallazgo]]:
    """Toma UNA foto y UNA lectura profunda en solo lectura y devuelve `(texto_reporte, hallazgos)`.
    Jamás llama a `matar_arbol`, jamás llama a `profunda.aplicar` y jamás toca `estado/`."""
    c = reglas._cfg_efectiva(cfg_escudo)
    pid_self = os.getpid() if pid_propio is None else pid_propio
    fn_foto = tomar_foto_fn or sonda.tomar_foto
    fn_prof = profunda_leer_fn or profunda.leer

    t0 = time.perf_counter()
    foto = fn_foto(c)
    ms_foto = (time.perf_counter() - t0) * 1000.0

    h_fugas = reglas.fugas(foto, None, c, pid_self)
    h_zombis = reglas.zombis(foto, None, c, pid_self)
    h_mcp = reglas.mcp_huerfanos(foto)

    t1 = time.perf_counter()
    datos_prof = fn_prof(None, c)
    ms_prof = (time.perf_counter() - t1) * 1000.0

    estado_temp: dict[str, Any] = {"ultimo_record_id": None, "alertas": {}, "muertes_recientes": []}
    h_prof = profunda.evaluar(datos_prof, estado_temp, c, foto.ahora)

    todos = [*h_fugas, *h_zombis, *h_mcp, *h_prof]
    linea_md = gestor.formatear_linea_estado(c, foto, len(todos))

    commit_gb = round(foto.commit_usado / GB, 2)
    ram_gb = round(foto.ram_total / GB, 2)
    top5 = sorted(foto.procs, key=lambda p: p.privado, reverse=True)[:5]

    lineas = [
        "=== DIAGNÓSTICO ESCUDO DE HOST (SOLO LECTURA) ===",
        linea_md,
        f"Memoria: commit {commit_gb} GB / RAM física {ram_gb} GB · Procesos leídos: {len(foto.procs)}",
        f"Tiempos: tomar_foto={ms_foto:.1f} ms · profunda.leer={ms_prof:.1f} ms",
        "Top 5 procesos por memoria privada:",
    ]
    for p in top5:
        lineas.append(f"  - {p.nombre} (pid {p.pid}): {round(p.privado / GB, 2)} GB")

    energia = datos_prof.get("energia") or {}
    lineas.append(
        "Candados de energía (AC): "
        + ", ".join(f"{k}={hex(v) if isinstance(v, int) else v}" for k, v in energia.items())
    )
    eventos = datos_prof.get("eventos") or []
    tareas = datos_prof.get("tareas") or []
    lineas.append(f"Eventos System (últimas 2 h): {len(eventos)} · Tareas raíz inspeccionadas: {len(tareas)}")

    if not todos:
        lineas.append("Hallazgos (0): ninguno (0 fugas, 0 zombis, 0 tareas por deshabilitar, energía en 0).")
    else:
        lineas.append(f"Hallazgos ({len(todos)}) [MODO DIAGNÓSTICO: 0 acciones ejecutadas]:")
        for h in todos:
            lineas.append(f"  * [{h.codigo}] ({h.accion}) {h.motivo} -> Qué hacer: {h.que_hacer}")

    return "\n".join(lineas), todos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vigia.escudo")
    parser.add_argument("comando", choices=["diagnostico"], help="Diagnóstico de solo lectura del host")
    parser.add_argument("--config", required=True, help="Ruta a proyectos.json")
    args = parser.parse_args(argv)

    try:
        cfg = config_mod.cargar(args.config)
    except ValueError as e:
        print(f"VIGÍA escudo: {e}", file=sys.stderr)
        return 2

    texto, _ = diagnosticar_en_memoria(cfg.escudo)
    print(texto)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
