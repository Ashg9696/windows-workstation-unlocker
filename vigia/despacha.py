"""Función DESPACHA (F5, CONTRATO.md §13) — RETIRADA el 11-nov-2026: la reemplaza el despachador único (`despacho_unico.py`).

El archivo se conserva INACTIVO (y con sus pruebas) por si hay que mirar cómo funcionaba: `F5_ACTIVO = False` hace que
`paso` no lance nada aunque un proyecto traiga el bloque `despacho` y el interruptor `despachar` (solo avisa en ESTADO.md).
Dos dueños del mismo encargo (F5 y el despachador único) duplicarían agentes; por eso no se enciende. Para volver a F5 haría
falta cambiar la constante a mano Y apagar el bloque `despachador` de `proyectos.json`.

Función DESPACHA (CONTRATO.md §13): lanza los encargos de una cola por el puente, de a N a la vez.

Es un programa: no llama a ningún modelo, no decide contenido, no reescribe fichas. El único texto que sale hacia
un agente es la PLANTILLA FIJA de `lanzar`. Todo envío pasa por `despierta.canal(cfg)`, que las pruebas reemplazan.
La propiedad que más importa: un encargo con registro LANZADO (o LANZANDO/INCIERTO) NUNCA se vuelve a lanzar.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from typing import Any

from . import almacen, cadenas, despierta
from .contrato import Accion, Causa, Config, Decision, Encargo, EstadoEncargo, Proyecto, ResultadoEnvio, Vida

F5_ACTIVO = False   # retirada: la reemplaza el despachador único (`despacho_unico.py`); las pruebas de F5 la encienden a propósito
LANZANDO, LANZADO, FALLIDO, INCIERTO = "LANZANDO", "LANZADO", "FALLIDO", "INCIERTO"
LANZANDO_VIEJO_S = 120    # un LANZANDO más viejo que esto es sospechoso: VIGÍA pudo morir a mitad del envío
INCIERTO_S = 300          # sin archivo de sesión pasado este tiempo, no se sabe si el agente partió
RECHAZADO = "RECHAZADO"   # prefijo de `respuesta` de un FALLIDO definitivo (falló una validación)
PRIORIDAD_DEFECTO = 100
DEFECTOS: dict[str, Any] = {"max_en_vuelo": 5, "por_vuelta": 1, "modelos": (), "modelo_por_defecto": None,
                            "raices_fichas": (), "raices_trabajo": (), "reintentos": 2, "enfriamiento_s": 600}
_ID_SEGURO = re.compile(r"[^A-Za-z0-9_.:\-]")
_NOMBRE_SEGURO = re.compile(r"[^A-Za-z0-9._-]")


def param(proyecto: Proyecto, clave: str) -> Any:
    """Valor del bloque `despacho` del proyecto, con su valor por defecto."""
    return (proyecto.despacho or {}).get(clave, DEFECTOS[clave])


def tiene_bloque(proyecto: Proyecto) -> bool:
    return bool(proyecto.despacho)


def activo(proyecto: Proyecto) -> bool:
    return tiene_bloque(proyecto) and bool(proyecto.interruptores.get("despachar", False))


def _entero(valor: Any) -> int:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else 0


# --------------------------------------------------------------------------- la regla (pura, reloj inyectado)

def _terminal(est: EstadoEncargo | None) -> bool:
    """Un encargo en vuelo libera su cupo al entregarse, vencer o escalarse. DETENIDO sin escalar sigue ocupando."""
    return est is not None and (est.vida in (Vida.ENTREGADO, Vida.VENCIDO) or est.escalado)


def _de(proyecto: Proyecto, encargos: list[Encargo]) -> list[Encargo]:
    return [e for e in encargos if e.proyecto == proyecto.nombre]


def en_vuelo(encargos: list[Encargo], estados: dict[str, EstadoEncargo], despachos: dict[str, dict[str, Any]],
             proyecto: Proyecto) -> list[Encargo]:
    """Encargos con registro LANZANDO/LANZADO que no son terminales, más los INCIERTO (esos ocupan cupo hasta
    que alguien los resuelva a mano)."""
    salida = []
    for e in _de(proyecto, encargos):
        reg = despachos.get(e.id)
        if not reg:
            continue
        s = reg.get("estado")
        if s == INCIERTO or (s in (LANZANDO, LANZADO) and not _terminal(estados.get(e.id))):
            salida.append(e)
    return salida


def _prioridad(e: Encargo) -> int:
    p = (e.extra.get("lanzar") or {}).get("prioridad", PRIORIDAD_DEFECTO)
    return p if isinstance(p, int) and not isinstance(p, bool) else PRIORIDAD_DEFECTO


def _orden(e: Encargo) -> tuple[int, str, str]:
    return _prioridad(e), str(e.extra.get("archivo") or "").lower(), e.id


def _reintentable(reg: dict[str, Any] | None, reintentos: int) -> bool:
    if reg is None:
        return True
    return reg.get("estado") == FALLIDO and _entero(reg.get("intentos")) <= reintentos


def en_cola(encargos: list[Encargo], estados: dict[str, EstadoEncargo], despachos: dict[str, dict[str, Any]],
            proyecto: Proyecto) -> list[Encargo]:
    """Encargos con `lanzar` que aún no partieron (sin registro, o FALLIDO con reintentos pendientes), sin pausa y
    sin entregar, ordenados por prioridad y nombre de archivo. No mira dependencias ni cupo."""
    reintentos = param(proyecto, "reintentos")
    cola = [e for e in _de(proyecto, encargos)
            if "lanzar" in e.extra and not e.pausado and _reintentable(despachos.get(e.id), reintentos)
            and getattr(estados.get(e.id), "vida", None) is not Vida.ENTREGADO]
    return sorted(cola, key=_orden)


def pausa_proyecto(proyecto: Proyecto) -> bool:
    return any(os.path.exists(r) for r in proyecto.pausas)


def compuerta(encargos: list[Encargo], estados: dict[str, EstadoEncargo], despachos: dict[str, dict[str, Any]],
              proyecto: Proyecto, ahora: float) -> str | None:
    """Motivo por el que no se lanza nada: la última causa diagnosticada de un encargo lanzado por VIGÍA en este
    proyecto fue LOGIN o CUPO hace menos de `enfriamiento_s`. El momento es cuando el encargo entró a su estado."""
    espera = param(proyecto, "enfriamiento_s")
    for e in _de(proyecto, encargos):
        est = estados.get(e.id)
        if est is None or e.id not in despachos or est.causa not in (Causa.LOGIN, Causa.CUPO):
            continue
        if ahora - est.desde < espera:
            return f"{est.causa.value} en {e.id} hace {int(ahora - est.desde)} s (enfriamiento {espera} s)"
    return None


def elegir(encargos: list[Encargo], estados: dict[str, EstadoEncargo], despachos: dict[str, dict[str, Any]],
           proyecto: Proyecto, ahora: float) -> list[Encargo]:
    """Qué encargos lanzar ahora en `proyecto`: a lo más min(cupo, por_vuelta), por prioridad y nombre."""
    if not tiene_bloque(proyecto) or pausa_proyecto(proyecto):
        return []
    if compuerta(encargos, estados, despachos, proyecto, ahora):
        return []
    cupo = param(proyecto, "max_en_vuelo") - len(en_vuelo(encargos, estados, despachos, proyecto))
    if cupo <= 0:
        return []
    listos = [e for e in en_cola(encargos, estados, despachos, proyecto)
              if not cadenas.dependencias_abiertas(e, estados)]
    return listos[:max(0, min(cupo, param(proyecto, "por_vuelta")))]


# --------------------------------------------------------------------------- registro propio

def _guardar(cfg: Config, despachos: dict[str, dict[str, Any]]) -> None:
    almacen.guardar_despachos(cfg.carpeta_estado, despachos)


def _archivo_de_sesion(sesion: str) -> str | None:
    """Misma búsqueda que `claude_chat.buscar_sesion` (perezoso: evita importar los adaptadores al cargar)."""
    from .adaptadores import _comun, claude_chat
    return _comun.buscar_sesion(claude_chat.RAIZ, sesion, os.path.join("*", "{ref}.jsonl"))


def resolver_pendientes(despachos: dict[str, dict[str, Any]], estados: dict[str, EstadoEncargo],
                        ahora: float, prefijo: str = "") -> list[str]:
    """Un LANZANDO de más de 120 s es de un VIGÍA que murió a mitad del envío. Con archivo de sesión (o con el
    encargo ya entregado) el agente partió: LANZADO. Sin sesión y pasados 300 s: INCIERTO (nunca se relanza solo).
    Modifica `despachos`; devuelve los ids que pasaron a INCIERTO."""
    inciertos: list[str] = []
    for id_, reg in despachos.items():
        if reg.get("estado") != LANZANDO or not id_.startswith(prefijo):
            continue
        pedido = reg.get("pedido")
        if not isinstance(pedido, (int, float)) or ahora - pedido <= LANZANDO_VIEJO_S:
            continue
        est = estados.get(id_)
        if (est is not None and est.vida is Vida.ENTREGADO) or _archivo_de_sesion(str(reg.get("uuid") or "")):
            reg["estado"], reg["lanzado"] = LANZADO, pedido
        elif ahora - pedido >= INCIERTO_S:
            reg["estado"] = INCIERTO
            inciertos.append(id_)
    return inciertos


# --------------------------------------------------------------------------- el lanzamiento

def _real(ruta: str) -> str:
    return os.path.normcase(os.path.realpath(ruta))


def _bajo(ruta: str, raices: Any) -> bool:
    r = _real(ruta)
    for raiz in raices or ():
        b = _real(str(raiz))
        try:
            if os.path.commonpath([r, b]) == b:
                return True
        except ValueError:  # otra unidad
            continue
    return False


SIN_PERMISOS = ("la carpeta de trabajo no trae .claude" + chr(92) + "settings.json con permisos: "
                "el agente no podría escribir")


def _trae_permisos(cwd: str) -> bool:
    """`<cwd>/.claude/settings.json` existe, es JSON y es un objeto con la clave `permissions` (sin interpretar más).
    Un `claude -p` lanzado sin él no puede escribir su entregable. VIGÍA no crea ni modifica ese archivo."""
    try:
        with open(os.path.join(cwd, ".claude", "settings.json"), encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and "permissions" in d


def _rechazo(lz: dict[str, Any], modelo: str | None, proyecto: Proyecto) -> str | None:
    """Motivo por el que el encargo NO se lanza (CONTRATO §13.5.1), o None si pasa todas las validaciones."""
    ficha, cwd = str(lz.get("ficha") or ""), str(lz.get("cwd") or "")
    if any(ord(c) < 32 for c in ficha + cwd):
        return "la ficha o la carpeta traen caracteres de control"
    if not os.path.isfile(ficha) or not ficha.lower().endswith(".md"):
        return f"la ficha no existe o no es un .md: {ficha}"
    if not _bajo(ficha, param(proyecto, "raices_fichas")):
        return f"la ficha cae fuera de raices_fichas: {ficha}"
    if not os.path.isdir(cwd):
        return f"la carpeta de trabajo no existe: {cwd}"
    if not _bajo(cwd, param(proyecto, "raices_trabajo")):
        return f"la carpeta de trabajo cae fuera de raices_trabajo: {cwd}"
    if not _trae_permisos(cwd):
        return SIN_PERMISOS
    if not modelo or modelo not in param(proyecto, "modelos"):
        return f"modelo no permitido: {modelo!r}"
    return None


def plantilla(encargo_id: str, copia: str, original: str, modelo: str, sesion: str) -> str:
    """Plantilla FIJA: VIGÍA jamás reenvía texto libre del encargo (el id se limpia de todo lo que no sea seguro).
    El agente lee la COPIA de la ficha, que vive dentro de su carpeta de trabajo (fuera de ella `claude -p` no lee)."""
    ident = _ID_SEGURO.sub("_", encargo_id)
    return (f"[[PUENTE desacoplado modelo={modelo} sesion={sesion}]]\n"
            f"VIGÍA · encargo {ident} · Lee completa la ficha «{copia}» y ejecútala. "
            f"Es una copia fiel de «{original}». "
            f"Tu carpeta de trabajo es esta. Cierra como la ficha indique.")


def copiar_ficha(encargo_id: str, ficha: str, cwd: str) -> tuple[str, str]:
    """Copia los BYTES de la ficha a `<cwd>/_salidas/<id>.ficha.md` (temporal en la misma carpeta + os.replace; si ya
    existe, por un reintento, se reemplaza). Devuelve (ruta de la copia, sha256). Lanza OSError si no puede."""
    with open(ficha, "rb") as f:
        datos = f.read()
    carpeta = os.path.join(cwd, "_salidas")
    os.makedirs(carpeta, exist_ok=True)
    destino = os.path.join(carpeta, _NOMBRE_SEGURO.sub("_", encargo_id) + ".ficha.md")
    tmp = destino + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(datos)
        os.replace(tmp, destino)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return os.path.abspath(destino), hashlib.sha256(datos).hexdigest()


def lanzar(encargo: Encargo, cfg: Config, proyecto: Proyecto, registro: dict[str, dict[str, Any]],
           ahora: float) -> ResultadoEnvio:
    """Lanza UN encargo por el puente. Escribe el registro LANZANDO antes de llamar al canal y lo deja en LANZADO
    o FALLIDO. Un encargo con cualquier registro vivo (LANZANDO, LANZADO, INCIERTO) no se toca."""
    previo = registro.get(encargo.id)
    if previo and previo.get("estado") in (LANZANDO, LANZADO, INCIERTO):
        return ResultadoEnvio(False, f"ya registrado como {previo.get('estado')}: no se relanza")
    lz = encargo.extra.get("lanzar") or {}
    modelo = lz.get("modelo") or param(proyecto, "modelo_por_defecto")
    intentos = _entero((previo or {}).get("intentos"))
    sesion = str((previo or {}).get("uuid") or uuid.uuid4()).lower()  # estable entre reintentos
    base = {"uuid": sesion, "intentos": intentos, "pedido": ahora, "lanzado": None, "respuesta": "",
            "modelo": modelo, "cwd": lz.get("cwd"), "ficha": lz.get("ficha")}

    motivo = _rechazo(lz, modelo, proyecto)
    if motivo is None:  # la copia va ANTES del registro LANZANDO; si falla, nada partió
        try:
            copia, sha = copiar_ficha(encargo.id, str(lz["ficha"]), str(lz["cwd"]))
            base.update(ficha_copia=copia, ficha_sha256=sha)
        except OSError as e:
            motivo = f"no se pudo copiar la ficha: {e}"
    if motivo is not None:  # FALLIDO definitivo: intentos por encima del tope para que no se reintente
        definitivo = max(intentos + 1, param(proyecto, "reintentos") + 1)
        registro[encargo.id] = {**base, "estado": FALLIDO, "intentos": definitivo, "respuesta": f"{RECHAZADO}: {motivo}"[:300]}
        try:
            _guardar(cfg, registro)
        except OSError as e:
            return ResultadoEnvio(False, f"{RECHAZADO}: {motivo} (y no pude escribir despachos.json: {e})"[:300])
        return ResultadoEnvio(False, f"{RECHAZADO}: {motivo}"[:300])

    registro[encargo.id] = {**base, "estado": LANZANDO}
    try:
        _guardar(cfg, registro)  # ANTES de llamar al puente: si VIGÍA muere a mitad, queda constancia
    except OSError as e:
        if previo is None:
            registro.pop(encargo.id, None)
        else:
            registro[encargo.id] = previo
        return ResultadoEnvio(False, f"no pude escribir despachos.json, no se lanza: {e}"[:300])

    texto = plantilla(encargo.id, base["ficha_copia"], str(lz["ficha"]), modelo, sesion)
    cwd = str(lz["cwd"])
    try:
        canal = despierta.canal(cfg)
        respuesta = despierta.con_tope(lambda: canal.ask_claude(texto, resume_session_id=None, cwd=cwd, espera_s=5))
    except Exception as e:  # noqa: BLE001 — un canal roto es un envío fallido, no una vuelta rota
        respuesta = f"[Error canal] {type(e).__name__}: {e}"
    r = despierta.resultado_de(respuesta)
    reg = registro[encargo.id]
    reg["respuesta"] = r.detalle
    if r.ok:
        reg["estado"], reg["lanzado"] = LANZADO, ahora
    elif r.detalle.startswith("[Error canal] sin respuesta"):
        # El envío pudo haber llegado: reintentar arriesga un segundo agente. Se deja INCIERTO para que lo mire G.
        reg["estado"] = INCIERTO
    else:
        reg["estado"], reg["intentos"] = FALLIDO, intentos + 1
    try:
        _guardar(cfg, registro)
    except OSError as e:  # el LANZANDO queda en disco y converge solo (sesión presente = LANZADO)
        return ResultadoEnvio(r.ok, f"{r.detalle} (no pude actualizar despachos.json: {e})"[:300])
    return r


# --------------------------------------------------------------------------- el paso del lazo

def _linea(proyecto: Proyecto, encargos: list[Encargo], estados: dict[str, EstadoEncargo],
           despachos: dict[str, dict[str, Any]]) -> str:
    mios = {e.id for e in _de(proyecto, encargos)}
    fallidos = sum(1 for i, r in despachos.items() if i in mios and r.get("estado") == FALLIDO)
    inciertos = sum(1 for i, r in despachos.items() if i in mios and r.get("estado") == INCIERTO)
    linea = (f"Despacho: en vuelo {len(en_vuelo(encargos, estados, despachos, proyecto))} de "
             f"{param(proyecto, 'max_en_vuelo')} · en cola {len(en_cola(encargos, estados, despachos, proyecto))} · "
             f"fallidos {fallidos}")
    return linea + (f" · inciertos {inciertos}" if inciertos else "")


def _marcar_cola(v: Any, proyecto: Proyecto, encargos: list[Encargo], estados: dict[str, EstadoEncargo],
                 despachos: dict[str, dict[str, Any]]) -> None:
    """La columna «Próxima acción» de un encargo en cola dice por qué espera."""
    for e in en_cola(encargos, estados, despachos, proyecto):
        actual = v.mem.decisiones.get(e.id)
        if actual is not None and actual.accion is not Accion.NADA:
            continue
        abiertas = cadenas.dependencias_abiertas(e, estados)
        v.mem.decisiones[e.id] = Decision(e.id, Accion.LANZAR, Causa.NINGUNA,
                                          f"espera a {abiertas[0]}" if abiertas else "espera cupo")


def _alertas_del_registro(v: Any, proyecto: Proyecto, encargos: list[Encargo], despachos: dict[str, dict[str, Any]]) -> None:
    """Rechazados, agotados e inciertos avisan a G una vez por episodio; el episodio se cierra si el registro cambia."""
    reintentos = param(proyecto, "reintentos")
    for e in _de(proyecto, encargos):
        if "lanzar" not in e.extra:
            continue
        reg = despachos.get(e.id) or {}
        estado, agotado = reg.get("estado"), _entero(reg.get("intentos")) > reintentos
        rechazado = estado == FALLIDO and str(reg.get("respuesta", "")).startswith(RECHAZADO)
        casos = (("DESPACHO_RECHAZADO", rechazado),
                 ("DESPACHO_FALLIDO", estado == FALLIDO and agotado and not rechazado),
                 ("DESPACHO_INCIERTO", estado == INCIERTO))
        for causa, aplica in casos:
            clave = ("despacho", causa, e.id)
            if not aplica:
                v.fin_episodio(clave)
                continue
            que = {"DESPACHO_RECHAZADO": f"VIGÍA no lanzó el encargo: {reg.get('respuesta')}. Corrige el encargo o la config.",
                   "DESPACHO_FALLIDO": f"Se agotaron los reintentos de lanzamiento ({reg.get('respuesta')}). Revisa el puente; "
                                       f"para reintentar borra su entrada de despachos.json.",
                   "DESPACHO_INCIERTO": "El lanzamiento quedó incierto: revisa a mano si el agente partió; para relanzar "
                                        "borra su entrada de despachos.json."}[causa]
            v.alertar(proyecto.nombre, e.id, causa, que, episodio=clave)


def _proyecto(v: Any, proyecto: Proyecto, encargos: list[Encargo], estados: dict[str, EstadoEncargo],
              despachos: dict[str, dict[str, Any]], actuar: bool) -> None:
    cfg, ahora = v.cfg, v.ahora
    real = actuar and activo(proyecto)
    if real:
        antes = {i: dict(r) for i, r in despachos.items() if r.get("estado") == LANZANDO}
        for id_ in resolver_pendientes(despachos, estados, ahora, proyecto.nombre + ":"):
            v.anotar("despacho", encargo=id_, estado=INCIERTO, texto=f"INCIERTO {id_}")
        if any(despachos[i].get("estado") != r.get("estado") for i, r in antes.items()):
            try:
                _guardar(cfg, despachos)
            except OSError as e:
                v.problema(f"no pude escribir despachos.json: {e}")
    motivo = compuerta(encargos, estados, despachos, proyecto, ahora)
    clave_pausa = ("despacho-en-pausa", proyecto.nombre)
    if motivo:
        v.alertar(proyecto.nombre, f"{proyecto.nombre}:despacho", "DESPACHO_EN_PAUSA",
                  f"No se lanza nada por ahora ({motivo}). Inicia sesión del agente o espera la renovación del cupo.",
                  episodio=clave_pausa)
    else:
        v.fin_episodio(clave_pausa)
    for e in elegir(encargos, estados, despachos, proyecto, ahora):
        if not real:  # observar o interruptor apagado: solo se dice qué se haría, una vez por encargo
            clave = ("lanzaria", e.id)
            if clave not in v.mem.episodios:
                v.mem.episodios.add(clave)
                v.anotar("lanzaria", encargo=e.id, texto=f"LANZARIA {e.id}")
            continue
        r = lanzar(e, cfg, proyecto, despachos, ahora)
        v.anotar("despacho", encargo=e.id, accion=Accion.LANZAR.value, ok=r.ok, respuesta=r.detalle,
                 texto=f"LANZAR {e.id}")
    _alertas_del_registro(v, proyecto, encargos, despachos)
    _marcar_cola(v, proyecto, encargos, estados, despachos)


def paso(v: Any, encargos: list[Encargo], estados: dict[str, EstadoEncargo]) -> dict[str, str]:
    """Se llama una vez por vuelta, DESPUÉS de procesar los encargos. Devuelve la línea `Despacho:` por proyecto
    (solo los que tienen bloque `despacho`). En observar solo anota lo que lanzaría y no escribe despachos.json."""
    cfg, lineas = v.cfg, {}
    proyectos = [p for p in cfg.proyectos.values() if tiene_bloque(p)]
    if not proyectos:
        return lineas
    if not F5_ACTIVO:
        return {p.nombre: "Despacho (F5): RETIRADO · no lanza nada; lo reemplaza el despachador único (bloque despacho_unico)"
                for p in proyectos}
    despachos, problema = almacen.cargar_despachos(cfg.carpeta_estado)
    clave = ("despacho-ilegible",)
    if despachos is None:  # jamás se confunde con «cola vacía»: no se lanza nada y se avisa
        v.problema(problema or "despachos.json ilegible")
        v.alertar("*", almacen.DESPACHOS, "DESPACHO_ILEGIBLE",
                  f"{problema}. No se lanza nada hasta que lo corrijas (o lo borres si estás seguro de que nada partió).",
                  episodio=clave)
        return {p.nombre: "Despacho: ilegible (despachos.json) · no se lanza nada" for p in proyectos}
    v.fin_episodio(clave)
    actuar = cfg.modo == "actuar"
    for p in proyectos:
        try:
            _proyecto(v, p, encargos, estados, despachos, actuar)
        except Exception as e:  # noqa: BLE001 — un proyecto roto no detiene a los demás
            v.problema(f"despacho del proyecto {p.nombre}: {type(e).__name__}: {e}", proyecto=p.nombre)
        lineas[p.nombre] = _linea(p, encargos, estados, despachos)
    return lineas
