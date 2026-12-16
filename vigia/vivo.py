"""Función VIVO (CONTRATO.md §4). Sin efectos: solo lee disco. El reloj llega por parámetro."""
from __future__ import annotations

import re

from . import criterio_entrega
from .contrato import Encargo, Entregable, Senal, Vida

# Mismos patrones que _fallas-despacho.ps1:2-15 (LOGIN = AUTH). LOGIN se evalúa primero.
_LOGIN = re.compile(r"Failed to authenticate|OAuth|not logged in|\b401\b|Authentication required", re.I)
_CUPO = re.compile(r"usage limit|rate limit|\b429\b|quota|limit reached", re.I)


def clasificar_error(texto: str | None) -> str | None:
    """'LOGIN', 'CUPO' o None."""
    if not texto:
        return None
    if _LOGIN.search(texto):
        return "LOGIN"
    if _CUPO.search(texto):
        return "CUPO"
    return None


def falla_entregable(ent: Entregable, inicio: float | None) -> str | None:
    """None si el entregable cumple; si no, una frase corta que dice por qué falla. El criterio vive en
    `criterio_entrega` (definición oficial y única de «entregado»)."""
    return criterio_entrega.falla_entregable(ent.ruta, ent.min_bytes, ent.centinela, inicio)


def entregado(encargo: Encargo) -> bool:
    """True si TODOS los entregables existen, pesan >= min_bytes, son posteriores a encargo.inicio
    (si inicio no es None) y su última línea no vacía es el centinela (si se exige)."""
    por_fuente = encargo.extra.get("entregado_por_fuente")
    if isinstance(por_fuente, bool):
        return por_fuente
    if not encargo.entregables:
        return False
    return all(falla_entregable(e, encargo.inicio) is None for e in encargo.entregables)


def clasificar(encargo: Encargo, senal: Senal, ahora: float, esta_entregado: bool,
               dependencias_abiertas: tuple[str, ...]) -> tuple[Vida, str]:
    """Devuelve (vida, motivo de una línea). Reglas y orden exacto: CONTRATO.md §4."""
    if encargo.pausado:
        return Vida.PAUSADO, "pausado" + (f": {encargo.motivo_pausa}" if encargo.motivo_pausa else "")
    if esta_entregado:
        return Vida.ENTREGADO, "entregables completos"
    if dependencias_abiertas:
        return Vida.PENDIENTE, "espera a " + ", ".join(dependencias_abiertas)
    error = clasificar_error(senal.texto_error)
    if error or senal.espera_permiso:
        return Vida.BLOQUEADO, f"error {error} en la salida" if error else "espera un permiso"
    if encargo.inicio is None and senal.vivo is not True:
        return Vida.PENDIENTE, "no ha partido"
    if senal.vivo is False:
        return Vida.DETENIDO, "no está vivo" + (f" ({senal.evidencia})" if senal.evidencia else "")
    vencido = encargo.inicio is not None and ahora - encargo.inicio > encargo.plazo_s
    if senal.vivo is None:
        if vencido:
            return Vida.VENCIDO, f"pasó el plazo de {encargo.plazo_s} s sin entrega y sin señal"
        return Vida.NO_MEDIDO, "sin señal observable"
    if senal.silencio_informa and senal.ultima_actividad is not None \
            and ahora - senal.ultima_actividad > encargo.silencio_max_s:
        return Vida.CALLADO, f"sin señal hace {int(ahora - senal.ultima_actividad)} s (máx {encargo.silencio_max_s} s)"
    if vencido:
        return Vida.VENCIDO, f"pasó el plazo de {encargo.plazo_s} s sin entrega"
    return Vida.TRABAJANDO, "con señal de actividad"
