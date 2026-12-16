"""Alertas de VIGÍA (CONTRATO.md §7, ALERTAR / ESCALAR): una línea en `estado/ALERTAS.md` y, si se pide y el
proyecto define `alertas.buzon`, un aviso duradero en el buzón del coordinador del puente."""
from __future__ import annotations

from . import almacen
from .contrato import Config, Proyecto, ResultadoEnvio


def avisar(cfg: Config, proyecto: Proyecto, encargo_id: str, causa: str, texto: str, ahora: float,
           publicar_buzon: bool) -> ResultadoEnvio:
    """`texto` dice qué debe hacer G, en una frase. El buzón solo se toca con `publicar_buzon` y
    `proyecto.alertas["buzon"]` definido. Si la línea no se pudo escribir, `ok=False`."""
    try:
        almacen.alertar(cfg.carpeta_estado, ahora, proyecto.nombre, encargo_id, causa, texto)
    except OSError as e:
        return ResultadoEnvio(False, f"no pude escribir ALERTAS.md: {e}"[:300])
    destino = (proyecto.alertas or {}).get("buzon")
    if not (publicar_buzon and destino):
        return ResultadoEnvio(True, "alerta escrita en ALERTAS.md"[:300])
    try:
        from . import despierta  # perezoso: despierta importa este módulo
        respuesta = despierta.canal(cfg).buzon_coordinador.publicar(
            f"VIGÍA · {proyecto.nombre} · {encargo_id} · {causa} · {texto}", destino)
    except Exception as e:  # noqa: BLE001 — el buzón caído no borra la línea ya escrita
        return ResultadoEnvio(False, f"alerta escrita en ALERTAS.md; buzón falló: {type(e).__name__}: {e}"[:300])
    return ResultadoEnvio(True, f"alerta escrita en ALERTAS.md; buzón: {respuesta}"[:300])
