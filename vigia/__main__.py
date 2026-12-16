"""python -m vigia [--config proyectos.json] [--observar | --actuar] [--una-vez] [--proyecto X]"""
from __future__ import annotations

import argparse
import sys

from . import vigia


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vigia", description="VIGÍA: vigila, verifica y despierta agentes.")
    p.add_argument("--config", default="proyectos.json", help="archivo de configuración (por defecto proyectos.json)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--observar", action="store_true", help="solo mide y registra (por defecto)")
    g.add_argument("--actuar", action="store_true", help="además despierta, reabre y alerta")
    p.add_argument("--una-vez", action="store_true", help="hace una sola vuelta y termina")
    p.add_argument("--proyecto", default=None, help="vigila solo este proyecto")
    a = p.parse_args(argv)
    # La bandera manda sobre la config; sin bandera manda la config (cuyo valor por defecto es observar).
    modo = "actuar" if a.actuar else "observar" if a.observar else None
    return vigia.lazo(a.config, modo=modo, una_vez=a.una_vez, proyecto=a.proyecto)


if __name__ == "__main__":
    sys.exit(main())
