"""Función DESPIERTA (CONTRATO.md §7): diagnostica por qué un encargo no avanza, decide qué hacer y, en modo
actuar, lo hace. Sin modelos de IA. Todo envío a un agente pasa por `canal(cfg)`, que las pruebas reemplazan."""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
import threading
from typing import Any, Callable

from . import alertas, almacen, desacoplar, registro, vivo
from .contrato import (Accion, Cabal, Causa, Config, Decision, Encargo, EstadoEncargo, Proyecto, ResultadoEnvio,
                       Senal, Vida)

CAUSAS_ALERTA = (Causa.LOGIN, Causa.CUPO, Causa.ESPERA_PERMISO, Causa.SIN_SENAL, Causa.DESCONOCIDA)
CAUSAS_DESPERTAR = (Causa.TURNO_CERRADO_SIN_ENTREGA, Causa.ENTREGA_INCOMPLETA, Causa.TURNO_ABIERTO_MUDO)
VIDAS_SIN_CAUSA = (Vida.TRABAJANDO, Vida.PENDIENTE, Vida.PAUSADO, Vida.NO_MEDIDO)
POR = "VIGIA"
TOPE_ENVIO_S = 60  # un envío por el puente que tarda más no detiene la vuelta

_modulos: dict[str, Any] = {}


# --------------------------------------------------------------------------- canal (único punto de salida)

def canal(cfg: Config) -> Any:
    """El servidor del puente, importado de forma perezosa desde `cfg.ruta_puente` (como hace
    supervisor_local.py). Expone ask_astra, ask_claude, ask_grok, ask_antigravity y buzon_coordinador.
    Las pruebas reemplazan esta función; jamás se llama al puente real desde ellas."""
    ruta = cfg.ruta_puente
    if not ruta or not os.path.isdir(ruta):
        raise RuntimeError(f"ruta_puente inexistente: {ruta!r}")
    modulo = _modulos.get(ruta)
    if modulo is None:
        if ruta not in sys.path:
            sys.path.insert(0, ruta)
        modulo = importlib.import_module("servidor_mcp_gpt")
        _modulos[ruta] = modulo
    try:
        desacoplar.instalar()  # los agentes que lance el puente no cuelgan del proceso de VIGÍA (hallazgo 1, 11-nov)
    except Exception:  # noqa: BLE001 — sin desacople se lanza como siempre; el canal nunca falla por esto
        pass
    return modulo


def resultado_de(respuesta: Any) -> ResultadoEnvio:
    """Interpreta la respuesta literal de una herramienta del puente. Error, vacío o ASTRA_OCUPADA = no enviado."""
    texto = "" if respuesta is None else str(respuesta)
    detalle = texto.strip()[:300]
    if not detalle:
        return ResultadoEnvio(False, "respuesta vacía del canal")
    if detalle.lower().startswith(("[error", "[puente] bloqueado")):
        return ResultadoEnvio(False, detalle)
    try:
        d = json.loads(texto)
    except ValueError:
        return ResultadoEnvio(True, detalle)
    if isinstance(d, dict) and (d.get("estado") in ("ERROR", "ASTRA_OCUPADA") or d.get("error")):
        return ResultadoEnvio(False, detalle)
    return ResultadoEnvio(True, detalle)


def con_tope(fn: Callable[[], Any], segundos: float = TOPE_ENVIO_S) -> Any:
    """Corre `fn` en un hilo y espera a lo más `segundos`; si no termina, devuelve un texto de error (el hilo
    queda de fondo y su resultado se descarta)."""
    caja: list[Any] = []

    def correr() -> None:
        try:
            caja.append(fn())
        except Exception as e:  # noqa: BLE001
            caja.append(f"[Error canal] {type(e).__name__}: {e}")

    hilo = threading.Thread(target=correr, daemon=True, name="vigia-envio")
    hilo.start()
    hilo.join(segundos)
    return caja[0] if caja else f"[Error canal] sin respuesta en {int(segundos)} s"


def fue_ocupada(r: ResultadoEnvio) -> bool:
    return (not r.ok) and "ASTRA_OCUPADA" in r.detalle


# --------------------------------------------------------------------------- diagnosticar

def diagnosticar(encargo: Encargo, estado: EstadoEncargo, senal: Senal) -> Causa:
    if estado.cabal is Cabal.INCOMPLETO:
        return Causa.ENTREGA_INCOMPLETA
    error = vivo.clasificar_error(senal.texto_error)
    if error == "LOGIN":
        return Causa.LOGIN
    if error == "CUPO":
        return Causa.CUPO
    if senal.espera_permiso:
        return Causa.ESPERA_PERMISO
    if estado.vida is Vida.DETENIDO:
        if encargo.agente.plataforma == "cli-despachado":
            return Causa.PROCESO_MUERTO
        if senal.turno_abierto is True:
            return Causa.TURNO_ABIERTO_MUDO
        return Causa.TURNO_CERRADO_SIN_ENTREGA
    if estado.vida in (Vida.CALLADO, Vida.VENCIDO):
        return Causa.SIN_SENAL
    if estado.vida in VIDAS_SIN_CAUSA:
        return Causa.NINGUNA
    if estado.vida is Vida.ENTREGADO and estado.cabal in (Cabal.COMPLETO, Cabal.SIN_REVISAR, Cabal.NO_MEDIDO):
        return Causa.NINGUNA
    return Causa.DESCONOCIDA


# --------------------------------------------------------------------------- decidir

def _nada(encargo: Encargo, causa: Causa, motivo: str) -> Decision:
    return Decision(encargo.id, Accion.NADA, causa, motivo)


def _escalar(encargo: Encargo, causa: Causa, motivo: str) -> Decision:
    return Decision(encargo.id, Accion.ESCALAR, causa, motivo)


def _maximo(encargo: Encargo, cfg: Config) -> int:
    return min(encargo.despertar_max, cfg.despertar_max)


def _espera_s(cfg: Config, n: int) -> int:
    esperas = cfg.despertar_esperas_s
    return esperas[min(n - 1, len(esperas) - 1)] if esperas else 0


def _reintentar_libre(ruta: str) -> bool:
    """True si `_reintentar.json` no existe o está vacío (`""` o `[]`). Ilegible = ocupado: no se pisa."""
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            texto = f.read().strip()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not texto:
        return True
    try:
        return json.loads(texto) == []
    except ValueError:
        return False


def _latido_fresco(extra: dict[str, Any], ahora: float, maximo_s: int) -> tuple[bool, str]:
    ruta = extra.get("latido")
    if not ruta:
        return False, "sin ruta de latido del despachador"
    try:
        edad = ahora - os.path.getmtime(ruta)
    except OSError:
        return False, "el latido del despachador no existe"
    return edad <= maximo_s, f"latido del despachador de hace {int(edad)} s"


PREFIJO_VIEJO = "encargo viejo"


def es_encargo_viejo(motivo: str) -> bool:
    """True si un ESCALAR es solo por antigüedad (`_demasiado_viejo`): no merece una línea por encargo en ALERTAS.md."""
    return str(motivo).startswith(PREFIJO_VIEJO)


def _edad_texto(segundos: float) -> str:
    return f"{int(segundos // 86400)} d" if segundos >= 86400 else f"{int(segundos // 3600)} h"


def _demasiado_viejo(encargo: Encargo, estado: EstadoEncargo, ahora: float, cfg: Config) -> str | None:
    """Tope de antigüedad (RESOLUCIONES, coordinador). Si lo último que se movió en el encargo (inicio, actividad
    del agente, actualización de la fuente o fecha de sus entregables) es más viejo que el tope, VIGÍA no
    despierta, no reclama y no reabre: escala una vez y decide G. Sin ninguna fecha cuenta desde que VIGÍA lo vio."""
    tope = getattr(cfg, "accion_antiguedad_max_s", 0)
    if not tope:
        return None
    # `actualizado` de la fuente solo cuenta si la fuente dice que hubo entrega: en los demás casos puede ser
    # contabilidad del puente (p. ej. marcar SIN_RESPUESTA días después) y no movimiento del agente.
    entrega = encargo.extra.get("actualizado") if encargo.extra.get("entregado_por_fuente") else None
    marcas = [m for m in (encargo.inicio, estado.ultima_actividad, entrega)
              if isinstance(m, (int, float)) and not isinstance(m, bool)]
    for e in encargo.entregables:
        try:
            marcas.append(os.path.getmtime(e.ruta))
        except OSError:
            pass
    edad = ahora - (max(marcas) if marcas else estado.desde)
    if edad <= tope:
        return None
    return f"{PREFIJO_VIEJO}: sin movimiento hace {_edad_texto(edad)} (tope {_edad_texto(tope)}); VIGÍA no lo toca"


def _decidir_despertar(encargo: Encargo, estado: EstadoEncargo, causa: Causa, ahora: float, proyecto: Proyecto,
                       cfg: Config) -> Decision:
    adaptador = registro.ADAPTADORES.get(encargo.agente.plataforma)
    maximo = _maximo(encargo, cfg)
    if not encargo.despertar_permitido:
        return _escalar(encargo, causa, "el encargo no permite despertar al agente")
    if not proyecto.interruptores.get("despertar", False):
        return _escalar(encargo, causa, "el interruptor 'despertar' del proyecto está apagado")
    if adaptador is None or not getattr(adaptador, "puede_despertar", False):
        return _escalar(encargo, causa, f"sin canal fiable para despertar a {encargo.agente.plataforma}")
    if estado.despertares >= maximo:
        return _escalar(encargo, causa, f"tope de {maximo} aviso(s) agotado")
    if (causa is Causa.TURNO_ABIERTO_MUDO and estado.ultimo_despertar is not None
            and estado.ultimo_despertar >= estado.desde):
        # Ya se le avisó dentro de este mismo episodio (no cambió de vida desde entonces): no se insiste,
        # porque reanudar otra vez una sesión que quizá sigue viva abre un segundo proceso sobre ella.
        falta = _espera_s(cfg, 1) - (ahora - estado.ultimo_despertar)
        if falta > 0:
            return _nada(encargo, causa, f"faltan {math.ceil(falta)} s para ver si reaccionó al aviso")
        return _escalar(encargo, causa, "se le avisó una vez en este episodio y sigue mudo")
    n = estado.despertares + 1
    # La espera corre desde lo más reciente entre "entró a este estado" y "último aviso": un agente que volvió a
    # trabajar y se detuvo otra vez no recibe el aviso siguiente de inmediato.
    referencia = estado.desde if estado.ultimo_despertar is None else max(estado.desde, estado.ultimo_despertar)
    falta = _espera_s(cfg, n) - (ahora - referencia)
    if falta > 0:
        return _nada(encargo, causa, f"faltan {math.ceil(falta)} s para el aviso {n}")
    accion = Accion.RECLAMAR_FALTANTE if causa is Causa.ENTREGA_INCOMPLETA else Accion.DESPERTAR
    return Decision(encargo.id, accion, causa, f"aviso {n} de {maximo}: {causa.value}",
                    mensaje(encargo, estado, accion, maximo))


def _decidir_reapertura(encargo: Encargo, estado: EstadoEncargo, causa: Causa, ahora: float, proyecto: Proyecto,
                        cfg: Config) -> Decision:
    x = encargo.extra
    if not proyecto.interruptores.get("reabrir_despacho", False):
        return _escalar(encargo, causa, "el interruptor 'reabrir_despacho' del proyecto está apagado")
    if not (x.get("reintentar") and x.get("frente") and x.get("clase")):
        return _escalar(encargo, causa, "el encargo no trae el canal de reapertura del despachador")
    if estado.reaperturas >= cfg.reaperturas_max:
        return _escalar(encargo, causa, f"tope de {cfg.reaperturas_max} reapertura(s) agotado")
    if estado.ultima_reapertura is not None and ahora - estado.ultima_reapertura < cfg.latido_despachador_max_s:
        return _nada(encargo, causa, "reapertura pedida hace poco: se espera al despachador")
    fresco, detalle = _latido_fresco(x, ahora, cfg.latido_despachador_max_s)
    if not fresco:
        return _nada(encargo, causa, f"el despachador no está vivo ({detalle})")
    if not _reintentar_libre(str(x["reintentar"])):
        return _nada(encargo, causa, "_reintentar.json tiene contenido: no se pisa")
    return Decision(encargo.id, Accion.PEDIR_REAPERTURA, causa,
                    f"reapertura {estado.reaperturas + 1} de {cfg.reaperturas_max}: el proceso murió")


def decidir(encargo: Encargo, estado: EstadoEncargo, causa: Causa, ahora: float,
            proyecto: Proyecto, cfg: Config, en_pausa: bool) -> Decision:
    if causa is Causa.NINGUNA:
        estado.alertado_por, estado.escalado = None, False  # la causa pasó: si vuelve, es un episodio nuevo
        return _nada(encargo, causa, "sin causa que atender")
    if en_pausa or encargo.pausado:
        return _nada(encargo, causa, "pausa")
    if estado.escalado:
        return _nada(encargo, causa, "ya se escaló")
    if causa in CAUSAS_DESPERTAR or causa is Causa.PROCESO_MUERTO:
        viejo = _demasiado_viejo(encargo, estado, ahora, cfg)
        if viejo:
            return _escalar(encargo, causa, viejo)
    if causa in CAUSAS_DESPERTAR:
        return _decidir_despertar(encargo, estado, causa, ahora, proyecto, cfg)
    if causa is Causa.PROCESO_MUERTO:
        return _decidir_reapertura(encargo, estado, causa, ahora, proyecto, cfg)
    if estado.alertado_por == causa.value:
        return _nada(encargo, causa, f"ya se alertó por {causa.value}")
    return Decision(encargo.id, Accion.ALERTAR, causa, f"alerta por {causa.value}")


# --------------------------------------------------------------------------- mensaje

def _cierre(encargo: Encargo) -> str:
    centinelas = list(dict.fromkeys(e.centinela for e in encargo.entregables if e.centinela))
    return " / ".join(centinelas) if centinelas else "tu acuse ENTREGO"


VIGENTE = "Tu orden anterior sigue vigente y este aviso no la reemplaza"


def mensaje(encargo: Encargo, estado: EstadoEncargo, accion: Accion, maximo: int | None = None) -> str:
    """Plantilla fija (§7). `maximo` es el tope efectivo (min del encargo y de la config); sin él, el del encargo.
    Dice que la orden anterior sigue vigente porque el puente antepone a cada mensaje a una Astra la instrucción
    de ignorar los mensajes previos."""
    n = estado.despertares + 1
    tope = encargo.despertar_max if maximo is None else maximo
    if accion is Accion.DESPERTAR:
        return (f"VIGÍA · encargo {encargo.id} · te detuviste sin entregar. {VIGENTE}: continúa desde donde "
                f"quedaste, no reinicies. Cierra con «{_cierre(encargo)}» (aviso {n} de {tope})")
    if accion is Accion.RECLAMAR_FALTANTE:
        return (f"VIGÍA · encargo {encargo.id} · tu entrega está incompleta. Falta: "
                f"{'; '.join(estado.faltante)}. {VIGENTE}: completa solo eso y vuelve a cerrar con "
                f"«{_cierre(encargo)}» (aviso {n} de {tope})")
    return ""


# --------------------------------------------------------------------------- ejecutar

def _texto_alerta(causa: Causa, motivo: str, escalar: bool) -> str:
    from .vigia import QUE_HACER  # perezoso: el lazo importa este módulo
    base = QUE_HACER.get(causa, motivo)
    return f"{base} ({motivo})" if escalar else base


def _ejecutar_envio(d: Decision, encargo: Encargo, estado: EstadoEncargo, cfg: Config, ahora: float) -> ResultadoEnvio:
    adaptador = registro.ADAPTADORES.get(encargo.agente.plataforma)
    texto = d.mensaje or mensaje(encargo, estado, d.accion, _maximo(encargo, cfg))
    if adaptador is None:
        r = ResultadoEnvio(False, f"sin adaptador para {encargo.agente.plataforma}")
    else:
        try:
            r = adaptador.despertar(encargo, texto, cfg)
        except Exception as e:  # noqa: BLE001 — un canal roto es un envío fallido, no una vuelta rota
            r = ResultadoEnvio(False, f"{type(e).__name__}: {e}"[:300])
    if not fue_ocupada(r):  # Astra ocupada: no se envió nada, no cuenta como aviso
        estado.despertares += 1
        estado.ultimo_despertar = ahora
    return r


def _ejecutar_reapertura(encargo: Encargo, estado: EstadoEncargo, ahora: float) -> ResultadoEnvio:
    x = encargo.extra
    ruta = str(x.get("reintentar") or "")
    if not ruta:
        return ResultadoEnvio(False, "sin ruta de _reintentar.json")
    if not _reintentar_libre(ruta):
        return ResultadoEnvio(False, "_reintentar.json tiene contenido: no se pisa")
    pedido = [{"frente": x.get("frente"), "clase": x.get("clase"), "lanzador": x.get("lanzador"), "por": POR}]
    almacen.escribir_atomico(ruta, json.dumps(pedido, ensure_ascii=False, indent=2) + "\n")
    estado.reaperturas += 1
    estado.ultima_reapertura = ahora
    return ResultadoEnvio(True, f"_reintentar.json escrito para {x.get('frente')}|{x.get('clase')}")


def ejecutar(decision: Decision, encargo: Encargo, estado: EstadoEncargo, proyecto: Proyecto,
             cfg: Config, ahora: float) -> ResultadoEnvio:
    """Solo se llama en modo actuar. Actualiza contadores en `estado` (despertares, reaperturas, alertado_por, escalado)."""
    if cfg.modo != "actuar":
        return ResultadoEnvio(False, "modo observar: no se ejecuta")
    accion = decision.accion
    if accion in (Accion.DESPERTAR, Accion.RECLAMAR_FALTANTE):
        return _ejecutar_envio(decision, encargo, estado, cfg, ahora)
    if accion is Accion.PEDIR_REAPERTURA:
        return _ejecutar_reapertura(encargo, estado, ahora)
    if accion in (Accion.ALERTAR, Accion.ESCALAR):
        escalar = accion is Accion.ESCALAR
        if escalar and es_encargo_viejo(decision.motivo):
            # Revisión 11-nov: 14 de 28 líneas de ALERTAS.md eran «encargo viejo». Queda escalado (ESTADO.md y bitácora).
            estado.escalado = True
            return ResultadoEnvio(True, "encargo viejo: escalado sin línea en ALERTAS.md (ver ESTADO.md y la bitácora)")
        r = alertas.avisar(cfg, proyecto, encargo.id, decision.causa.value,
                           _texto_alerta(decision.causa, decision.motivo, escalar), ahora, publicar_buzon=True)
        if r.ok or "ALERTAS.md; buzón falló" in r.detalle:  # la línea quedó escrita: no se repite
            if escalar:
                estado.escalado = True
            else:
                estado.alertado_por = decision.causa.value
        return r
    return ResultadoEnvio(True, "sin acción")
