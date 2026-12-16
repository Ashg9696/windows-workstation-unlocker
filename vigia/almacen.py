"""Todo lo que toca `estado/`: escrituras atómicas, estados, candado, latido, bitácora, alertas (CONTRATO.md §8)."""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, fields
from datetime import datetime, timezone
from typing import Any

from . import procesos
from .contrato import Cabal, Causa, EstadoEncargo, Vida

ESTADO_JSON = "estado.json"
BITACORA = "bitacora.jsonl"
ALERTAS = "ALERTAS.md"
LATIDO = "vigia-latido.txt"
LOCK = "vigia.lock"
DESPACHOS = "despachos.json"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def escribir_atomico(ruta: str, texto: str) -> None:
    """Temporal en la misma carpeta + os.replace; 3 reintentos con 0,2 s (antivirus/lectores concurrentes)."""
    carpeta = os.path.dirname(os.path.abspath(ruta))
    os.makedirs(carpeta, exist_ok=True)
    tmp = os.path.join(carpeta, f".{os.path.basename(ruta)}.{os.getpid()}.tmp")
    ultimo: Exception | None = None
    for intento in range(3):
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(texto)
            os.replace(tmp, ruta)
            return
        except OSError as e:
            ultimo = e
            if intento < 2:
                time.sleep(0.2)
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise ultimo  # type: ignore[misc]


# --------------------------------------------------------------------------- estados

def _a_dict(e: EstadoEncargo) -> dict[str, Any]:
    d = asdict(e)
    for k in ("vida", "cabal", "causa"):
        d[k] = getattr(e, k).value
    d["faltante"] = list(e.faltante)
    return d


def _de_dict(id_: str, d: dict[str, Any]) -> EstadoEncargo:
    validos = {f.name for f in fields(EstadoEncargo)}
    kw = {k: v for k, v in d.items() if k in validos}
    kw["id"] = id_
    if "vida" in kw:
        kw["vida"] = Vida(kw["vida"])
    if "cabal" in kw:
        kw["cabal"] = Cabal(kw["cabal"])
    if "causa" in kw:
        kw["causa"] = Causa(kw["causa"])
    kw["faltante"] = tuple(kw.get("faltante") or ())
    return EstadoEncargo(**kw)


def guardar_estados(carpeta: str, estados: dict[str, EstadoEncargo], modo: str, ahora: float) -> None:
    doc = {"version": 1, "actualizado": ahora, "modo": modo,
           "encargos": {i: _a_dict(e) for i, e in estados.items()}}
    escribir_atomico(os.path.join(carpeta, ESTADO_JSON), json.dumps(doc, ensure_ascii=False, indent=1))


def cargar_estados(carpeta: str, anterior: dict[str, EstadoEncargo] | None = None
                   ) -> tuple[dict[str, EstadoEncargo], str | None]:
    """(estados, problema). Archivo ausente: ({}, None). Ilegible: (anterior o {}, texto) y deja copia del
    archivo dañado en estado.json.corrupto para no perder evidencia."""
    ruta = os.path.join(carpeta, ESTADO_JSON)
    if not os.path.exists(ruta):
        return {}, None
    try:
        with open(ruta, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict) or not isinstance(doc.get("encargos"), dict):
            raise ValueError("falta la clave 'encargos'")
        return {i: _de_dict(i, d) for i, d in doc["encargos"].items()}, None
    except (OSError, ValueError, TypeError, KeyError) as e:  # JSONDecodeError es ValueError
        try:
            shutil.copyfile(ruta, ruta + ".corrupto")
        except OSError:
            pass
        return (dict(anterior) if anterior else {}), f"estado.json ilegible: {e}"


# --------------------------------------------------------------------------- despachos (F5)

def cargar_despachos(carpeta: str) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    """(registro, problema). Ausente: ({}, None). Ilegible: (None, texto): quien lo lea NO debe lanzar nada."""
    ruta = os.path.join(carpeta, DESPACHOS)
    if not os.path.exists(ruta):
        return {}, None
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            doc = json.load(f)
        reg = doc.get("despachos") if isinstance(doc, dict) else None
        if not isinstance(reg, dict) or not all(isinstance(v, dict) for v in reg.values()):
            raise ValueError("falta la clave 'despachos' o su forma no es la esperada")
        return reg, None
    except (OSError, ValueError) as e:
        return None, f"{DESPACHOS} ilegible: {e}"


def guardar_despachos(carpeta: str, despachos: dict[str, dict[str, Any]]) -> None:
    escribir_atomico(os.path.join(carpeta, DESPACHOS),
                     json.dumps({"version": 1, "despachos": despachos}, ensure_ascii=False, indent=1))


# --------------------------------------------------------------------------- candado

class Candado:
    """Una sola instancia de VIGÍA. Guarda pid y hora de creación del proceso: un candado de un proceso
    muerto, o de un pid reutilizado por otro programa, se toma."""

    def __init__(self, carpeta: str):
        self.ruta = os.path.join(carpeta, LOCK)
        self._tengo = False

    def _ajeno_vivo(self) -> bool:
        try:
            with open(self.ruta, encoding="utf-8") as f:
                d = json.load(f)
            pid, creado = int(d["pid"]), d.get("creado")
        except (OSError, ValueError, KeyError, TypeError):
            return False  # ilegible: no es de nadie
        return procesos.vivo(pid, creado) is not False  # None (no medible) cuenta como vivo: lo más conservador

    def tomar(self) -> bool:
        if self._tengo:
            return True
        if os.path.exists(self.ruta) and self._ajeno_vivo():
            return False
        pid = os.getpid()
        escribir_atomico(self.ruta, json.dumps({"pid": pid, "creado": procesos.creado(pid)}))
        self._tengo = True
        return True

    def soltar(self) -> None:
        if self._tengo:
            self._tengo = False
            try:
                os.remove(self.ruta)
            except OSError:
                pass


# --------------------------------------------------------------------------- latido, bitácora, alertas

def latido(carpeta: str, ahora: float) -> None:
    escribir_atomico(os.path.join(carpeta, LATIDO), f"{_iso(ahora)} {ahora:.0f}\n")


def bitacora(carpeta: str, registro: dict[str, Any] | list[dict[str, Any]], ahora: float | None = None) -> None:
    """Agrega una línea JSON por registro (acepta un lote), cada una con `ts` (UTC, segundos)."""
    lote = [registro] if isinstance(registro, dict) else registro
    if not lote:
        return
    ts = time.time() if ahora is None else ahora
    os.makedirs(carpeta, exist_ok=True)
    lineas = "".join(json.dumps({"ts": ts, **r}, ensure_ascii=False, default=str) + "\n" for r in lote)
    with open(os.path.join(carpeta, BITACORA), "a", encoding="utf-8", newline="\n") as f:
        f.write(lineas)


def alertar(carpeta: str, ahora: float, proyecto: str, encargo: str, causa: str, que_hacer: str) -> None:
    """Una línea en ALERTAS.md: fecha, proyecto, encargo, causa y qué debe hacer G."""
    ruta = os.path.join(carpeta, ALERTAS)
    os.makedirs(carpeta, exist_ok=True)
    nuevo = not os.path.exists(ruta)
    fecha = datetime.fromtimestamp(ahora).astimezone().strftime("%Y-%m-%d %H:%M")
    limpio = lambda s: str(s).replace("\n", " ").replace("\r", " ")  # noqa: E731
    with open(ruta, "a", encoding="utf-8", newline="\n") as f:
        if nuevo:
            f.write("# ALERTAS DE VIGÍA\n\n")
        f.write(f"- {fecha} · {limpio(proyecto)} · {limpio(encargo)} · {limpio(causa)} · Qué hacer: {limpio(que_hacer)}\n")


def cerrar_alerta(carpeta: str, ahora: float, proyecto: str, encargo: str, causa: str, motivo: str) -> None:
    """Línea de cierre en ALERTAS.md cuando la causa de una alerta desapareció. ALERTAS.md sigue siendo solo-agregar: la
    historia no se borra. La causa va en minúsculas y sin guion bajo para que no se confunda con la alerta que cierra."""
    ruta = os.path.join(carpeta, ALERTAS)
    os.makedirs(carpeta, exist_ok=True)
    nuevo = not os.path.exists(ruta)
    fecha = datetime.fromtimestamp(ahora).astimezone().strftime("%Y-%m-%d %H:%M")
    limpio = lambda s: str(s).replace("\n", " ").replace("\r", " ")  # noqa: E731
    with open(ruta, "a", encoding="utf-8", newline="\n") as f:
        if nuevo:
            f.write("# ALERTAS DE VIGÍA\n\n")
        f.write(f"- {fecha} · {limpio(proyecto)} · {limpio(encargo)} · RESUELTA · "
                f"Cierre de «{limpio(causa).lower().replace('_', ' ')}»: {limpio(motivo)}\n")
