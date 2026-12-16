"""Fuente `carpeta-encargos` (CONTRATO.md §3): cada *.json de la carpeta es un encargo de un coordinador."""
from __future__ import annotations

import logging
import os
from typing import Any

from .. import almacen
from ..contrato import PLATAFORMAS, Agente, Config, Encargo, Entregable, Proyecto
from ..registro import registrar_fuente
from ._util import a_epoca, leer_json

log = logging.getLogger("vigia.fuentes.carpeta_encargos")


POR_LANZAR = "por-lanzar"
PLATAFORMA_DESPACHABLE = "claude-chat"


def _lanzar(d: Any, plataforma: str) -> dict[str, Any]:
    """Valida el bloque `lanzar` (CONTRATO §13). VIGÍA nunca modifica el archivo del encargo."""
    if not isinstance(d, dict):
        raise ValueError("'lanzar' debe ser un objeto")
    if plataforma != PLATAFORMA_DESPACHABLE:
        raise ValueError(f"plataforma no despachable: {plataforma!r}")
    for k in ("ficha", "cwd"):
        if not isinstance(d.get(k), str) or not d[k].strip():
            raise ValueError(f"'lanzar.{k}' es obligatorio y debe ser un texto")
    modelo = d.get("modelo")
    if modelo is not None and (not isinstance(modelo, str) or not modelo.strip()):
        raise ValueError("'lanzar.modelo' debe ser un texto")
    prioridad = d.get("prioridad", 100)
    if isinstance(prioridad, bool) or not isinstance(prioridad, int):
        raise ValueError("'lanzar.prioridad' debe ser un entero")
    return {"ficha": d["ficha"], "cwd": d["cwd"], "modelo": modelo, "prioridad": prioridad}


def _construir(d: Any, proyecto: Proyecto, definicion: dict[str, Any], archivo: str = "",
               registro: Any = None) -> Encargo:
    """Valida un JSON de encargo y lo convierte. Cualquier defecto lanza ValueError con el motivo.
    `registro` entrega el registro de despachos (solo se pide si el encargo trae `lanzar`)."""
    if not isinstance(d, dict):
        raise ValueError("no es un objeto JSON")
    ident = d.get("id")
    if not isinstance(ident, str) or not ident.strip():
        raise ValueError("falta 'id'")
    ag = d.get("agente")
    despachable = d.get("lanzar") is not None
    if not isinstance(ag, dict) or not ag.get("plataforma") or not (ag.get("ref") or despachable):
        raise ValueError("falta 'agente' con plataforma y ref")
    if ag["plataforma"] not in PLATAFORMAS:
        raise ValueError(f"plataforma desconocida {ag['plataforma']!r}")
    lanzar = _lanzar(d["lanzar"], ag["plataforma"]) if despachable else None
    entregables = []
    for i, e in enumerate(d.get("entregables") or []):
        if not isinstance(e, dict) or not e.get("ruta"):
            raise ValueError(f"el entregable {i} no trae 'ruta'")
        entregables.append(Entregable(str(e["ruta"]), e.get("centinela"), int(e.get("min_bytes", 1))))
    inicio = None
    if d.get("inicio") is not None:
        inicio = a_epoca(d["inicio"])
        if inicio is None:
            raise ValueError(f"'inicio' no es una fecha ISO: {d['inicio']!r}")
    desp = d.get("despertar") or {}
    if not isinstance(desp, dict):
        raise ValueError("'despertar' debe ser un objeto")
    prefijo = f"{proyecto.nombre}:carpeta-encargos:"
    ident_completo = prefijo + ident.strip()
    ref, extra = str(ag.get("ref")), {}
    if lanzar is not None:
        # El agente despachable se identifica con el UUID que acuñó VIGÍA; hasta lanzarlo, "por-lanzar" (PENDIENTE).
        reg = (registro() if registro else {}).get(ident_completo)
        ref, inicio = POR_LANZAR, None
        if reg:
            ref = str(reg.get("uuid") or POR_LANZAR)
            lanzado = reg.get("lanzado")
            inicio = float(lanzado) if isinstance(lanzado, (int, float)) and not isinstance(lanzado, bool) else None
        extra = {"lanzar": lanzar, "archivo": archivo}
    dd = d.get("despachador")
    if isinstance(dd, dict):
        # Encargo que dejó el despachador único: sus datos de ejecución (pid, intento, estado, familia) viajan en `extra`
        # para los adaptadores (`cli-despachado` mide el pid). VIGÍA los lee y no los escribe: el dueño es el despachador.
        extra = {**extra, "despachador": dict(dd)}
        if isinstance(dd.get("pid"), int) and not isinstance(dd.get("pid"), bool):
            extra["pid"] = dd["pid"]
        if isinstance(dd.get("familia"), str):
            extra["herramienta"] = dd["familia"]
    deps = tuple(x if ":" in str(x) else prefijo + str(x) for x in (d.get("depende_de") or []))
    return Encargo(
        id=ident_completo,
        proyecto=proyecto.nombre,
        fuente="carpeta-encargos",
        agente=Agente(ag["plataforma"], ref),
        orden=d.get("orden") or None,
        entregables=tuple(entregables),
        comprobaciones=tuple(d.get("comprobaciones") or ("entregables",)),
        depende_de=deps,
        silencio_max_s=int(d.get("silencio_max_s", definicion.get("silencio_max_s", 900))),
        plazo_s=int(d.get("plazo_s", definicion.get("plazo_s", 14400))),
        despertar_permitido=bool(desp.get("permitido", True)),
        despertar_max=int(desp.get("max", 3)),
        inicio=inicio,
        pausado=bool(d.get("pausado", False)),
        motivo_pausa=d.get("motivo_pausa") or None,
        extra=extra,
    )


class FuenteCarpetaEncargos:
    tipo = "carpeta-encargos"

    def __init__(self) -> None:
        # Problemas de la última llamada (un JSON saltado = una línea). El lazo puede leerlos y alertar.
        self.ultimos_problemas: list[str] = []

    def encargos(self, proyecto: Proyecto, definicion: dict[str, Any], cfg: Config) -> list[Encargo]:
        self.ultimos_problemas = []
        carpeta = definicion.get("carpeta")
        if not carpeta:
            raise ValueError("carpeta-encargos: falta 'carpeta' en la definición de la fuente")
        if not os.path.isdir(carpeta):
            raise ValueError(f"carpeta-encargos: no existe la carpeta {carpeta}")
        try:
            nombres = sorted(n for n in os.listdir(carpeta) if n.lower().endswith(".json"))
        except OSError as e:
            raise ValueError(f"carpeta-encargos: no se pudo listar {carpeta}: {e}") from e
        salida: list[Encargo] = []
        ids: set[str] = set()
        cache: list[dict[str, Any]] = []

        def registro() -> dict[str, Any]:  # se lee una vez y solo si algún encargo trae `lanzar`
            if not cache:
                leido = almacen.cargar_despachos(cfg.carpeta_estado)[0] if cfg.carpeta_estado else None
                cache.append(leido or {})
            return cache[0]

        for n in nombres:
            ruta = os.path.join(carpeta, n)
            try:
                enc = _construir(leer_json(ruta, "encargo"), proyecto, definicion, n, registro)
                if enc.id in ids:
                    raise ValueError(f"id repetido {enc.id}")
            except (ValueError, TypeError) as e:
                self._problema(f"{n}: {e}")
                continue
            ids.add(enc.id)
            salida.append(enc)
        return salida

    def _problema(self, texto: str) -> None:
        self.ultimos_problemas.append(texto)
        log.warning("encargo saltado: %s", texto)


registrar_fuente(FuenteCarpetaEncargos())
