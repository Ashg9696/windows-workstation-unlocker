"""El despachador único dentro de VIGÍA (fusión del 11-nov-2026). Reemplaza a la función DESPACHA (F5, `despacha.py`).

Un solo dueño por dato:
  * el DESPACHADOR es dueño del estado de despacho de cada encargo (qué corre, qué espera, reintentos, timeout, cupo, pid);
  * VIGÍA es dueña de la vigilancia y del despertar: ve cada encargo que el despachador lanza por su carpeta de encargos
    (`encargos\\<proyecto>\\<id>.json`, formato de siempre) y lo marca «entregado» con la función única de
    `criterio_entrega.py` (el despachador la importa de este mismo archivo).

Dónde vive el código: el paquete `despachador` NO se copia aquí; se importa de la carpeta `despachador.codigo` de
`proyectos.json` (hoy `D:\\Workspace\\wt\\despachador-unico`). Esa carpeta es la ÚNICA copia viva del código y trae sus propias pruebas.

Cómo corre: un hilo del proceso de VIGÍA ejecuta `Despachador.correr()` (su propio ritmo de segundos, no el lazo de 60 s, así
que un lanzamiento lento no deja ciega a VIGÍA). Los agentes se lanzan DESACOPLADOS (el despachador los crea a través de un
ejecutor huérfano): reiniciar VIGÍA no los mata y al volver el despachador los adopta sin relanzarlos.

APAGADO POR DEFECTO: ningún proyecto despacha mientras `proyectos.<p>.despacho_unico.encendido` no sea `true`. El interruptor es
estricto por construcción: el despachador de aquí fuerza `pausado` en todo proyecto que la configuración de VIGÍA no tenga
encendido (también en uno que nadie declaró), y en modo `observar` no se enciende ninguno. El `proyecto.json` que lee el
despachador lo ESCRIBE VIGÍA a partir de `proyectos.json` (única fuente: no se edita a mano).
"""
from __future__ import annotations

import importlib.util
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .contrato import Config, Encargo, EstadoEncargo, Proyecto

REINTENTO_ARRANQUE_S = 30      # tras morir o no poder arrancar el hilo, no se reintenta antes de esto
PARADA_ESPERA_S = 10.0         # cuánto se espera a que el hilo cierre limpio al detenerlo
CRITERIO_VIGIA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "criterio_entrega.py")
ID_EPISODIO = ("despachador-unico", "*")

_paquetes: dict[str, Any] = {}
_clases: dict[int, type] = {}
_candado_carga = threading.Lock()


# --------------------------------------------------------------------------- el paquete (una sola copia viva)

def cargar_paquete(codigo: str | None) -> Any:
    """Importa `despachador` desde `<codigo>\\despachador` sin tocar `sys.path` (la carpeta trae también un `pruebas` que
    taparía al de VIGÍA). Sin `codigo`, usa el que ya esté importable. Lanza ImportError con el motivo."""
    with _candado_carga:
        if not codigo:
            import despachador  # type: ignore[import-not-found]
            return despachador
        raiz = os.path.join(os.path.abspath(codigo), "despachador")
        init = os.path.join(raiz, "__init__.py")
        if not os.path.isfile(init):
            raise ImportError(f"no existe el paquete del despachador en {raiz}")
        previo = _paquetes.get(raiz)
        if previo is not None:
            return previo
        existente = sys.modules.get("despachador")
        if existente is not None and os.path.normcase(os.path.dirname(getattr(existente, "__file__", "") or "")) == os.path.normcase(raiz):
            _paquetes[raiz] = existente
            return existente
        spec = importlib.util.spec_from_file_location("despachador", init, submodule_search_locations=[raiz])
        if spec is None or spec.loader is None:
            raise ImportError(f"no se pudo preparar la importación de {init}")
        modulo = importlib.util.module_from_spec(spec)
        sys.modules["despachador"] = modulo
        try:
            spec.loader.exec_module(modulo)
        except BaseException:
            sys.modules.pop("despachador", None)
            for n in [n for n in sys.modules if n.startswith("despachador.")]:
                sys.modules.pop(n, None)
            raise
        _paquetes[raiz] = modulo
        return modulo


def _clase(paquete: Any) -> type:
    """`Despachador` de VIGÍA: el del paquete con la política de VIGÍA por encima (fail-closed por proyecto)."""
    clave = id(paquete)
    if clave in _clases:
        return _clases[clave]
    util = paquete.util

    class DespachadorVigia(paquete.Despachador):
        def __init__(self, base: str, gestor: "Gestor", **kw: Any):
            self.gestor = gestor           # antes de super().__init__: nada puede preguntar por la política sin ella
            super().__init__(base, **kw)

        def _leer_configs(self) -> None:
            self._sincronizar()
            super()._leer_configs()

        def _sincronizar(self) -> None:
            """Deja en `proyectos/<p>/proyecto.json` lo que dice la config de VIGÍA (escribe solo si cambió)."""
            for p, deseado in self.gestor.politica.declarados.items():
                ruta = os.path.join(self.alm.dir_proyecto(p), "proyecto.json")
                actual, _ = util.leer_json(ruta)
                if actual != deseado:
                    self.alm.asegurar_proyecto(p)
                    util.escribir_json(ruta, deseado, bool(self.cfg.get("fsync", True)))

        def cfgp(self, proyecto: str) -> dict[str, Any]:
            c = super().cfgp(proyecto)
            if proyecto in self.gestor.politica.habilitados:
                return c
            return {**c, "pausado": True}   # no encendido por VIGÍA (o sin declarar): jamás se lanza nada

    _clases[clave] = DespachadorVigia
    return DespachadorVigia


# --------------------------------------------------------------------------- política derivada de proyectos.json

@dataclass(frozen=True)
class Politica:
    declarados: dict[str, dict[str, Any]] = field(default_factory=dict)   # proyecto -> proyecto.json derivado
    habilitados: frozenset[str] = frozenset()                             # los que de verdad pueden lanzar
    avisos: tuple[str, ...] = ()


def _carpeta_vigia(p: Proyecto) -> str | None:
    """Carpeta de encargos de VIGÍA de este proyecto (donde el despachador deja cada encargo para que VIGÍA lo vea)."""
    for d in p.fuentes:
        if d.get("tipo") == "carpeta-encargos" and d.get("carpeta"):
            return str(d["carpeta"])
    return None


def derivar(cfg: Config) -> Politica:
    declarados: dict[str, dict[str, Any]] = {}
    habilitados: set[str] = set()
    avisos: list[str] = []
    for nombre, p in cfg.proyectos.items():
        bloque = p.despacho_unico
        if not bloque:
            continue
        carpeta = _carpeta_vigia(p)
        quiere = bool(bloque.get("encendido", False))
        if quiere and cfg.modo != "actuar":
            avisos.append(f"{nombre}: encendido pero VIGÍA está en modo {cfg.modo}; no se despacha")
            quiere = False
        if quiere and carpeta is None:
            avisos.append(f"{nombre}: encendido pero el proyecto no tiene fuente carpeta-encargos; VIGÍA no vería sus encargos")
            quiere = False
        if quiere:
            habilitados.add(nombre)
        derivado = {k: v for k, v in bloque.items() if k != "encendido"}
        derivado["pausado"] = not quiere
        derivado["vigia"] = {"carpeta": carpeta, "despertar": False, "despertar_max": 3}
        declarados[nombre] = derivado
    return Politica(declarados, frozenset(habilitados), tuple(avisos))


# --------------------------------------------------------------------------- el hilo

class Gestor:
    """Arranca, vigila y detiene el hilo del despachador. Lo llama la vuelta de VIGÍA (una vez por vuelta)."""

    def __init__(self, lanzadores: dict[str, Any] | None = None, reloj: Callable[[], float] = time.time):
        self.lanzadores = lanzadores
        self.reloj = reloj
        self.politica = Politica()
        self.spec: dict[str, Any] = {}
        self.hilo: threading.Thread | None = None
        self.error: str | None = None          # por qué no arrancó o por qué murió el último hilo
        self.motivo_fin: str | None = None     # cómo terminó `correr` la última vez ('detener', 'errores', ...)
        self.arrancado_en: float = 0.0
        self._proximo: float = 0.0
        self._paquete: Any = None
        self._pedida_parada = False
        self.avisados: set[str] = set()        # avisos de política ya anotados (no se repiten cada vuelta)

    # ---- consulta
    def vivo(self) -> bool:
        return self.hilo is not None and self.hilo.is_alive()

    def latido_edad_s(self) -> float | None:
        base = self.spec.get("base")
        try:
            return self.reloj() - os.path.getmtime(os.path.join(base, "latido.txt")) if base else None
        except OSError:
            return None

    # ---- ciclo de vida
    def aplicar(self, cfg: Config, ahora: float) -> None:
        """Pone la política de `cfg` y, si hay bloque `despachador`, asegura el hilo. Sin bloque, lo detiene."""
        if not cfg.despachador:
            self.politica = Politica()
            self.parar()
            self.spec = {}
            return
        nueva = derivar(cfg)
        cambio = nueva != self.politica or cfg.despachador != self.spec
        self.politica, self.spec = nueva, dict(cfg.despachador)
        if self.vivo():
            if cambio:
                self._despertar()
            return
        if self.hilo is not None:
            self.hilo = None                    # murió solo: `error`/`motivo_fin` ya dicen por qué
        if ahora < self._proximo:
            return
        self._proximo = ahora + REINTENTO_ARRANQUE_S
        self._arrancar()

    def _despertar(self) -> None:
        try:
            self._paquete.almacen.Almacen(self.spec["base"]).despertar()
        except Exception:  # noqa: BLE001 — a lo sumo reacciona en la próxima pasada de su reloj
            pass

    def _arrancar(self) -> None:
        try:
            self._paquete = cargar_paquete(self.spec.get("codigo"))
            self._paquete.criterio.cargar(CRITERIO_VIGIA)    # «entregado» = la función única de VIGÍA, siempre su archivo vivo
            clase = _clase(self._paquete)
            os.makedirs(self.spec["base"], exist_ok=True)
        except BaseException as e:  # noqa: BLE001 — un paquete roto no tumba a VIGÍA
            self.error = f"no pude cargar el despachador: {type(e).__name__}: {e}"
            return
        self.error = self.motivo_fin = None
        self._pedida_parada = False
        self.arrancado_en = self.reloj()
        self.hilo = threading.Thread(target=self._correr, args=(clase, self.spec["base"]), name="despachador-unico", daemon=True)
        self.hilo.start()

    def _correr(self, clase: type, base: str) -> None:
        try:
            kw = {"lanzadores": self.lanzadores} if self.lanzadores is not None else {}
            self.motivo_fin = clase(base, self, **kw).correr()
        except BaseException as e:  # noqa: BLE001 — el hilo nunca propaga: lo ve VIGÍA y lo cuenta
            self.error = f"{type(e).__name__}: {e}"

    def parar(self, espera_s: float = PARADA_ESPERA_S) -> None:
        """Detiene el hilo SIN matar a los agentes (siguen vivos y se adoptan al volver)."""
        hilo = self.hilo
        if hilo is None or not hilo.is_alive():
            self.hilo = None
            return
        self._pedida_parada = True
        try:
            self._paquete.detener(self.spec["base"], matar_hijos=False)
        except Exception as e:  # noqa: BLE001
            self.error = f"no pude pedir la detención: {type(e).__name__}: {e}"
        # El despachador solo mira la señal de detener cuando algo cambia: si `detener.txt` apareció justo antes de que
        # empezara a dormir, no la vería hasta que otro cambio (p. ej. que un agente termine, o su reloj de 15 s) lo
        # despertara. Se le vuelve a tocar el aviso de «despierta» en cada pasada hasta que cierre.
        limite = time.monotonic() + espera_s
        while hilo.is_alive() and time.monotonic() < limite:
            hilo.join(0.3)
            if hilo.is_alive():
                self._despertar()
        if not hilo.is_alive():
            self.hilo = None


# --------------------------------------------------------------------------- el paso de la vuelta de VIGÍA

def _cuenta(nombre: str, encargos: list[Encargo], estados: dict[str, EstadoEncargo]) -> str:
    propios = [e for e in encargos if e.proyecto == nombre and e.extra.get("despachador")]
    if not propios:
        return "sin encargos despachados"
    por_vida: dict[str, int] = {}
    for e in propios:
        est = estados.get(e.id)
        k = est.vida.value if est is not None else "?"
        por_vida[k] = por_vida.get(k, 0) + 1
    return "encargos " + ", ".join(f"{k} {n}" for k, n in sorted(por_vida.items()))


def paso(v: Any, encargos: list[Encargo], estados: dict[str, EstadoEncargo]) -> dict[str, str]:
    """Una vez por vuelta, después de procesar los encargos: asegura el hilo del despachador, avisa si se cae y devuelve la
    línea `Despacho único:` de cada proyecto que tenga el bloque. Sin bloque `despachador` en la config no hace nada."""
    cfg, mem = v.cfg, v.mem
    g: Gestor | None = mem.despachador
    if not mem.despachar:        # corrida puntual (--una-vez, --proyecto): un hilo que muere con el proceso no sirve de nada
        return {}
    if not cfg.despachador:
        if g is not None:
            g.aplicar(cfg, v.ahora)
            mem.despachador = None
        v.fin_episodio(ID_EPISODIO)
        return {}
    if g is None:
        g = mem.despachador = Gestor()
    g.aplicar(cfg, v.ahora)
    g.avisados &= set(g.politica.avisos)
    for aviso in g.politica.avisos:
        if aviso not in g.avisados:
            g.avisados.add(aviso)
            v.problema(f"despacho único: {aviso}")
    if g.vivo():
        edad = g.latido_edad_s()
        colgado = edad is not None and edad > cfg.latido_despachador_max_s and v.ahora - g.arrancado_en > cfg.latido_despachador_max_s
        if colgado:
            v.alertar("*", "despachador-unico", "DESPACHADOR_DETENIDO",
                      f"El hilo del despachador está vivo pero su latido tiene {int(edad)} s: revísalo.", episodio=ID_EPISODIO)
        else:
            v.fin_episodio(ID_EPISODIO)
    else:
        porque = g.error or (f"terminó solo ({g.motivo_fin})" if g.motivo_fin else "no arrancó")
        v.alertar("*", "despachador-unico", "DESPACHADOR_DETENIDO",
                  f"El hilo del despachador no corre ({porque}); VIGÍA lo reintenta cada {REINTENTO_ARRANQUE_S} s. "
                  f"Los agentes ya lanzados siguen vivos y se adoptan al volver.", episodio=ID_EPISODIO)
    lineas: dict[str, str] = {}
    edad = g.latido_edad_s()
    hilo = ("hilo vivo" + (f", latido de hace {int(edad)} s" if edad is not None else "")) if g.vivo() else "HILO DETENIDO"
    for nombre, p in cfg.proyectos.items():
        if p.despacho_unico:
            enc = "ENCENDIDO" if nombre in g.politica.habilitados else "apagado"
            lineas[nombre] = f"Despacho único: {enc} · {hilo} · {_cuenta(nombre, encargos, estados)}"
    return lineas
