"""Comprobación `comando`: argv SOLO de la config del proyecto; sin shell; con tiempo máximo."""
from __future__ import annotations

import os
import subprocess
import tempfile

from ..contrato import Encargo, Proyecto, ResultadoComprobacion
from ..registro import registrar_comprobacion
from . import _comun


def _matar_arbol(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    proc.wait(timeout=10)


class Comando:
    tipo = "comando"

    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict, ahora: float) -> ResultadoComprobacion:
        try:
            argv = definicion.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
                return _comun.no_medido(self.tipo, "la definición no trae «argv» válido")
            timeout = float(definicion.get("timeout_s", 900))
            cwd = definicion.get("cwd") or None
            with tempfile.TemporaryFile() as salida:
                kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
                proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=salida, stderr=subprocess.STDOUT, **kw)
                try:
                    codigo = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    _matar_arbol(proc)
                    n = int(timeout) if timeout == int(timeout) else timeout
                    return _comun.resultado(self.tipo, False, (f"la suite no terminó en {n} s",), f"cortado a los {n} s: {' '.join(argv)}")
                salida.seek(0, os.SEEK_END)
                salida.seek(max(0, salida.tell() - 400))
                cola = salida.read().decode("utf-8", errors="replace").strip()
            if codigo == 0:
                return _comun.resultado(self.tipo, True, (), f"salida 0: {' '.join(argv)}")
            return _comun.resultado(self.tipo, False, (f"la suite terminó con salida {codigo}",), f"salida {codigo}; cola: {cola[-300:]}")
        except Exception as exc:  # noqa: BLE001
            return _comun.por_excepcion(self.tipo, exc)


registrar_comprobacion(Comando())
