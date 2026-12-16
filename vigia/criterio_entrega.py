"""DEFINICIÓN OFICIAL de «entregado» (11-nov, pre-fusión). Esta es la única: `vivo.entregado`, `vivo.falla_entregable` y
cualquier otro programa (el despachador único, el bucle) deben importarla de aquí en vez de reescribirla.

Un entregable está entregado cuando se cumplen, en este orden:
  1. el archivo existe;
  2. pesa `min_bytes` o más;
  3. es posterior a `inicio` (mtime estrictamente mayor), si `inicio` no es None;
  4. si se exige centinela, su ÚLTIMA LÍNEA NO VACÍA, sin los espacios (ni `\\r`) de los extremos, es EXACTAMENTE el
     centinela: se distingue mayúsculas de minúsculas, no se recortan puntos finales ni se aceptan sufijos como `.v2`.
     Un BOM UTF-8 al inicio del archivo se ignora. Solo se lee la cola del archivo (`COLA_BYTES`).

Sin dependencias del resto del paquete: se puede importar sola. Solo lee disco."""
from __future__ import annotations

import os

COLA_BYTES = 65536
_BOM = "\ufeff"


def ultima_linea(ruta: str) -> str:
    """Última línea no vacía (sin espacios a los lados), leyendo solo el final del archivo. '' si no hay ninguna."""
    with open(ruta, "rb") as f:
        f.seek(0, os.SEEK_END)
        tam = f.tell()
        f.seek(max(0, tam - COLA_BYTES))
        datos = f.read()
    for linea in reversed(datos.decode("utf-8", "replace").lstrip(_BOM).splitlines()):
        if linea.strip():
            return linea.strip()
    return ""


def termina_en_centinela(ruta: str, centinela: str) -> bool:
    """True si la última línea no vacía de `ruta` es exactamente `centinela` (ver el criterio arriba). Puede lanzar OSError."""
    return ultima_linea(ruta) == centinela


def falla_entregable(ruta: str, min_bytes: int = 1, centinela: str | None = None, inicio: float | None = None) -> str | None:
    """None si el entregable está entregado; si no, una frase corta que dice por qué falla."""
    try:
        if not os.path.isfile(ruta):
            return f"no existe {ruta}"
        st = os.stat(ruta)
        if st.st_size < min_bytes:
            return f"{ruta} pesa {st.st_size} B (mínimo {min_bytes})"
        if inicio is not None and st.st_mtime <= inicio:
            return f"{ruta} es anterior al inicio del encargo"
        if centinela is not None and not termina_en_centinela(ruta, centinela):
            return f"{ruta} no termina en el centinela {centinela!r}"
    except OSError as e:
        return f"no se pudo leer {ruta}: {e}"
    return None


def esta_entregado(ruta: str, min_bytes: int = 1, centinela: str | None = None, inicio: float | None = None) -> bool:
    """`falla_entregable(...) is None`."""
    return falla_entregable(ruta, min_bytes, centinela, inicio) is None
