"""Lectura y validación de proyectos.json (CONTRATO.md §9). Un error de forma es ValueError con el campo exacto."""
from __future__ import annotations

import json
import os
import re
from typing import Any

from .contrato import FUENTES, Config, Proyecto
from .escudo.reglas import validar_escudo as _escudo

MODOS = ("observar", "actuar")
INTERRUPTORES = ("despertar", "reabrir_despacho", "reiniciar_despachador")
# Claves de una fuente que son rutas (el resto, p. ej. remapeo_rutas, se deja tal cual).
RUTAS_FUENTE = ("cola", "abiertas", "latido", "raiz_entregas", "carpeta", "reintentar")
RUTAS_COMPROBACION = ("cwd", "repo", "ruta")
_UNIDAD = re.compile(r"^[A-Za-z]:[\\/]")


def _absoluta(ruta: str) -> bool:
    return os.path.isabs(ruta) or bool(_UNIDAD.match(ruta)) or ruta.startswith(("\\\\", "//"))


def _resolver(ruta: str, base: str) -> str:
    return ruta if _absoluta(ruta) else os.path.normpath(os.path.join(base, ruta))


def _entero(v: Any, campo: str, minimo: int = 0) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{campo}: debe ser un entero")
    if v < minimo:
        raise ValueError(f"{campo}: debe ser >= {minimo}")
    return v


def _texto(v: Any, campo: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{campo}: debe ser un texto no vacío")
    return v


def _dic(v: Any, campo: str) -> dict:
    if not isinstance(v, dict):
        raise ValueError(f"{campo}: debe ser un objeto")
    return v


def _lista(v: Any, campo: str) -> list:
    if not isinstance(v, list):
        raise ValueError(f"{campo}: debe ser una lista")
    return v


def _proyecto(nombre: str, crudo: Any, base: str) -> Proyecto:
    c = f"proyectos.{nombre}"
    d = _dic(crudo, c)
    if "raiz" not in d:
        raise ValueError(f"{c}.raiz: falta el campo")
    raiz = _resolver(_texto(d["raiz"], f"{c}.raiz"), base)
    if "fuentes" not in d:
        raise ValueError(f"{c}.fuentes: falta el campo")
    fuentes = []
    for i, f in enumerate(_lista(d["fuentes"], f"{c}.fuentes")):
        cf = f"{c}.fuentes[{i}]"
        f = dict(_dic(f, cf))
        if "tipo" not in f:
            raise ValueError(f"{cf}.tipo: falta el campo")
        if f["tipo"] not in FUENTES:
            raise ValueError(f"{cf}.tipo: '{f['tipo']}' no es una fuente conocida {FUENTES}")
        for k in RUTAS_FUENTE:
            if k in f:
                f[k] = _resolver(_texto(f[k], f"{cf}.{k}"), base)
        for k in ("silencio_max_s", "plazo_s"):
            if k in f:
                _entero(f[k], f"{cf}.{k}", 1)
        if "resultado_lanzador" in f and not isinstance(f["resultado_lanzador"], bool):
            raise ValueError(f"{cf}.resultado_lanzador: debe ser true o false")
        if "remapeo_rutas" in f:
            for a, b in _dic(f["remapeo_rutas"], f"{cf}.remapeo_rutas").items():
                _texto(b, f"{cf}.remapeo_rutas[{a}]")
        if "comprobaciones_por_clase" in f:
            for cl, nombres in _dic(f["comprobaciones_por_clase"], f"{cf}.comprobaciones_por_clase").items():
                for n in _lista(nombres, f"{cf}.comprobaciones_por_clase[{cl}]"):
                    _texto(n, f"{cf}.comprobaciones_por_clase[{cl}]")
        fuentes.append(f)
    comprobaciones = {}
    for n, definicion in _dic(d.get("comprobaciones", {}), f"{c}.comprobaciones").items():
        cc = f"{c}.comprobaciones.{n}"
        definicion = dict(_dic(definicion, cc))
        _texto(definicion.get("tipo"), f"{cc}.tipo")
        for k in RUTAS_COMPROBACION:
            if isinstance(definicion.get(k), str):
                definicion[k] = _resolver(definicion[k], base)
        comprobaciones[n] = definicion
    pausas = tuple(_resolver(_texto(p, f"{c}.pausas[{i}]"), base)
                   for i, p in enumerate(_lista(d.get("pausas", []), f"{c}.pausas")))
    alertas = dict(_dic(d.get("alertas", {}), f"{c}.alertas"))
    if alertas.get("buzon") is not None:
        _texto(alertas["buzon"], f"{c}.alertas.buzon")
    inter = {k: False for k in INTERRUPTORES}
    for k, v in _dic(d.get("interruptores", {}), f"{c}.interruptores").items():
        if not isinstance(v, bool):
            raise ValueError(f"{c}.interruptores.{k}: debe ser true o false")
        inter[k] = v
    return Proyecto(nombre, raiz, tuple(fuentes), comprobaciones, pausas, alertas, inter,
                    _despacho(d.get("despacho"), c, base), _despacho_unico(d.get("despacho_unico"), c))


DESPACHO_DEFECTO: dict[str, Any] = {
    "max_en_vuelo": 5, "por_vuelta": 1, "modelos": [], "modelo_por_defecto": None,
    "raices_fichas": [], "raices_trabajo": [], "reintentos": 2, "enfriamiento_s": 600}


def _despacho(crudo: Any, c: str, base: str) -> dict[str, Any]:
    """Bloque `despacho` (CONTRATO §13). Ausente = {} (no despacha). Presente: se completa con los valores por defecto."""
    if crudo is None:
        return {}
    d = _dic(crudo, f"{c}.despacho")
    for k in d:
        if k not in DESPACHO_DEFECTO:
            raise ValueError(f"{c}.despacho.{k}: clave desconocida (válidas: {', '.join(DESPACHO_DEFECTO)})")
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DESPACHO_DEFECTO.items()}
    for k, minimo in (("max_en_vuelo", 1), ("por_vuelta", 1), ("reintentos", 0), ("enfriamiento_s", 0)):
        if k in d:
            out[k] = _entero(d[k], f"{c}.despacho.{k}", minimo)
    if d.get("modelo_por_defecto") is not None:
        out["modelo_por_defecto"] = _texto(d["modelo_por_defecto"], f"{c}.despacho.modelo_por_defecto")
    for k in ("modelos", "raices_fichas", "raices_trabajo"):
        if k in d:
            items = [_texto(x, f"{c}.despacho.{k}[{i}]") for i, x in enumerate(_lista(d[k], f"{c}.despacho.{k}"))]
            out[k] = items if k == "modelos" else [_resolver(x, base) for x in items]
    return out


# Claves que el despachador único deriva solo (el interruptor `encendido` manda sobre `pausado`; la carpeta de VIGÍA sale de la fuente).
DESPACHO_UNICO_RESERVADAS = ("pausado", "vigia")


def _despacho_unico(crudo: Any, c: str) -> dict[str, Any]:
    """Bloque `despacho_unico` del proyecto: `encendido` (interruptor, FALSO por defecto) + los parámetros del
    `proyecto.json` del despachador (tope, reintentos, timeout_s, familias, modelos, raices_trabajo, puerta...), que valida
    el propio despachador (un bloque inválido deja ese proyecto bloqueado, nunca abierto). Ausente = {} (sin despacho)."""
    if crudo is None:
        return {}
    d = dict(_dic(crudo, f"{c}.despacho_unico"))
    for k in DESPACHO_UNICO_RESERVADAS:
        if k in d:
            raise ValueError(f"{c}.despacho_unico.{k}: lo deriva VIGÍA (usa 'encendido'); no se escribe aquí")
    if not isinstance(d.get("encendido", False), bool):
        raise ValueError(f"{c}.despacho_unico.encendido: debe ser true o false")
    d["encendido"] = d.get("encendido", False)
    return d


def _despachador(crudo: Any, base: str) -> dict[str, Any]:
    """Bloque global `despachador`: dónde viven los datos del despachador único (`base`) y su código (`codigo`, la carpeta
    que contiene el paquete `despachador`; es la única copia viva del código). Ausente = {} (no hay hilo, nada se despacha)."""
    if crudo is None:
        return {}
    d = _dic(crudo, "despachador")
    for k in d:
        if k not in ("base", "codigo"):
            raise ValueError(f"despachador.{k}: clave desconocida (válidas: base, codigo)")
    out = {"base": _resolver(_texto(d.get("base"), "despachador.base"), base)}
    if d.get("codigo") is not None:
        out["codigo"] = _resolver(_texto(d["codigo"], "despachador.codigo"), base)
    return out


def _astras(crudo: Any, base: str) -> dict[str, Any]:
    d = dict(_dic(crudo, "astras"))
    if "estado" in d:
        d["estado"] = _resolver(_texto(d["estado"], "astras.estado"), base)
    por_chat = _dic(d.get("proyecto_por_chat", {}), "astras.proyecto_por_chat")
    for k, v in por_chat.items():
        _texto(v, f"astras.proyecto_por_chat[{k}]")
    d["proyecto_por_chat"] = dict(por_chat)
    d["proyecto_por_defecto"] = _texto(d.get("proyecto_por_defecto", "sin-proyecto"), "astras.proyecto_por_defecto")
    return d


def _descubrir_proyectos(d: dict, base: str, proyectos: dict[str, Proyecto]) -> None:
    """`encargos_raiz` (CONTRATO §12.9): cada subcarpeta es un proyecto, sin declararlo. Un coordinador nuevo solo
    crea su carpeta y deja encargos. Los proyectos declarados conservan su definición; los descubiertos nacen
    con `interruptores_por_defecto` (todo apagado si no se indica)."""
    if d.get("encargos_raiz") is None:
        return
    raiz = _resolver(_texto(d["encargos_raiz"], "encargos_raiz"), base)
    inter = {k: False for k in INTERRUPTORES}
    for k, v in _dic(d.get("interruptores_por_defecto", {}), "interruptores_por_defecto").items():
        if not isinstance(v, bool):
            raise ValueError(f"interruptores_por_defecto.{k}: debe ser true o false")
        inter[k] = v
    try:
        carpetas = sorted(e.name for e in os.scandir(raiz) if e.is_dir())
    except OSError:
        return  # sin carpeta raíz no hay nada que descubrir; los declarados siguen igual
    for nombre in carpetas:
        if nombre.startswith((".", "_")) or ":" in nombre or nombre in proyectos:
            continue
        carpeta = os.path.join(raiz, nombre)
        proyectos[nombre] = Proyecto(nombre, carpeta, ({"tipo": "carpeta-encargos", "carpeta": carpeta},), {}, (), {},
                                     dict(inter))


def desde_dict(d: Any, base: str) -> Config:
    d = _dic(d, "(raíz)")
    for k in ("version", "proyectos"):
        if k not in d:
            raise ValueError(f"{k}: falta el campo")
    if d["version"] != 1 or isinstance(d["version"], bool):
        raise ValueError("version: solo se admite 1")
    modo = d.get("modo", "observar")
    if modo not in MODOS:
        raise ValueError(f"modo: debe ser uno de {MODOS}")
    esperas = _lista(d.get("despertar_esperas_s", [600, 1200, 2400]), "despertar_esperas_s")
    esperas = tuple(_entero(v, f"despertar_esperas_s[{i}]") for i, v in enumerate(esperas))
    proyectos = {n: _proyecto(n, p, base) for n, p in _dic(d["proyectos"], "proyectos").items()}
    _descubrir_proyectos(d, base, proyectos)
    puente = d.get("ruta_puente", "")
    if not isinstance(puente, str):
        raise ValueError("ruta_puente: debe ser un texto")
    despachador = _despachador(d.get("despachador"), base)
    for n, p in proyectos.items():
        if p.despacho_unico.get("encendido") and not despachador:
            raise ValueError(f"proyectos.{n}.despacho_unico.encendido: hace falta el bloque 'despachador' (base y codigo)")
    return Config(
        intervalo_s=_entero(d.get("intervalo_s", 60), "intervalo_s", 1),
        modo=modo,
        ruta_puente=_resolver(puente, base) if puente else "",
        carpeta_estado=_resolver(_texto(d.get("carpeta_estado", "estado"), "carpeta_estado"), base),
        despertar_esperas_s=esperas,
        despertar_max=_entero(d.get("despertar_max", 3), "despertar_max"),
        reaperturas_max=_entero(d.get("reaperturas_max", 2), "reaperturas_max"),
        latido_despachador_max_s=_entero(d.get("latido_despachador_max_s", 300), "latido_despachador_max_s", 1),
        proyectos=proyectos,
        astras=_astras(d.get("astras", {}), base),
        accion_antiguedad_max_s=_entero(d.get("accion_antiguedad_max_s", 86400), "accion_antiguedad_max_s"),
        despachador=despachador,
        escudo=_escudo(d.get("escudo")),
    )


def cargar(ruta: str) -> Config:
    """Lee y valida `ruta`. Rutas relativas se resuelven contra la carpeta del archivo."""
    ruta = os.path.abspath(ruta)
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            crudo = json.load(f)
    except FileNotFoundError:
        raise ValueError(f"config ilegible: no existe {ruta}") from None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"config ilegible: {ruta}: {e}") from None
    return desde_dict(crudo, os.path.dirname(ruta))


def cargar_o_anterior(ruta: str, anterior: Config | None) -> tuple[Config, str | None]:
    """Si `ruta` falla y hay `anterior`, devuelve (anterior, texto del problema). Sin anterior, propaga ValueError."""
    try:
        return cargar(ruta), None
    except ValueError as e:
        if anterior is None:
            raise
        return anterior, str(e)
