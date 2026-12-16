"""Gestor del hilo `escudo-host` vigilado desde la vuelta de VIGÍA (CONTRATO.md §16, F7)."""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from datetime import datetime
from typing import Any, Callable

from .. import almacen
from ..contrato import Config
from . import profunda, reglas, sonda
from .reglas import GB, QUE_HACER_ESCUDO, Foto, Hallazgo

REINTENTO_ARRANQUE_S = 30
PARADA_ESPERA_S = 5.0
ARCHIVO_ESTADO = "escudo.json"
ARCHIVO_FORENSE = "escudo-forense.jsonl"
ARCHIVO_LATIDO = "escudo-latido.txt"
ID_EPISODIO_DETENIDO = ("escudo-host", "*", "ESCUDO_DETENIDO")
ID_EPISODIO_SONDA = ("escudo-host", "*", "ESCUDO_SIN_SONDA")


def cargar_estado_escudo(carpeta: str) -> dict[str, Any]:
    ruta = os.path.join(carpeta, ARCHIVO_ESTADO)
    if not os.path.exists(ruta):
        return {"ultimo_record_id": None, "alertas": {}, "muertes_recientes": []}
    try:
        with open(ruta, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return {"ultimo_record_id": None, "alertas": {}, "muertes_recientes": []}
        return {
            "ultimo_record_id": d.get("ultimo_record_id"),
            "alertas": dict(d.get("alertas") or {}),
            "muertes_recientes": [float(x) for x in (d.get("muertes_recientes") or [])],
        }
    except (OSError, ValueError, TypeError):
        return {"ultimo_record_id": None, "alertas": {}, "muertes_recientes": []}


def guardar_estado_escudo(carpeta: str, estado: dict[str, Any]) -> None:
    os.makedirs(carpeta, exist_ok=True)
    doc = {
        "ultimo_record_id": estado.get("ultimo_record_id"),
        "alertas": estado.get("alertas") or {},
        "muertes_recientes": list(estado.get("muertes_recientes") or []),
    }
    almacen.escribir_atomico(os.path.join(carpeta, ARCHIVO_ESTADO), json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def escribir_forense(carpeta: str, entradas: list[dict[str, Any]]) -> None:
    if not entradas:
        return
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, ARCHIVO_FORENSE)
    lineas = "".join(json.dumps(e, ensure_ascii=False, default=str) + "\n" for e in entradas)
    with open(ruta, "a", encoding="utf-8", newline="\n") as f:
        f.write(lineas)


def escribir_latido_escudo(carpeta: str, ahora: float, foto: Foto | None, n_hallazgos: int) -> None:
    os.makedirs(carpeta, exist_ok=True)
    hora = datetime.fromtimestamp(ahora).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    if foto is not None:
        commit_gb = round(foto.commit_usado / GB)
        ram_gb = round(foto.ram_total / GB)
        n_procs = len(foto.procs)
        texto = f"{hora} · commit {commit_gb}/{ram_gb} GB · {n_procs} procesos · {n_hallazgos} hallazgos\n"
    else:
        texto = f"{hora} · sin foto · {n_hallazgos} hallazgos\n"
    almacen.escribir_atomico(os.path.join(carpeta, ARCHIVO_LATIDO), texto)


def formatear_linea_estado(cfg_escudo: dict[str, Any], ultima_foto: Foto | None, n_hallazgos: int) -> str:
    enc = "encendido" if cfg_escudo.get("encendido", False) else "apagado"
    if ultima_foto is not None:
        hhmm = datetime.fromtimestamp(ultima_foto.ahora).astimezone().strftime("%H:%M")
        commit_gb = round(ultima_foto.commit_usado / GB)
        ram_gb = max(1, round(ultima_foto.ram_total / GB))
    else:
        hhmm = "--:--"
        commit_gb = 0
        ram_gb = 128
    inter = cfg_escudo.get("interruptores") or {}
    activos = [k for k in reglas.INTERRUPTORES_ESCUDO if inter.get(k)]
    inter_txt = ", ".join(activos) if activos else "todos apagados"
    return f"Escudo: {enc} · foto {hhmm} · commit {commit_gb}/{ram_gb} GB · {n_hallazgos} hallazgos · interruptores: {inter_txt}"


def _registro_forense(ahora: float, h: Hallazgo, ejecutada: bool, resultado: str) -> dict[str, Any]:
    p = h.proc
    return {
        "ts": ahora,
        "tipo": h.codigo,
        "pid": p.pid if p else None,
        "nombre": p.nombre if p else None,
        "cmdline": reglas.ocultar_secretos(p.cmdline) if p else "",
        "cwd": p.cwd if p else "",
        "exe": p.exe if p else "",
        "privado_gb": round(p.privado / GB, 3) if p else None,
        "padres": list(h.padres),
        "edad_s": round(ahora - p.creado, 1) if p else None,
        "accion": h.accion,
        "ejecutada": ejecutada,
        "resultado": resultado,
        "motivo": h.motivo,
    }


class Gestor:
    """Administra el hilo `escudo-host` y su cola hacia la vuelta de VIGÍA."""

    def __init__(
        self,
        reloj: Callable[[], float] = time.time,
        tomar_foto_fn: Callable[..., Foto] | None = None,
        matar_arbol_fn: Callable[..., sonda.ResultadoMatar] | None = None,
        profunda_leer_fn: Callable[..., dict[str, Any]] | None = None,
        profunda_aplicar_fn: Callable[..., dict[str, Any]] | None = None,
        pid_propio: int | None = None,
    ):
        self.reloj = reloj
        self.tomar_foto_fn = tomar_foto_fn or sonda.tomar_foto
        self.matar_arbol_fn = matar_arbol_fn or sonda.matar_arbol
        self.profunda_leer_fn = profunda_leer_fn or profunda.leer
        self.profunda_aplicar_fn = profunda_aplicar_fn or profunda.aplicar
        self.pid_propio = os.getpid() if pid_propio is None else pid_propio

        self.cfg_escudo: dict[str, Any] = {}
        self.carpeta_estado: str = ""
        self.hilo: threading.Thread | None = None
        self._parar_ev = threading.Event()
        self._cola: queue.Queue[dict[str, Any]] = queue.Queue()
        self.error: str | None = None
        self.ciclo_limpio: bool = False
        self._proximo_arranque: float = 0.0
        self._sin_sonda_avisado: bool = False

        self.foto_anterior: Foto | None = None
        self.ultima_foto: Foto | None = None
        self.ultimos_hallazgos: int = 0
        self._proxima_profunda: float = 0.0
        self._estado_cargado: bool = False
        self.estado_disco: dict[str, Any] = {"ultimo_record_id": None, "alertas": {}, "muertes_recientes": []}

    def vivo(self) -> bool:
        return self.hilo is not None and self.hilo.is_alive()

    def _asegurar_estado(self) -> None:
        if not self._estado_cargado and self.carpeta_estado:
            self.estado_disco = cargar_estado_escudo(self.carpeta_estado)
            self._estado_cargado = True

    def encolar_bitacora(self, tipo: str, **datos: Any) -> None:
        self._cola.put({"clase": "bitacora", "tipo": tipo, "datos": datos})

    def encolar_alerta(
        self,
        causa: str,
        que_hacer: str,
        encargo: str = "escudo-host",
        episodio: tuple | None = None,
    ) -> None:
        self._cola.put(
            {
                "clase": "alerta",
                "proyecto": "*",
                "encargo": encargo,
                "causa": causa,
                "que_hacer": que_hacer,
                "episodio": episodio,
            }
        )

    def encolar_problema(self, texto: str) -> None:
        self._cola.put({"clase": "problema", "texto": texto})

    def vaciar_cola(self, v: Any) -> None:
        """Vuelca todos los registros encolados por el hilo hacia `v.anotar`, `v.alertar` y `v.problema`."""
        while True:
            try:
                item = self._cola.get_nowait()
            except queue.Empty:
                break
            clase = item.get("clase")
            if clase == "bitacora":
                v.anotar(item["tipo"], **item.get("datos", {}))
            elif clase == "alerta":
                v.alertar(
                    item.get("proyecto", "*"),
                    item.get("encargo", "escudo-host"),
                    item["causa"],
                    item["que_hacer"],
                    episodio=item.get("episodio"),
                )
            elif clase == "problema":
                v.problema(item["texto"])

    def _procesar_hallazgos_rapidos(self, hallazgos: list[Hallazgo], foto: Foto, ahora: float) -> list[dict[str, Any]]:
        c = self.cfg_escudo
        inter = c.get("interruptores") or {}
        ventana = float(c.get("fugas", {}).get("tope_ventana_s", 600))
        muertes: list[float] = [
            float(t) for t in self.estado_disco.get("muertes_recientes", []) if 0 <= ahora - float(t) <= ventana
        ]
        self.estado_disco["muertes_recientes"] = muertes
        forenses: list[dict[str, Any]] = []
        frenado_avisado = False

        for h in hallazgos:
            if h.accion == "MATAR" and h.proc is not None:
                sw = h.interruptor or ("matar_fugas" if h.codigo == "FUGA_MEMORIA" else "matar_zombis")
                if not inter.get(sw, False):
                    res_txt = f"habría matado {h.proc.nombre} (pid {h.proc.pid}): interruptor {sw} apagado"
                    forenses.append(_registro_forense(ahora, h, False, res_txt))
                    self.encolar_bitacora(
                        "escudo",
                        codigo=h.codigo,
                        accion=h.accion,
                        pid=h.proc.pid,
                        nombre=h.proc.nombre,
                        motivo=h.motivo,
                        ejecutada=False,
                        resultado=res_txt,
                    )
                    self.encolar_alerta(h.codigo, h.que_hacer)
                    continue

                if reglas.freno(muertes, c, ahora):
                    res_txt = f"frenado: tope de {c['fugas']['tope_muertes']} muertes en {int(ventana)} s alcanzado"
                    forenses.append(_registro_forense(ahora, h, False, res_txt))
                    self.encolar_bitacora(
                        "escudo",
                        codigo="ESCUDO_FRENADO",
                        accion=h.accion,
                        pid=h.proc.pid,
                        nombre=h.proc.nombre,
                        motivo=h.motivo,
                        ejecutada=False,
                        resultado=res_txt,
                    )
                    if not frenado_avisado:
                        frenado_avisado = True
                        self.encolar_alerta("ESCUDO_FRENADO", QUE_HACER_ESCUDO["ESCUDO_FRENADO"])
                    continue

                res_matar = self.matar_arbol_fn(
                    h.proc.pid,
                    h.proc.creado,
                    lambda p: reglas.protegido(p, foto, c, self.pid_propio),
                    h.proc.nombre,
                )
                if res_matar.ok:
                    muertes.append(ahora)
                    self.estado_disco["muertes_recientes"] = muertes
                forenses.append(_registro_forense(ahora, h, res_matar.ok, res_matar.motivo))
                self.encolar_bitacora(
                    "escudo",
                    codigo=h.codigo,
                    accion=h.accion,
                    pid=h.proc.pid,
                    nombre=h.proc.nombre,
                    motivo=h.motivo,
                    ejecutada=res_matar.ok,
                    resultado=res_matar.motivo,
                )
                self.encolar_alerta(h.codigo, h.que_hacer)
            else:
                forenses.append(_registro_forense(ahora, h, False, "alerta"))
                self.encolar_bitacora(
                    "escudo",
                    codigo=h.codigo,
                    accion=h.accion,
                    pid=h.proc.pid if h.proc else None,
                    nombre=h.proc.nombre if h.proc else None,
                    motivo=h.motivo,
                    ejecutada=False,
                    resultado="alerta",
                )
                self.encolar_alerta(h.codigo, h.que_hacer)

        return forenses

    def _procesar_hallazgos_profundos(self, hallazgos: list[Hallazgo], ahora: float) -> list[dict[str, Any]]:
        c = self.cfg_escudo
        forenses: list[dict[str, Any]] = []
        for h in hallazgos:
            if h.accion in ("REAPLICAR", "DESHABILITAR"):
                res_ap = self.profunda_aplicar_fn(h, c)
                ejecutada = bool(res_ap.get("ejecutada", False))
                detalle = str(res_ap.get("detalle") or "")
                forenses.append(_registro_forense(ahora, h, ejecutada, detalle))
                self.encolar_bitacora(
                    "escudo",
                    codigo=h.codigo,
                    accion=h.accion,
                    motivo=h.motivo,
                    ejecutada=ejecutada,
                    ok=bool(res_ap.get("ok", True)),
                    resultado=detalle,
                )
                self.encolar_alerta(h.codigo, h.que_hacer)
                alerta_perm: Hallazgo | None = res_ap.get("alerta_permiso")
                if alerta_perm is not None:
                    forenses.append(_registro_forense(ahora, alerta_perm, False, "sin permiso"))
                    self.encolar_bitacora(
                        "escudo",
                        codigo=alerta_perm.codigo,
                        accion="ALERTAR",
                        motivo=alerta_perm.motivo,
                        ejecutada=False,
                        resultado="sin permiso",
                    )
                    self.encolar_alerta(alerta_perm.codigo, alerta_perm.que_hacer)
            else:
                forenses.append(_registro_forense(ahora, h, False, "alerta"))
                self.encolar_bitacora(
                    "escudo",
                    codigo=h.codigo,
                    accion=h.accion,
                    motivo=h.motivo,
                    ejecutada=False,
                    resultado="alerta",
                )
                self.encolar_alerta(h.codigo, h.que_hacer)
        return forenses

    def ejecutar_ciclo(self, ahora: float | None = None, forzar_profunda: bool = False) -> int:
        """Ejecuta un ciclo de guardia rápida (y profunda si corresponde). Devuelve cantidad de hallazgos."""
        self._asegurar_estado()
        ts = self.reloj() if ahora is None else ahora
        c = self.cfg_escudo
        forenses: list[dict[str, Any]] = []
        hallazgos_totales = 0

        # 1) Guardia rápida
        foto: Foto | None = None
        if not self._sin_sonda_avisado:
            try:
                foto = self.tomar_foto_fn(c)
            except sonda.SondaNoDisponible as e:
                self._sin_sonda_avisado = True
                self.encolar_bitacora("escudo", codigo="ESCUDO_SIN_SONDA", accion="ALERTAR", motivo=str(e), ejecutada=False)
                self.encolar_alerta("ESCUDO_SIN_SONDA", QUE_HACER_ESCUDO["ESCUDO_SIN_SONDA"], episodio=ID_EPISODIO_SONDA)

        if foto is not None:
            h_rapidos: list[Hallazgo] = []
            h_rapidos.extend(reglas.fugas(foto, self.foto_anterior, c, self.pid_propio))
            h_rapidos.extend(reglas.zombis(foto, self.foto_anterior, c, self.pid_propio))
            h_rapidos.extend(reglas.mcp_huerfanos(foto))
            self.foto_anterior = foto
            self.ultima_foto = foto
            hallazgos_totales += len(h_rapidos)
            forenses.extend(self._procesar_hallazgos_rapidos(h_rapidos, foto, ts))

        # 2) Guardia profunda (al arrancar y cada profunda_s)
        if forzar_profunda or ts >= self._proxima_profunda:
            profunda_s = float(c.get("profunda_s", 1800))
            self._proxima_profunda = ts + profunda_s
            datos_prof = self.profunda_leer_fn(self.estado_disco, c)
            h_prof = profunda.evaluar(datos_prof, self.estado_disco, c, ts)
            hallazgos_totales += len(h_prof)
            forenses.extend(self._procesar_hallazgos_profundos(h_prof, ts))

        self.ultimos_hallazgos = hallazgos_totales
        if self.carpeta_estado:
            if forenses:
                escribir_forense(self.carpeta_estado, forenses)
            guardar_estado_escudo(self.carpeta_estado, self.estado_disco)
            escribir_latido_escudo(self.carpeta_estado, ts, self.ultima_foto, hallazgos_totales)

        self.ciclo_limpio = True
        return hallazgos_totales

    def _correr_hilo(self) -> None:
        try:
            while not self._parar_ev.is_set():
                self.ejecutar_ciclo()
                espera = float(self.cfg_escudo.get("rapida_s", 90))
                self._parar_ev.wait(max(0.05, espera))
        except BaseException as e:  # noqa: BLE001 — nunca propaga fuera del hilo
            self.ciclo_limpio = False
            self.error = f"{type(e).__name__}: {e}"
            self.encolar_problema(f"escudo-host: {self.error}")

    def aplicar(self, cfg: Config, ahora: float) -> None:
        if not cfg.escudo or not cfg.escudo.get("encendido", False):
            self.parar()
            self.cfg_escudo = dict(cfg.escudo) if cfg.escudo else {}
            self.carpeta_estado = cfg.carpeta_estado
            return

        self.cfg_escudo = reglas._cfg_efectiva(cfg.escudo)
        self.carpeta_estado = cfg.carpeta_estado
        if self.vivo():
            return
        if self.hilo is not None:
            self.hilo = None
        if ahora < self._proximo_arranque:
            return
        self._proximo_arranque = ahora + REINTENTO_ARRANQUE_S
        self.error = None
        self.ciclo_limpio = False
        self._parar_ev.clear()
        self.hilo = threading.Thread(target=self._correr_hilo, name="escudo-host", daemon=True)
        self.hilo.start()

    def parar(self, espera_s: float = PARADA_ESPERA_S) -> None:
        hilo = self.hilo
        self._parar_ev.set()
        if hilo is not None and hilo.is_alive():
            hilo.join(espera_s)
        if hilo is None or not hilo.is_alive():
            self.hilo = None


def paso(v: Any) -> str:
    """Se llama UNA vez por vuelta desde `una_vuelta`.
    Asegura o detiene el hilo según `cfg.escudo`, vacía su cola hacia `v` y devuelve la línea de `ESTADO.md`."""
    cfg: Config = v.cfg
    mem = v.mem
    g: Gestor | None = getattr(mem, "escudo", None)

    if not cfg.escudo:
        if g is not None:
            g.vaciar_cola(v)
            g.parar()
            mem.escudo = None
        v.fin_episodio(ID_EPISODIO_DETENIDO)
        return ""

    cfg_esc = reglas._cfg_efectiva(cfg.escudo)
    if not mem.despachar:
        # Corrida puntual (--una-vez o --proyecto): no se levanta el hilo.
        if g is not None:
            g.vaciar_cola(v)
            g.parar()
        return formatear_linea_estado(cfg_esc, g.ultima_foto if g else None, g.ultimos_hallazgos if g else 0)

    if not cfg_esc.get("encendido", False):
        if g is not None:
            g.vaciar_cola(v)
            g.parar()
        v.fin_episodio(ID_EPISODIO_DETENIDO)
        return formatear_linea_estado(cfg_esc, g.ultima_foto if g else None, g.ultimos_hallazgos if g else 0)

    if g is None:
        g = Gestor()
        mem.escudo = g

    g.aplicar(cfg, v.ahora)
    # Dar un breve respiro en el primer arranque para que el hilo complete su primer ciclo si es instantáneo en pruebas
    if g.vivo() and not g.ciclo_limpio and g.error is None:
        for _ in range(10):
            if g.ciclo_limpio or g.error is not None or not g.vivo():
                break
            time.sleep(0.01)

    g.vaciar_cola(v)

    if g.vivo() and g.error is None:
        if g.ciclo_limpio:
            v.fin_episodio(ID_EPISODIO_DETENIDO)
    else:
        motivo = g.error or "el hilo terminó"
        v.alertar(
            "*",
            "escudo-host",
            "ESCUDO_DETENIDO",
            f"El hilo del escudo de host se detuvo ({motivo}); VIGÍA lo reintenta cada {REINTENTO_ARRANQUE_S} s.",
            episodio=ID_EPISODIO_DETENIDO,
        )

    return formatear_linea_estado(cfg_esc, g.ultima_foto, g.ultimos_hallazgos)
