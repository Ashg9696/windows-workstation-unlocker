"""Comprobación `zona`: nada modificado fuera de los globs permitidos. Git SOLO de lectura."""
from __future__ import annotations

import fnmatch
import subprocess

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


def _git(repo: str, *args: str) -> list[str]:
    r = subprocess.run(["git", "--no-optional-locks", "-C", repo, *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} falló: {r.stderr.strip()[:200]}")
    return r.stdout.splitlines()


def _rutas_status(linea: str) -> list[str]:
    ruta = linea[3:].strip()
    partes = ruta.split(" -> ") if " -> " in ruta else [ruta]  # renombre: ambas puntas cuentan
    return [p.strip('"') for p in partes]


class Zona:
    tipo = "zona"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            repo = definicion.get("repo")
            permitido = definicion.get("permitido")
            if not repo or not isinstance(permitido, list):
                return _comun.no_medido(self.tipo, "la definición no trae «repo» y «permitido»")
            tocadas: set[str] = set()
            for linea in _git(repo, "status", "--porcelain", "--untracked-files=all"):
                if len(linea) > 3:
                    tocadas.update(_rutas_status(linea))
            tocadas.update(p.strip() for p in _git(repo, "diff", "--name-only") if p.strip())
            fuera = sorted(p for p in tocadas if not any(fnmatch.fnmatch(p, g) for g in permitido))
            if fuera:
                return _comun.resultado(self.tipo, False, ("archivos fuera de zona: " + ", ".join(fuera),), f"{len(fuera)} fuera de {permitido}")
            return _comun.resultado(self.tipo, True, (), f"{len(tocadas)} archivos tocados, todos en zona")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Zona())
