"""El lazo de VIGÍA (CONTRATO.md §8): ocho pasos por vuelta, sin modelos de IA, sin tocar nada ajeno.

Las piezas de otras fichas se llaman como atributos de módulo (`vivo.clasificar`, `cabal.revisar`, ...) para que
puedan reemplazarse en pruebas.
"""
from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from . import almacen, cabal, cadenas, config as config_mod, despacha, despacho_unico, despierta, escudo, registro, salidas, vivo
from .contrato import (Accion, Cabal, Causa, Config, Decision, Encargo, EstadoEncargo, Proyecto, Senal, Vida)
from .fuentes import despacho_carpetas

AUSENTE_MAX_S = 24 * 3600
TIPOS_DESPACHADOR = ("cola-despachador", despacho_carpetas.TIPO)  # fuentes con latido de despachador que se vigila
MAX_HILOS_CABAL = 4
# Comprobaciones que pueden tardar (procesos o git): van al grupo de hilos y no detienen la vuelta.
COMPROBACIONES_LENTAS = ("comando", "zona")
ACCIONES_QUE_ACTUAN = (Accion.DESPERTAR, Accion.RECLAMAR_FALTANTE, Accion.PEDIR_REAPERTURA,
                       Accion.ALERTAR, Accion.ESCALAR)
QUE_HACER = {
    Causa.LOGIN: "Inicia sesión del agente; VIGÍA no puede hacerlo.",
    Causa.CUPO: "El agente agotó su cupo: espera a que se renueve o cambia de cuenta.",
    Causa.ESPERA_PERMISO: "El agente espera un permiso: apruébalo o niégalo.",
    Causa.SIN_SENAL: "Sin señal de avance: revisa al agente.",
    Causa.DESCONOCIDA: "Causa no clasificada: revisa al agente.",
    Causa.TURNO_CERRADO_SIN_ENTREGA: "Despierta al agente a mano o cierra el encargo.",
    Causa.TURNO_ABIERTO_MUDO: "El agente quedó con el turno abierto y sin escribir: revísalo a mano (puede estar pegado en un comando) o cierra el encargo.",
    Causa.ENTREGA_INCOMPLETA: "Pide lo que falta a mano o cierra el encargo.",
    Causa.PROCESO_MUERTO: "El proceso murió: reábrelo a mano o cierra el encargo.",
}


@dataclass
class Memoria:
    """Lo que VIGÍA recuerda entre vueltas dentro de un mismo proceso."""
    cfg: Config | None = None                       # última config buena
    estados: dict[str, EstadoEncargo] | None = None  # None = aún no se lee estado.json
    tareas: dict[str, Future] = field(default_factory=dict)       # CABAL en curso, por encargo
    episodios: set[tuple] = field(default_factory=set)            # alertas de la propia vuelta ya avisadas
    avisadas: set[tuple] = field(default_factory=set)             # (encargo, acción, causa) ya escritas (observar)
    decisiones: dict[str, Decision] = field(default_factory=dict)
    registradas: dict[str, tuple] = field(default_factory=dict)   # última decisión anotada en observar, por encargo
    pool: ThreadPoolExecutor | None = None
    despachador: Any = None                          # despacho_unico.Gestor (hilo del despachador único), si hay bloque `despachador`
    escudo: Any = None                               # escudo.Gestor (hilo del escudo de host), si hay bloque `escudo`
    despachar: bool = True                           # False en corridas puntuales (--una-vez / --proyecto): no se levanta el hilo

    def hilos(self) -> ThreadPoolExecutor:
        if self.pool is None:
            self.pool = ThreadPoolExecutor(max_workers=MAX_HILOS_CABAL, thread_name_prefix="cabal")
        return self.pool

    def cerrar(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None
        if self.despachador is not None:       # detiene el hilo del despachador SIN matar a los agentes (siguen y se adoptan)
            self.despachador.parar()
            self.despachador = None
        if self.escudo is not None:
            self.escudo.parar()
            self.escudo = None


@dataclass
class ResumenVuelta:
    ahora: float
    modo: str
    encargos: int = 0
    por_vida: dict[str, int] = field(default_factory=dict)
    decisiones: list[Decision] = field(default_factory=list)
    alertas: int = 0
    problemas: list[str] = field(default_factory=list)
    duracion_s: float = 0.0


class _Vuelta:
    """Estado de una sola vuelta: junta bitácora y problemas para escribirlos una vez."""

    def __init__(self, cfg: Config, mem: Memoria, ahora: float, resumen: ResumenVuelta):
        self.cfg, self.mem, self.ahora, self.resumen = cfg, mem, ahora, resumen
        self.carpeta = cfg.carpeta_estado
        self.registros: list[dict[str, Any]] = []

    def anotar(self, tipo: str, **datos: Any) -> None:
        self.registros.append({"tipo": tipo, **datos})

    def problema(self, texto: str, **datos: Any) -> None:
        self.resumen.problemas.append(texto)
        self.anotar("problema", texto=texto, **datos)

    def alertar(self, proyecto: str, encargo: str, causa: str, que_hacer: str, episodio: tuple | None = None) -> None:
        """Escribe en ALERTAS.md; con `episodio` solo la primera vez hasta que `fin_episodio` lo limpie."""
        if episodio is not None:
            if episodio in self.mem.episodios:
                return
            self.mem.episodios.add(episodio)
        try:
            almacen.alertar(self.carpeta, self.ahora, proyecto, encargo, causa, que_hacer)
            self.resumen.alertas += 1
        except OSError as e:
            self.problema(f"no pude escribir ALERTAS.md: {e}")
        self.anotar("alerta", proyecto=proyecto, encargo=encargo, causa=causa, que_hacer=que_hacer)

    def cerrar(self, proyecto: str, encargo: str, causa: str, motivo: str) -> None:
        """Línea de cierre en ALERTAS.md (RESUELTA): la causa de una alerta ya escrita desapareció."""
        try:
            almacen.cerrar_alerta(self.carpeta, self.ahora, proyecto, encargo, causa, motivo)
        except OSError as e:
            self.problema(f"no pude escribir ALERTAS.md: {e}")
        self.anotar("alerta-cerrada", proyecto=proyecto, encargo=encargo, causa=causa, motivo=motivo)

    def fin_episodio(self, episodio: tuple, motivo: str = "la causa desapareció") -> None:
        """Cierra el episodio; si había una alerta escrita, deja la línea de cierre."""
        if episodio in self.mem.episodios:
            self.mem.episodios.discard(episodio)
            self.cerrar(*_describir_episodio(episodio), motivo)


# --------------------------------------------------------------------------- piezas auxiliares

EPISODIOS_DE_PROYECTO = ("fuente", "avisos-fuente", "despachador")


def _describir_episodio(ep: tuple) -> tuple[str, str, str]:
    """(proyecto, encargo, causa) con que `alertar` escribió la línea de este episodio."""
    tipo = ep[0] if ep else "?"
    nombre = str(ep[1]) if len(ep) > 1 else "*"
    if tipo == "fuente":
        return nombre, (f"{nombre}:{ep[3]}" if len(ep) > 3 else str(ep[-1])), "FUENTE_CON_ERROR"
    if tipo == "avisos-fuente":
        return nombre, f"{nombre}:{ep[3] if len(ep) > 3 else '?'}", "FUENTE_CON_AVISOS"
    if tipo == "despachador":
        return nombre, f"{nombre}:despachador", "DESPACHADOR_DETENIDO"
    if tipo == "despachador-unico":
        return "*", "despachador-unico", "DESPACHADOR_DETENIDO"
    if tipo == "escudo-host":
        return "*", "escudo-host", str(ep[2] if len(ep) > 2 else "ESCUDO_DETENIDO")
    return nombre, ":".join(str(x) for x in ep), str(tipo).upper()


def _escala_por_vejez(d: Decision) -> bool:
    return d.accion is Accion.ESCALAR and despierta.es_encargo_viejo(d.motivo)

def _proyecto_de(cfg: Config, nombre: str) -> Proyecto:
    p = cfg.proyectos.get(nombre)
    if p is not None:
        return p
    # Proyecto no declarado (p. ej. sin-proyecto): todos los interruptores en falso y sin alertas de buzón.
    return Proyecto(nombre, "", (), {}, (), {}, {k: False for k in config_mod.INTERRUPTORES})


def _juntar(destino: dict[str, str], lineas: dict[str, str]) -> None:
    """Suma líneas de despacho por proyecto (un proyecto puede tener varias: bucle, despachador único...)."""
    for proyecto, texto in lineas.items():
        destino[proyecto] = "\n".join((destino[proyecto], texto)) if proyecto in destino else texto


def _proyecto_de_id(id_: str) -> tuple[str, str]:
    partes = id_.split(":", 2)
    return partes[0], (partes[1] if len(partes) > 1 else "")


def _pausa(proyecto: Proyecto) -> str | None:
    for ruta in proyecto.pausas:
        if os.path.exists(ruta):
            return f"pausa: existe {ruta}"
    return None


def _norm(ruta: str) -> str:
    return os.path.normcase(os.path.normpath(ruta))


def _entrega_cambio(encargo: Encargo, estado: EstadoEncargo) -> bool:
    if estado.revisado_en is None:
        return False
    for e in encargo.entregables:
        try:
            if os.path.getmtime(e.ruta) > estado.revisado_en:
                return True
        except OSError:
            continue
    return False


def _es_lenta(encargo: Encargo, proyecto: Proyecto) -> bool:
    return any(proyecto.comprobaciones.get(n, {}).get("tipo") in COMPROBACIONES_LENTAS
               for n in encargo.comprobaciones)


def _revisar_y_evaluar(encargo: Encargo, proyecto: Proyecto, ahora: float):
    return cabal.evaluar(cabal.revisar(encargo, proyecto, ahora))


def _aplicar_cabal(estado: EstadoEncargo, resultado: tuple, lanzado: float) -> None:
    estado.cabal, estado.faltante = resultado[0], tuple(resultado[1])
    estado.revisado_en = lanzado


# --------------------------------------------------------------------------- pasos

def _pedir_encargos(v: _Vuelta, filtro: str | None) -> tuple[list[Encargo], set[tuple[str, str]]]:
    """Paso 2. Devuelve los encargos y el conjunto (proyecto, fuente) consultados SIN error."""
    cfg, encargos, ok = v.cfg, [], set()
    nombres = [n for n in cfg.proyectos if filtro in (None, n)]
    for nombre in nombres:
        proyecto = cfg.proyectos[nombre]
        for i, definicion in enumerate(proyecto.fuentes):
            tipo = definicion.get("tipo", "?")
            clave = ("fuente", nombre, i, tipo)
            try:
                fuente = registro.FUENTES.get(tipo)
                if fuente is None:
                    raise LookupError(f"fuente '{tipo}' no registrada")
                nuevos = list(fuente.encargos(proyecto, definicion, cfg))
            except Exception as e:  # noqa: BLE001 — una fuente rota nunca detiene la vuelta
                v.problema(f"fuente {tipo} del proyecto {nombre}: {type(e).__name__}: {e}", proyecto=nombre)
                v.alertar(nombre, f"{nombre}:{tipo}", "FUENTE_CON_ERROR",
                          f"La fuente {tipo} falló ({type(e).__name__}: {e}); se conservan los estados anteriores.",
                          episodio=clave)
                continue
            v.fin_episodio(clave)
            ok.add((nombre, tipo))
            encargos += nuevos
            # Integración (coordinador, 10-nov): una fuente puede saltarse entradas ilegibles y dejarlas en
            # `ultimos_problemas`; se informan y se alertan una vez por episodio, sin detener la vuelta.
            avisos = [str(a) for a in (getattr(fuente, "ultimos_problemas", None) or [])]
            clave_avisos = ("avisos-fuente", nombre, i, tipo)
            if avisos:
                for a in avisos:
                    v.problema(f"fuente {tipo} del proyecto {nombre}: {a}", proyecto=nombre)
                v.alertar(nombre, f"{nombre}:{tipo}", "FUENTE_CON_AVISOS",
                          f"La fuente {tipo} se saltó {len(avisos)} entrada(s) ilegible(s): " + "; ".join(avisos)[:300],
                          episodio=clave_avisos)
            else:
                v.fin_episodio(clave_avisos)
    astras = cfg.astras
    if astras.get("estado") and "astras" in registro.FUENTES:
        clave = ("fuente", "*", "astras")
        try:
            # Integración (coordinador, 10-nov): la fuente astras es global y se pide UNA vez con proyecto=None.
            nuevos = list(registro.FUENTES["astras"].encargos(None, astras, cfg))
        except Exception as e:  # noqa: BLE001
            v.problema(f"fuente astras: {type(e).__name__}: {e}")
            v.alertar("*", "astras", "FUENTE_CON_ERROR",
                      f"La fuente astras falló ({type(e).__name__}: {e}); se conservan los estados anteriores.",
                      episodio=clave)
        else:
            v.fin_episodio(clave)
            visibles = [e for e in nuevos if filtro in (None, e.proyecto)]
            encargos += visibles
            alcance = set(cfg.proyectos) | set(astras.get("proyecto_por_chat", {}).values()) \
                | {astras.get("proyecto_por_defecto", "sin-proyecto")} | {e.proyecto for e in nuevos}
            ok |= {(p, "astras") for p in alcance if filtro in (None, p)}
    return encargos, ok


def _observar(v: _Vuelta, encargo: Encargo) -> Senal:
    adaptador = registro.ADAPTADORES.get(encargo.agente.plataforma)
    if adaptador is None:
        return Senal(vivo=None, ultima_actividad=None, silencio_informa=False, evidencia="sin adaptador")
    try:
        return adaptador.observar(encargo, v.cfg)
    except Exception as e:  # noqa: BLE001
        v.problema(f"adaptador {encargo.agente.plataforma} falló en {encargo.id}: {type(e).__name__}: {e}",
                   encargo=encargo.id)
        return Senal(vivo=None, ultima_actividad=None, silencio_informa=False,
                     evidencia=f"adaptador falló: {type(e).__name__}: {e}")


def _procesar(v: _Vuelta, encargo: Encargo, estado: EstadoEncargo, nuevo: bool, proyecto: Proyecto,
              en_pausa: bool, estados: dict[str, EstadoEncargo]) -> None:
    ahora = v.ahora
    senal = _observar(v, encargo)
    estado.ultima_actividad = senal.ultima_actividad if senal.ultima_actividad is not None else estado.ultima_actividad
    # Los avisos son por toda la vida del encargo (RESOLUCIONES, coordinador): que el agente conteste no se los
    # devuelve, porque el propio aviso de VIGÍA cuenta como actividad y el lazo no terminaría nunca.
    entregado = vivo.entregado(encargo)
    deps = cadenas.dependencias_abiertas(encargo, estados)
    nueva_vida, motivo = vivo.clasificar(encargo, senal, ahora, entregado, deps)
    if nueva_vida != estado.vida or nuevo:
        v.anotar("vida", encargo=encargo.id, de=None if nuevo else estado.vida.value, a=nueva_vida.value,
                 motivo=motivo, evidencia=senal.evidencia)
        if nueva_vida != estado.vida:
            estado.desde = ahora
        estado.vida = nueva_vida
    estado.evidencia = f"{motivo} | {senal.evidencia}" if senal.evidencia else motivo
    _cabal(v, encargo, estado, proyecto)
    causa = despierta.diagnosticar(encargo, estado, senal)
    estado.causa = causa
    decision = despierta.decidir(encargo, estado, causa, ahora, proyecto, v.cfg, en_pausa)
    v.mem.decisiones[encargo.id] = decision
    if decision.accion is Accion.NADA and decision.causa is Causa.NINGUNA and v.mem.avisadas:
        # Causa resuelta: se cierra la alerta (línea RESUELTA) y, si vuelve, se avisa de nuevo.
        resueltas = sorted(k for k in v.mem.avisadas if k[0] == encargo.id)
        v.mem.avisadas = {k for k in v.mem.avisadas if k[0] != encargo.id}
        for k in resueltas:
            v.cerrar(encargo.proyecto, encargo.id, k[2], "la causa desapareció")
    _ejecutar(v, encargo, estado, proyecto, decision)


def _cabal(v: _Vuelta, encargo: Encargo, estado: EstadoEncargo, proyecto: Proyecto) -> None:
    """Paso 5. Aplica lo que llegó y lanza lo que corresponda; las lentas nunca bloquean la vuelta."""
    tarea = v.mem.tareas.get(encargo.id)
    if tarea is not None:
        if not tarea.done():
            return  # en curso: no se relanza
        del v.mem.tareas[encargo.id]
        _aplicar_resultado_cabal(v, encargo, estado, tarea)
    if estado.vida is not Vida.ENTREGADO:
        return
    if not (estado.cabal is Cabal.SIN_REVISAR or _entrega_cambio(encargo, estado)):
        return
    if _es_lenta(encargo, proyecto):
        fut = v.mem.hilos().submit(_con_lanzado, v.ahora, _revisar_y_evaluar, encargo, proyecto, v.ahora)
        v.mem.tareas[encargo.id] = fut
        v.anotar("cabal-lanzado", encargo=encargo.id)
        return
    fut = Future()
    try:
        fut.set_result((v.ahora, _revisar_y_evaluar(encargo, proyecto, v.ahora)))
    except Exception as e:  # noqa: BLE001
        fut.set_exception(e)
    _aplicar_resultado_cabal(v, encargo, estado, fut)


def _con_lanzado(lanzado: float, fn: Callable, *args: Any) -> tuple[float, Any]:
    return lanzado, fn(*args)


def _aplicar_resultado_cabal(v: _Vuelta, encargo: Encargo, estado: EstadoEncargo, fut: Future) -> None:
    try:
        lanzado, resultado = fut.result()
    except Exception as e:  # noqa: BLE001
        estado.cabal, estado.faltante, estado.revisado_en = Cabal.NO_MEDIDO, (), v.ahora
        v.problema(f"CABAL falló en {encargo.id}: {type(e).__name__}: {e}", encargo=encargo.id)
        return
    _aplicar_cabal(estado, resultado, lanzado)
    v.anotar("cabal", encargo=encargo.id, cabal=estado.cabal.value, faltante=list(estado.faltante))


def _ejecutar(v: _Vuelta, encargo: Encargo, estado: EstadoEncargo, proyecto: Proyecto, d: Decision) -> None:
    if d.accion is Accion.NADA:
        v.mem.registradas.pop(encargo.id, None)
        return
    v.resumen.decisiones.append(d)
    reg = {"encargo": encargo.id, "accion": d.accion.value, "causa": d.causa.value, "motivo": d.motivo,
           "mensaje": d.mensaje, "evidencia": estado.evidencia}
    if v.cfg.modo != "actuar":
        # Observar: se decide y se registra; no se toca a nadie. Las alertas sí llegan a G (ALERTAS.md).
        if d.accion in (Accion.ALERTAR, Accion.ESCALAR) and not _escala_por_vejez(d):
            clave = (encargo.id, d.accion.value, d.causa.value)
            if clave not in v.mem.avisadas:
                v.mem.avisadas.add(clave)
                v.alertar(encargo.proyecto, encargo.id, d.causa.value,
                          despierta._texto_alerta(d.causa, d.motivo, d.accion is Accion.ESCALAR))
        # En observar la misma decisión se repite en cada vuelta: se anota solo cuando cambia (la bitácora no rota).
        clave = (d.accion.value, d.causa.value, d.motivo, d.mensaje)
        if v.mem.registradas.get(encargo.id) != clave:
            v.mem.registradas[encargo.id] = clave
            v.anotar("decision", ejecutada=False, **reg)
        return
    if d.accion in (Accion.ALERTAR, Accion.ESCALAR) and not _escala_por_vejez(d):
        clave = (encargo.id, d.accion.value, d.causa.value)
        if clave in v.mem.avisadas:
            # Ya se le avisó a G (en observar, o antes de un reinicio): no se repite la línea, solo se recuerda.
            if d.accion is Accion.ESCALAR:
                estado.escalado = True
            else:
                estado.alertado_por = d.causa.value
            return
        v.mem.avisadas.add(clave)
    try:
        r = despierta.ejecutar(d, encargo, estado, proyecto, v.cfg, v.ahora)
        v.anotar("decision", ejecutada=True, ok=r.ok, respuesta=r.detalle, **reg)
    except Exception as e:  # noqa: BLE001
        v.problema(f"ejecutar falló en {encargo.id}: {type(e).__name__}: {e}", encargo=encargo.id)
        v.anotar("decision", ejecutada=False, error=f"{type(e).__name__}: {e}", **reg)


def _despachadores(v: _Vuelta, encargos: list[Encargo], estados: dict[str, EstadoEncargo]) -> None:
    """Paso 7: latido viejo con entradas sin pausa y sin entregar = despachador detenido (una vez por episodio)."""
    for nombre, proyecto in v.cfg.proyectos.items():
        for definicion in proyecto.fuentes:
            if definicion.get("tipo") not in TIPOS_DESPACHADOR or not definicion.get("latido"):
                continue
            latido = definicion["latido"]
            clave = ("despachador", nombre, _norm(latido))
            abiertas = [e for e in encargos if e.proyecto == nombre and e.fuente in TIPOS_DESPACHADOR
                        and not e.pausado and e.id in estados and estados[e.id].vida is not Vida.ENTREGADO
                        and (not e.extra.get("latido") or _norm(str(e.extra["latido"])) == _norm(latido))
                        # Revisión 11-nov: de un encargo ya escalado o demasiado viejo nadie espera nada del despachador.
                        and not estados[e.id].escalado
                        and not despierta._demasiado_viejo(e, estados[e.id], v.ahora, v.cfg)]
            try:
                edad = v.ahora - os.path.getmtime(latido)
                detalle = f"latido de hace {salidas.hace(edad)}"
            except OSError:
                edad, detalle = float("inf"), "el archivo de latido no existe"
            if abiertas and edad > v.cfg.latido_despachador_max_s:
                v.alertar(nombre, f"{nombre}:despachador", "DESPACHADOR_DETENIDO",
                          f"Despachador detenido ({detalle}) con {len(abiertas)} encargo(s) sin entregar: "
                          f"reinícialo.", episodio=clave)
            else:
                v.fin_episodio(clave)


def _cerrar_huerfanas(v: _Vuelta, estados: dict[str, EstadoEncargo]) -> None:
    """Alertas cuya causa ya no puede volver: el proyecto salió de la config o el encargo fue descartado. Se cierran
    (línea RESUELTA) y se purgan de `avisadas.json`. Solo en vueltas sin filtro de proyecto."""
    for ep in sorted(v.mem.episodios, key=repr):
        if len(ep) > 1 and ep[0] in EPISODIOS_DE_PROYECTO and ep[1] != "*" and ep[1] not in v.cfg.proyectos:
            v.fin_episodio(ep, "el proyecto ya no existe en la config")
    for k in sorted(v.mem.avisadas, key=repr):
        if k[0] not in estados:
            v.mem.avisadas.discard(k)
            v.cerrar(_proyecto_de_id(k[0])[0], k[0], k[2], "el encargo ya no existe")


# --------------------------------------------------------------------------- vuelta y lazo

def _cargar_avisadas(carpeta: str, mem: Memoria) -> None:
    """Alertas ya escritas: se recuerdan entre arranques para no repetirlas en ALERTAS.md (coordinador)."""
    try:
        with open(os.path.join(carpeta, "avisadas.json"), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(d, dict):
        return
    for nombre, destino in (("avisadas", mem.avisadas), ("episodios", mem.episodios)):
        for x in d.get(nombre) or []:
            if isinstance(x, list):
                destino.add(tuple(x))


def _guardar_avisadas(carpeta: str, mem: Memoria) -> None:
    try:
        texto = json.dumps({"avisadas": sorted(list(k) for k in mem.avisadas),
                            "episodios": [list(k) for k in mem.episodios]}, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        raise OSError(f"avisadas no serializable: {e}") from e
    almacen.escribir_atomico(os.path.join(carpeta, "avisadas.json"), texto + "\n")


def una_vuelta(cfg: Config, memoria: Memoria, ahora: float, proyecto: str | None = None) -> ResumenVuelta:
    inicio = time.perf_counter()
    resumen = ResumenVuelta(ahora=ahora, modo=cfg.modo)
    v = _Vuelta(cfg, memoria, ahora, resumen)
    registro.cargar_todo()
    try:
        os.makedirs(cfg.carpeta_estado, exist_ok=True)
        if memoria.estados is None:  # primera vuelta de este proceso: retoma contadores del disco
            memoria.estados, problema = almacen.cargar_estados(cfg.carpeta_estado)
            _cargar_avisadas(cfg.carpeta_estado, memoria)
            if problema:
                v.problema(problema)
                v.alertar("*", "estado.json", "ESTADO_ILEGIBLE",
                          "estado.json no se pudo leer; se arrancó vacío (copia en estado.json.corrupto).")
        estados = memoria.estados

        encargos_nuevos, consultadas = _pedir_encargos(v, proyecto)
        vistos: dict[str, Encargo] = {}
        for e in encargos_nuevos:
            if e.id in vistos:
                v.problema(f"id de encargo repetido, se ignora el segundo: {e.id}", encargo=e.id)
                continue
            vistos[e.id] = e

        # Paso 3: ausentes. Solo los de fuentes que respondieron bien en esta vuelta.
        for id_, est in list(estados.items()):
            if id_ in vistos:
                est.ausente_desde = None
                continue
            proy, fuente = _proyecto_de_id(id_)
            if (proy, fuente) not in consultadas:
                continue
            if est.ausente_desde is None:
                est.ausente_desde = ahora
                v.anotar("ausente", encargo=id_)
            elif ahora - est.ausente_desde >= AUSENTE_MAX_S:
                del estados[id_]
                memoria.decisiones.pop(id_, None)
                memoria.tareas.pop(id_, None)
                v.anotar("descartado", encargo=id_)

        # Pasos 4-6, encargo por encargo.
        pausas = {n: _pausa(p) for n, p in cfg.proyectos.items()}
        efectivos: list[Encargo] = []
        for id_, e in vistos.items():
            try:
                proy = _proyecto_de(cfg, e.proyecto)
                motivo_pausa = pausas.get(e.proyecto)
                if motivo_pausa and not e.pausado:
                    e = dataclasses.replace(e, pausado=True, motivo_pausa=motivo_pausa)
                efectivos.append(e)
                nuevo = id_ not in estados
                est = estados.setdefault(id_, EstadoEncargo(id=id_, desde=ahora))
                _procesar(v, e, est, nuevo, proy, motivo_pausa is not None, estados)
            except Exception as ex:  # noqa: BLE001 — un encargo roto no detiene a los demás
                v.problema(f"encargo {id_}: {type(ex).__name__}: {ex}", encargo=id_)
                if id_ in estados:
                    estados[id_].evidencia = f"falló la vuelta: {type(ex).__name__}: {ex}"
        _despachadores(v, efectivos, estados)
        if proyecto is None:
            _cerrar_huerfanas(v, estados)
        # Despacho: el hilo del despachador único (fusión 11-nov). F5 (`despacha.py`) está retirada: `paso` solo informa que
        # lo está. Una excepción aquí se anota y la vuelta sigue.
        lineas_despacho: dict[str, str] = {}
        for nombre_paso, paso in (("despacho_unico.paso", despacho_unico.paso), ("despacha.paso", despacha.paso)):
            try:
                _juntar(lineas_despacho, paso(v, efectivos, estados) or {})
            except Exception as ex:  # noqa: BLE001
                v.problema(f"{nombre_paso}: {type(ex).__name__}: {ex}")
        # Bucle de despacho de flujo-venta (solo se vigila): su latido y sus carpetas, en la cabecera del proyecto.
        try:
            _juntar(lineas_despacho, despacho_carpetas.lineas_estado(cfg, efectivos, ahora))
        except Exception as ex:  # noqa: BLE001 — la cabecera del bucle nunca aborta la vuelta (revisión 11-nov, hallazgo 7)
            v.problema(f"despacho_carpetas.lineas_estado: {type(ex).__name__}: {ex}")

        linea_escudo = ""
        try:
            linea_escudo = escudo.paso(v) or ""
        except Exception as ex:  # noqa: BLE001 — nada del escudo puede botar a VIGÍA
            v.problema(f"escudo.paso: {type(ex).__name__}: {ex}")

        resumen.encargos = len(efectivos)
        for e in efectivos:
            k = estados[e.id].vida.value if e.id in estados else "?"
            resumen.por_vida[k] = resumen.por_vida.get(k, 0) + 1

        # Paso 8: salidas. Cada una se intenta aunque otra falle.
        filas = [salidas.Fila(e.proyecto, e, estados[e.id], memoria.decisiones.get(e.id))
                 for e in efectivos if e.id in estados]
        proys_md = tuple(n for n in cfg.proyectos if proyecto in (None, n))

        def _escribir_md() -> None:
            salidas.escribir_estado_md(cfg.carpeta_estado, filas, cfg.modo, ahora, proys_md, lineas_despacho)
            if linea_escudo:
                ruta_md = os.path.join(cfg.carpeta_estado, "ESTADO.md")
                with open(ruta_md, encoding="utf-8") as f_md:
                    txt_md = f_md.read()
                if "\n## " in txt_md:
                    txt_md = txt_md.replace("\n## ", f"\n{linea_escudo}\n\n## ", 1)
                else:
                    txt_md = txt_md.rstrip("\n") + f"\n\n{linea_escudo}\n"
                almacen.escribir_atomico(ruta_md, txt_md)

        for nombre, accion in (
            ("estado.json", lambda: almacen.guardar_estados(cfg.carpeta_estado, estados, cfg.modo, ahora)),
            ("ESTADO.md", _escribir_md),
            ("avisadas.json", lambda: _guardar_avisadas(cfg.carpeta_estado, memoria)),
            ("latido", lambda: almacen.latido(cfg.carpeta_estado, ahora)),
        ):
            try:
                accion()
            except OSError as ex:
                resumen.problemas.append(f"no pude escribir {nombre}: {ex}")
                v.anotar("problema", texto=f"no pude escribir {nombre}: {ex}")
    finally:
        try:
            almacen.bitacora(cfg.carpeta_estado, v.registros, ahora)
        except OSError as ex:
            resumen.problemas.append(f"no pude escribir la bitácora: {ex}")
        resumen.duracion_s = time.perf_counter() - inicio
    return resumen


def lazo(ruta_config: str, modo: str | None = None, una_vez: bool = False, proyecto: str | None = None,
         reloj: Callable[[], float] = time.time, dormir: Callable[[float], None] | None = None,
         parar: threading.Event | None = None) -> int:
    """Códigos de salida: 0 normal, 2 sin config usable, 3 ya hay otra instancia."""
    parar = parar or threading.Event()
    dormir = dormir or parar.wait
    mem = Memoria()
    mem.despachar = not (una_vez or proyecto)   # una corrida puntual no levanta el hilo del despachador (moriría con el proceso)
    try:
        mem.cfg, _ = config_mod.cargar_o_anterior(ruta_config, None)
    except ValueError as e:
        print(f"VIGÍA: {e}")
        return 2
    candado = almacen.Candado(mem.cfg.carpeta_estado)
    if not candado.tomar():
        print(f"VIGÍA: ya hay otra instancia ({candado.ruta})")
        return 3
    ultimo_problema: str | None = None
    try:
        while not parar.is_set():
            ahora = reloj()
            cfg, problema = config_mod.cargar_o_anterior(ruta_config, mem.cfg)
            mem.cfg = cfg
            if problema and problema != ultimo_problema:
                try:
                    almacen.alertar(cfg.carpeta_estado, ahora, "*", "config", "CONFIG_ILEGIBLE",
                                    f"config ilegible, sigo con la anterior: {problema}")
                except OSError:
                    pass
            ultimo_problema = problema
            if modo:
                cfg = dataclasses.replace(cfg, modo=modo)
            try:
                una_vuelta(cfg, mem, ahora, proyecto)
            except Exception as e:  # noqa: BLE001 — la vuelta nunca mata al lazo
                print(f"VIGÍA: la vuelta falló: {type(e).__name__}: {e}")
            if una_vez:
                break
            dormir(cfg.intervalo_s)
    except KeyboardInterrupt:
        pass
    finally:
        mem.cerrar()
        candado.soltar()
    return 0
