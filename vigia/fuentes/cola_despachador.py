"""Fuente `cola-despachador` (CONTRATO.md §3): un encargo por entrada de `_cola.json`."""
from __future__ import annotations

import os
import re
from typing import Any

from ..contrato import Agente, Config, Encargo, Entregable, Proyecto
from ..registro import registrar_fuente
from ._util import a_epoca, leer_json, remapear

_PS1 = re.compile(r"\.ps1$", re.I)


def _dependencias(entrada: dict[str, Any], prefijo: str, claves: dict[str, list[str]]) -> tuple[str, ...]:
    """`depende_de` de la cola -> ids de la misma cola. 'frente|clase' es una clave; un 'frente' suelto son todas
    las entradas de ese frente; lo que no existe en la cola se deja como id (queda abierto: espera honesta)."""
    crudo = entrada.get("depende_de") or []
    if isinstance(crudo, str):
        crudo = [crudo]
    ids: list[str] = []
    for d in crudo:
        d = str(d)
        for clave in (claves.get(d) or [d]):
            i = prefijo + clave
            if i not in ids:
                ids.append(i)
    return tuple(ids)


class FuenteColaDespachador:
    tipo = "cola-despachador"

    def encargos(self, proyecto: Proyecto, definicion: dict[str, Any], cfg: Config) -> list[Encargo]:
        if not definicion.get("cola"):
            raise ValueError("cola-despachador: falta 'cola' en la definición de la fuente")
        cola = leer_json(definicion["cola"], "cola")
        entradas = cola.get("entradas") if isinstance(cola, dict) else None
        if not isinstance(entradas, list):
            raise ValueError(f"cola ilegible ({definicion['cola']}): falta la lista 'entradas'")

        remapeo = definicion.get("remapeo_rutas") or {}
        raiz_entregas = definicion.get("raiz_entregas") or proyecto.raiz
        abiertas_ruta = definicion.get("abiertas")
        carpeta_estado = os.path.dirname(abiertas_ruta or definicion["cola"])
        reintentar = os.path.join(carpeta_estado, "_reintentar.json")
        abiertas: dict[str, Any] = {}
        if abiertas_ruta and os.path.exists(abiertas_ruta):
            abiertas = leer_json(abiertas_ruta, "_abiertas.json")
            if not isinstance(abiertas, dict):
                raise ValueError(f"_abiertas.json ilegible ({abiertas_ruta}): no es un diccionario")

        por_clase = definicion.get("comprobaciones_por_clase") or {}
        prefijo = f"{proyecto.nombre}:cola-despachador:"
        claves: dict[str, list[str]] = {}
        for i, e in enumerate(entradas):
            if not isinstance(e, dict) or not e.get("frente") or not e.get("clase"):
                raise ValueError(f"cola ilegible ({definicion['cola']}): la entrada {i} no trae frente y clase")
            claves.setdefault(str(e["frente"]), []).append(f"{e['frente']}|{e['clase']}")

        salida: list[Encargo] = []
        vistos: set[str] = set()
        for e in entradas:
            clave = f"{e['frente']}|{e['clase']}"
            if clave in vistos:
                raise ValueError(f"cola ilegible ({definicion['cola']}): la clave {clave} está repetida")
            vistos.add(clave)
            reg = abiertas.get(clave)
            reg = reg if isinstance(reg, dict) else {}
            # Como Resultado-Actual (_fallas-despacho.ps1:20): el lanzador de _abiertas manda sobre el de la cola.
            lanzador = remapear(str(reg.get("lanzador") or e.get("lanzador") or ""), remapeo)
            base = _PS1.sub("", lanzador)
            pid = reg.get("pid")
            salida_rel = e.get("salida")
            entregables: tuple[Entregable, ...] = ()
            if salida_rel:
                ruta = remapear(str(salida_rel), remapeo)
                if not os.path.isabs(ruta):
                    ruta = os.path.normpath(os.path.join(raiz_entregas, ruta))
                entregables = (Entregable(ruta, e.get("centinela")),)
            orden = e.get("orden")
            if orden:
                orden = remapear(str(orden), remapeo)
                if not os.path.isabs(orden):
                    orden = os.path.normpath(os.path.join(raiz_entregas, orden))
            comprobaciones = ["entregables"]
            # `resultado_lanzador: false` para colas cuyo despachador no escribe `.resultado.json` (core_app-oficial, apagado):
            # sin esto toda entrega buena salía INCOMPLETA por «falta el resultado del lanzador».
            if definicion.get("resultado_lanzador", True) is not False:
                comprobaciones.append("resultado-lanzador")
            for c in por_clase.get(e["clase"], []):
                if c not in comprobaciones:
                    comprobaciones.append(c)
            salida.append(Encargo(
                id=prefijo + clave,
                proyecto=proyecto.nombre,
                fuente="cola-despachador",
                agente=Agente("cli-despachado", clave),
                orden=orden or None,
                entregables=entregables,
                comprobaciones=tuple(comprobaciones),
                depende_de=_dependencias(e, prefijo, claves),
                silencio_max_s=int(definicion.get("silencio_max_s", 900)),
                plazo_s=int(definicion.get("plazo_s", 14400)),
                inicio=a_epoca(reg.get("inicio")),
                pausado=bool(e.get("pausada")),
                motivo_pausa=e.get("_pausa") or None,
                extra={
                    "frente": str(e["frente"]), "clase": e["clase"], "herramienta": e.get("herramienta"),
                    "lanzador": lanzador,
                    "resultado": base + ".resultado.json", "salida_txt": base + ".salida.txt",
                    "error_txt": base + ".error.txt", "corriendo": base + ".corriendo",
                    "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
                    "pid_incierto": bool(reg.get("pid_incierto")),
                    "abiertas": abiertas_ruta, "reintentar": reintentar, "latido": definicion.get("latido"),
                    # Informativo (no está en el contrato): archivos que la entrada exige antes de abrirse.
                    "requiere_archivo": e.get("requiere_archivo"),
                },
            ))
        return salida


registrar_fuente(FuenteColaDespachador())
