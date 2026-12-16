"""Fuente `despacho-carpetas` (11-nov, integración con el bucle de flujo-venta, opción A: el bucle despacha, VIGÍA vigila).

Lee las cinco carpetas del bucle (`cola/ en_curso/ hecho/ incierto/ cola_pausada/`) y su `log/despacho.log`, y deriva un
encargo por cada `<id>.json`. No escribe nada en el bucle ni lanza nada: solo observa.

Mapeo: cola -> PENDIENTE (o «espera a X»), en_curso -> TRABAJANDO, hecho -> ENTREGADO (existe `informes\\<id>.md`, igual
que el criterio del bucle), incierto -> DETENIDO, cola_pausada -> PAUSADO.

Sus encargos usan la plataforma `cli-despachado`; para ellos el adaptador de esa plataforma se envuelve (los de otras
fuentes siguen en el adaptador original, sin cambios): el bucle no registra el pid de un REINTENTO (queda NO MEDIDO,
nunca «muerto») y un pid muerto mientras el bucle vive no se afirma detenido, porque el bucle lo cierra o reintenta en
su próxima vuelta (pausa de 15 s).

`contrato.FUENTES` (tupla que valida config.py) no se puede editar desde aquí; el tipo nuevo se suma a esa lista al importar.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

from .. import config as _config
from .. import procesos
from ..adaptadores import _comun
from ..contrato import Agente, Config, Encargo, Entregable, ResultadoEnvio, Senal
from .. import registro
from ..registro import registrar_adaptador, registrar_fuente
from . import _util

TIPO = "despacho-carpetas"
PLATAFORMA = "cli-despachado"
# Orden de avance de un encargo: se lista en este orden y, si un archivo se movió entre dos listados, gana la última etapa.
CARPETAS = ("cola", "cola_pausada", "en_curso", "incierto", "hecho")
LOG_MAX_BYTES = 400_000
MIN_BYTES_INFORME = 100
PLAZO_S = 10_800  # 2 × 90 min: cubre el timeout del bucle y su único reintento
_LINEA = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\s+([A-Z_]+)\s+(\S+)(.*)$")
_PID = re.compile(r"\bpid=(\d+)")

if TIPO not in _config.FUENTES:
    _config.FUENTES = _config.FUENTES + (TIPO,)


def _leer_log(ruta: str) -> list[str]:
    """Líneas completas del final del log del bucle. Log ausente = lista vacía (no es un error: el bucle aún no escribe)."""
    try:
        with open(ruta, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - LOG_MAX_BYTES))
            lineas = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return lineas[1:] if tam > LOG_MAX_BYTES and lineas else lineas


def _resumir_log(lineas: list[str]) -> dict[str, dict[str, Any]]:
    """Por id: último INICIO (hora y pid), hora del REINTENTO posterior a ese INICIO y última línea que lo nombra."""
    por_id: dict[str, dict[str, Any]] = {}
    for crudo in lineas:
        m = _LINEA.match(crudo)
        if not m:
            continue
        hora, verbo, id_, resto = m.group(1), m.group(2), m.group(3).rstrip(":"), m.group(4)
        d = por_id.setdefault(id_, {})
        d["ultima"] = crudo.strip()
        if verbo == "INICIO":
            pid = _PID.search(resto)
            d["inicio"], d["pid"], d["reintento"] = _util.a_epoca(hora), int(pid.group(1)) if pid else None, None
        elif verbo == "REINTENTO":
            d["reintento"] = _util.a_epoca(hora)
    return por_id


class FuenteDespachoCarpetas:
    tipo = TIPO

    def __init__(self) -> None:
        self.ultimos_problemas: list[str] = []

    def encargos(self, proyecto: Any, definicion: dict[str, Any], cfg: Config) -> list[Encargo]:
        if not definicion.get("carpeta"):
            raise ValueError(f"{TIPO}: falta 'carpeta' en la definición de la fuente")
        carpeta = definicion["carpeta"]
        if not os.path.isdir(carpeta):
            raise ValueError(f"{TIPO}: no existe la carpeta del bucle ({carpeta})")
        problemas: list[str] = []
        raiz = definicion.get("raiz") or proyecto.raiz
        latido = definicion.get("latido") or os.path.join(carpeta, "estado", "latido.txt")
        log = _resumir_log(_leer_log(definicion.get("log") or os.path.join(carpeta, "log", "despacho.log")))
        min_bytes = int(definicion.get("min_bytes_informe", MIN_BYTES_INFORME))
        prefijo = f"{proyecto.nombre}:despacho:"

        # 1) Listado: se queda con la etapa más avanzada de cada id (si un archivo se movió entre dos listados).
        etapa: dict[str, tuple[str, str, dict[str, Any]]] = {}
        for nombre in CARPETAS:
            sub = os.path.join(carpeta, nombre)
            try:
                archivos = sorted(f for f in os.listdir(sub) if f.lower().endswith(".json"))
            except OSError:
                continue
            for archivo in archivos:
                ruta = os.path.join(sub, archivo)
                try:
                    datos = _util.leer_json(ruta, nombre + "/" + archivo)
                except ValueError as e:
                    problemas.append(str(e))
                    continue
                if not isinstance(datos, dict):
                    problemas.append(f"{nombre}/{archivo}: no es un objeto JSON")
                    continue
                id_ = datos.get("id") if isinstance(datos.get("id"), str) and datos.get("id") else archivo[:-5]
                etapa[id_] = (nombre, ruta, datos)

        # 2) Un encargo por id.
        salida: list[Encargo] = []
        for id_, (nombre, ruta, datos) in sorted(etapa.items()):
            reg = log.get(id_, {})
            # JSON_INVALIDO nombra el archivo (no el id): su última línea sirve de motivo.
            ultima = reg.get("ultima") or (log.get(os.path.basename(ruta)) or {}).get("ultima")
            inicio, pid = None, None
            if nombre == "en_curso":
                if reg.get("reintento"):
                    inicio, pid = reg["reintento"], None  # el bucle no registra el pid nuevo: NO MEDIDO
                else:
                    inicio, pid = reg.get("inicio"), reg.get("pid")
                inicio = inicio or _comun.mtime(ruta)
            elif nombre == "incierto":
                inicio = reg.get("reintento") or reg.get("inicio") or _comun.mtime(ruta)
            deps = datos.get("depende_de") or []
            deps = [deps] if isinstance(deps, str) else [str(d) for d in deps if d]
            instrucciones = datos.get("instrucciones")
            salida.append(Encargo(
                id=prefijo + id_,
                proyecto=proyecto.nombre,
                fuente=TIPO,
                agente=Agente(PLATAFORMA, id_),
                orden=os.path.normpath(os.path.join(raiz, instrucciones)) if isinstance(instrucciones, str) and instrucciones else None,
                entregables=(Entregable(os.path.join(raiz, "informes", id_ + ".md"), None, min_bytes),),
                comprobaciones=("entregables",),
                depende_de=tuple(prefijo + d for d in deps),
                silencio_max_s=int(definicion.get("silencio_max_s", 900)),
                plazo_s=int(definicion.get("plazo_s", PLAZO_S)),
                despertar_permitido=False,
                inicio=inicio,
                pausado=nombre == "cola_pausada",
                motivo_pausa=(ultima or "en cola_pausada del bucle") if nombre == "cola_pausada" else None,
                extra={"carpeta": nombre, "pid": pid, "agente_bucle": datos.get("agente"), "ultima_linea_log": ultima,
                       "latido": latido, "herramienta": "claude-code"},
            ))
        self.ultimos_problemas = problemas
        return salida


class AdaptadorDespachoBucle:
    """`cli-despachado` envuelto: los encargos de esta fuente se observan aquí; los demás, en el adaptador original."""
    plataforma = PLATAFORMA
    observable = True
    puede_despertar = False

    def __init__(self, original: Any) -> None:
        self.original = original

    @_comun.protegido
    def observar(self, encargo: Encargo, cfg: Config) -> Senal:
        if encargo.fuente != TIPO:
            return self.original.observar(encargo, cfg)
        x = encargo.extra
        carpeta = x.get("carpeta")
        if carpeta == "incierto":
            return Senal(vivo=False, ultima_actividad=None, silencio_informa=False,
                         evidencia="el bucle lo dejó en incierto: " + str(x.get("ultima_linea_log") or "sin línea de log"))
        if carpeta != "en_curso":
            return Senal(vivo=None, ultima_actividad=None, silencio_informa=False, evidencia=f"en {carpeta}: no se observa")
        pid = x.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool):
            return Senal(vivo=None, ultima_actividad=None, silencio_informa=False,
                         evidencia="reintento: el bucle no registra el pid nuevo (NO MEDIDO)")
        existe = procesos.vivo(pid, encargo.inicio)
        if existe is True:
            return Senal(vivo=True, ultima_actividad=None, silencio_informa=False, evidencia=f"pid {pid}: vivo")
        if existe is None:
            return Senal(vivo=None, ultima_actividad=None, silencio_informa=False, evidencia=f"pid {pid}: no medible")
        bucle_vivo, detalle = latido_fresco(str(x.get("latido") or ""), time.time(), cfg.latido_despachador_max_s)
        if bucle_vivo:
            return Senal(vivo=None, ultima_actividad=None, silencio_informa=False,
                         evidencia=f"pid {pid}: ya no existe; el bucle vive ({detalle}) y lo cerrará o reintentará")
        return Senal(vivo=False, ultima_actividad=None, silencio_informa=False,
                     evidencia=f"pid {pid}: no vive y el bucle tampoco ({detalle})")

    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio:
        if encargo.fuente != TIPO:
            return self.original.despertar(encargo, mensaje, cfg)
        return ResultadoEnvio(False, "despacho-carpetas: el bucle no recibe mensajes; VIGÍA solo vigila")


def latido_fresco(ruta: str, ahora: float, maximo_s: int) -> tuple[bool, str]:
    t = _comun.mtime(ruta) if ruta else None
    if t is None:
        return False, "el archivo de latido no existe"
    edad = ahora - t
    return edad <= maximo_s, f"latido de hace {int(edad)} s"


def lineas_estado(cfg: Config, encargos: list[Encargo], ahora: float) -> dict[str, str]:
    """Una línea por proyecto con esta fuente, para ESTADO.md: latido del bucle y cuántos encargos hay en cada carpeta."""
    lineas: dict[str, str] = {}
    for nombre, proyecto in cfg.proyectos.items():
        for definicion in proyecto.fuentes:
            if definicion.get("tipo") != TIPO:
                continue
            latido = definicion.get("latido") or os.path.join(definicion.get("carpeta", ""), "estado", "latido.txt")
            fresco, detalle = latido_fresco(latido, ahora, cfg.latido_despachador_max_s)
            cuenta = {c: 0 for c in CARPETAS}
            for e in encargos:
                if e.proyecto == nombre and e.fuente == TIPO and e.extra.get("carpeta") in cuenta:
                    cuenta[e.extra["carpeta"]] += 1
            lineas[nombre] = (
                f"Bucle de despacho: {detalle}" + ("" if fresco else f" · ATRASADO (máx {cfg.latido_despachador_max_s} s)")
                + f" · en curso {cuenta['en_curso']} · en cola {cuenta['cola']} · hechos {cuenta['hecho']}"
                + f" · incierto {cuenta['incierto']} · pausados {cuenta['cola_pausada']}")
    return lineas


def _envolver_adaptador() -> None:
    """Idempotente. Si no había adaptador `cli-despachado` (registro de prueba), no hay nada que envolver."""
    actual = registro.ADAPTADORES.get(PLATAFORMA)
    if actual is not None and not isinstance(actual, AdaptadorDespachoBucle):
        registrar_adaptador(AdaptadorDespachoBucle(actual))


registrar_fuente(FuenteDespachoCarpetas())
_envolver_adaptador()
