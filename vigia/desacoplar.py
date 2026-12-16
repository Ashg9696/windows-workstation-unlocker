"""Lanzamiento desacoplado de agentes (revisión 11-nov, hallazgo 1). Los agentes que VIGÍA lanza o despierta (`ask_claude`
con `[[PUENTE desacoplado]]`) los crea `puente._lanzar_desacoplado` con `subprocess.Popen` DENTRO del proceso de VIGÍA: eran
hijos suyos y un `taskkill /T` (o cerrar el grupo/trabajo de VIGÍA) los mataba junto con él.

Aquí, del lado de VIGÍA y sin tocar el puente: `instalar()` envuelve `subprocess.Popen` para que SOLO la llamada hecha desde
`_lanzar_desacoplado` del módulo `puente` (sobrevive a las recargas en caliente de puente.py) arranque el agente a través de
un proceso intermedio que sale de inmediato:

    VIGÍA ─▶ intermedio (python -I -c …) ─▶ agente
                  └─ sale; el agente queda huérfano, con CREATE_BREAKAWAY_FROM_JOB si el trabajo lo permite.

Sin padre vivo, `taskkill /T` sobre VIGÍA ya no alcanza al agente. El `pid` que devuelve el puente es el del agente (no el del
intermedio). Cualquier fallo del intermedio cae al lanzamiento normal del puente: nunca se pierde un despertar por esto.
Solo Windows; en otro sistema `instalar()` no hace nada."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
TOPE_INTERMEDIO_S = 30

# Código del intermedio: abre los archivos por ruta, arranca al agente y escribe su pid. Si el trabajo (job object) de
# VIGÍA no admite breakaway, reintenta sin esa bandera (el desacople por huérfano se mantiene).
_INTERMEDIO = r"""
import json, subprocess, sys
s = json.loads(sys.argv[1])
fi = open(s["stdin"], "rb") if s["stdin"] else subprocess.DEVNULL
fo = open(s["stdout"], "ab") if s["stdout"] else subprocess.DEVNULL
fe = open(s["stderr"], "ab") if s["stderr"] else subprocess.DEVNULL
try:
    try:
        p = subprocess.Popen(s["argv"], stdin=fi, stdout=fo, stderr=fe, cwd=s["cwd"], creationflags=s["flags"] | %d)
    except OSError:
        p = subprocess.Popen(s["argv"], stdin=fi, stdout=fo, stderr=fe, cwd=s["cwd"], creationflags=s["flags"])
    print(p.pid, flush=True)
except Exception as e:
    print("ERROR %%s: %%s" %% (type(e).__name__, e), flush=True)
    sys.exit(1)
""" % CREATE_BREAKAWAY_FROM_JOB

_original: type | None = None
_candado = threading.Lock()


def _nombre(archivo) -> str | None:
    n = getattr(archivo, "name", None)
    return n if isinstance(n, str) and os.path.isabs(n) else None


def _es_lanzamiento_del_puente(marco) -> bool:
    return marco is not None and marco.f_code.co_name == "_lanzar_desacoplado" and marco.f_globals.get("__name__") == "puente"


def _especificacion(argv, stdin, stdout, stderr, cwd, creationflags) -> str:
    return json.dumps({"argv": [str(x) for x in argv], "cwd": cwd, "flags": int(creationflags),
                       "stdin": _nombre(stdin), "stdout": _nombre(stdout), "stderr": _nombre(stderr)})


def _pid_de(salida: str | None) -> int | None:
    """Pid del agente. None si el intermedio dice que NO lo lanzó (línea ERROR); OSError si el resultado es ambiguo: ahí
    no se reintenta con el lanzamiento normal, para no crear dos agentes."""
    linea = (salida or "").strip().splitlines()[-1:] or [""]
    if linea[0].isdigit():
        return int(linea[0])
    if linea[0].startswith("ERROR"):
        return None
    raise OSError(f"el intermedio de lanzamiento no confirmó si arrancó al agente: {linea[0] or 'sin salida'}")


def instalar() -> bool:
    """Idempotente. True si `subprocess.Popen` quedó envuelto."""
    global _original
    if os.name != "nt":
        return False
    with _candado:
        if _original is not None:
            return True
        base = subprocess.Popen

        class PopenDesacoplable(base):  # type: ignore[valid-type, misc]
            """Igual que Popen salvo en la llamada de `puente._lanzar_desacoplado`: ahí el objeto representa al
            intermedio (ya terminado) y solo su `pid` es el del agente; no se espera ni se vigila a través de él."""

            def __init__(self, *a, **kw):
                if _es_lanzamiento_del_puente(sys._getframe(1)):
                    pid = self._lanzar_con_intermedio(a, kw)
                    if pid is not None:
                        # Este objeto no es el agente: se inicializa con algo inocuo y solo `pid` apunta al agente.
                        super().__init__([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", "exit", "0"], stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
                        self.wait()
                        self.pid = pid
                        return
                super().__init__(*a, **kw)

            @staticmethod
            def _lanzar_con_intermedio(a: tuple, kw: dict) -> int | None:
                """Pid del agente, o None si el intermedio no lanzó nada (cae al lanzamiento normal)."""
                try:
                    args = a[0] if a else kw["args"]
                    espec = _especificacion(args, kw.get("stdin"), kw.get("stdout"), kw.get("stderr"), kw.get("cwd"),
                                            kw.get("creationflags", 0))
                    intermedio = base([sys.executable, "-I", "-c", _INTERMEDIO, espec], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=kw.get("env"),
                                      creationflags=CREATE_NO_WINDOW, text=True)
                except Exception:  # noqa: BLE001 — el intermedio ni arrancó: nada se lanzó
                    return None
                try:
                    salida, _ = intermedio.communicate(timeout=TOPE_INTERMEDIO_S)
                except subprocess.TimeoutExpired:
                    intermedio.kill()
                    raise OSError("el intermedio de lanzamiento no respondió: no se sabe si arrancó al agente")
                return _pid_de(salida)

        _original = base
        subprocess.Popen = PopenDesacoplable  # type: ignore[misc]
        return True


def desinstalar() -> None:
    """Para las pruebas: deja `subprocess.Popen` como estaba."""
    global _original
    with _candado:
        if _original is not None:
            subprocess.Popen = _original  # type: ignore[misc]
            _original = None
