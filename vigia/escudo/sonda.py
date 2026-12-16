"""Sonda de procesos y memoria del host Windows (CONTRATO.md §16, F7).

Único módulo que importa `psutil` (de forma perezosa) y usa `GetPerformanceInfo` vía `ctypes`.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from . import reglas
from .reglas import GB, Foto, Proc


class SondaNoDisponible(RuntimeError):
    """Se lanza cuando `psutil` no está instalado o no puede cargarse."""


@dataclass(frozen=True)
class ResultadoMatar:
    ok: bool
    matados: tuple[int, ...]
    motivo: str


# Servicios de sistema en Session 0 que niegan OpenProcess y hacen que psutil invoque NtQuerySystemInformation por cada uno.
_SERVICIOS_SISTEMA_RAPIDOS = frozenset(
    {
        "system idle process",
        "system",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "services.exe",
        "lsass.exe",
        "lsaiso.exe",
        "svchost.exe",
        "fontdrvhost.exe",
        "wudfhost.exe",
        "dwm.exe",
        "memcompression",
        "spoolsv.exe",
        "msmpeng.exe",
        "nissrv.exe",
        "mpdefendercoreService.exe",
        "securityhealthservice.exe",
        "searchfilterhost.exe",
        "wmiprvse.exe",
        "aggregatorhost.exe",
        "ngciso.exe",
    }
)


def _importar_psutil() -> Any:
    try:
        import psutil  # type: ignore[import-not-found]
        if psutil is None:
            raise ImportError("psutil es None")
        return psutil
    except Exception as e:  # noqa: BLE001
        raise SondaNoDisponible(f"psutil no disponible: {type(e).__name__}: {e}") from e


def _commit_usado_bytes(psutil_mod: Any) -> int:
    """Obtiene `CommitTotal * PageSize` de `GetPerformanceInfo` (Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _PERFORMANCE_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("CommitTotal", ctypes.c_size_t),
                    ("CommitLimit", ctypes.c_size_t),
                    ("CommitPeak", ctypes.c_size_t),
                    ("PhysicalTotal", ctypes.c_size_t),
                    ("PhysicalAvailable", ctypes.c_size_t),
                    ("SystemCache", ctypes.c_size_t),
                    ("KernelTotal", ctypes.c_size_t),
                    ("KernelPaged", ctypes.c_size_t),
                    ("KernelNonpaged", ctypes.c_size_t),
                    ("PageSize", ctypes.c_size_t),
                    ("HandleCount", wintypes.DWORD),
                    ("ProcessCount", wintypes.DWORD),
                    ("ThreadCount", wintypes.DWORD),
                ]

            pi = _PERFORMANCE_INFORMATION()
            pi.cb = ctypes.sizeof(_PERFORMANCE_INFORMATION)
            psapi = getattr(ctypes, "windll", None) and getattr(ctypes.windll, "psapi", None)
            k32 = getattr(ctypes, "windll", None) and getattr(ctypes.windll, "kernel32", None)
            fn = getattr(psapi, "GetPerformanceInfo", None) or getattr(k32, "K32GetPerformanceInfo", None)
            if fn is not None and fn(ctypes.byref(pi), pi.cb):
                return int(pi.CommitTotal) * int(pi.PageSize)
        except Exception:  # noqa: BLE001
            pass
    return int(getattr(psutil_mod.virtual_memory(), "used", 0))


def _puertos_de_proceso(p: Any) -> tuple[int, ...]:
    try:
        conns = p.net_connections(kind="inet")
        return tuple(sorted({int(c.laddr.port) for c in conns if c.laddr and getattr(c.laddr, "port", None)}))
    except Exception:  # noqa: BLE001
        return ()


def _nombres_relevantes(cfg: dict[str, Any]) -> set[str]:
    nombres = {"node.exe", "python.exe", "pytest.exe", "rg.exe", "chrome-headless-shell.exe"}
    for k in cfg.get("fugas", {}).get("limites_gb", {}):
        nombres.add(k.lower())
    for z in cfg.get("zombis", ()):
        if z.get("nombre"):
            nombres.add(str(z["nombre"]).lower())
    return nombres


def tomar_foto(cfg: dict[str, Any] | None = None, reloj: Callable[[], float] = time.time) -> Foto:
    """Toma una foto instantánea de procesos y memoria del host con `psutil`.
    `cmdline`, `cwd` y `puertos` solo se leen para candidatos y para los nombres de las reglas."""
    psutil = _importar_psutil()
    c = reglas._cfg_efectiva(cfg)
    ahora = reloj()
    ram_total = int(psutil.virtual_memory().total)
    commit_usado = _commit_usado_bytes(psutil)
    nombres_reglas = _nombres_relevantes(c)
    piso_bytes = int(float(c.get("fugas", {}).get("piso_global_gb", 4)) * GB)

    ppids: dict[int, int] = {}
    if hasattr(psutil, "_pswindows") and hasattr(psutil._pswindows, "ppid_map"):
        try:
            ppids = psutil._pswindows.ppid_map()
        except Exception:  # noqa: BLE001
            ppids = {}

    procs: list[Proc] = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            info = p.info
            pid = int(info.get("pid") or 0)
            if pid <= 0:
                continue
            nombre = str(info.get("name") or "")
            nom_low = nombre.lower()
            ppid = int(ppids.get(pid) if pid in ppids else p.ppid())

            if not nom_low or nom_low in _SERVICIOS_SISTEMA_RAPIDOS:
                procs.append(Proc(pid=pid, ppid=ppid, nombre=nombre, creado=0.0, privado=0))
                continue

            creado = 0.0
            privado = 0
            cpu_s = 0.0
            try:
                with p.oneshot():
                    creado = float(p.create_time() or 0.0)
                    mem = p.memory_info()
                    if mem is not None:
                        privado = int(getattr(mem, "private", None) or getattr(mem, "vms", 0) or 0)
                    if nom_low in nombres_reglas:
                        cpu_t = p.cpu_times()
                        if cpu_t is not None:
                            cpu_s = float((getattr(cpu_t, "user", 0.0) or 0.0) + (getattr(cpu_t, "system", 0.0) or 0.0))
            except Exception:  # noqa: BLE001
                continue

            cmdline_str = ""
            exe_str = ""
            cwd_str = ""
            puertos: tuple[int, ...] = ()

            es_candidato_mem = privado >= piso_bytes and nom_low in (*nombres_reglas, "chrome.exe", "chromium.exe")
            es_nombre_regla = nom_low in nombres_reglas
            if es_candidato_mem or es_nombre_regla:
                try:
                    cmd_list = p.cmdline()
                    cmdline_str = " ".join(cmd_list) if cmd_list else ""
                except Exception:  # noqa: BLE001
                    cmdline_str = ""
                if es_candidato_mem or "fixture_server" in cmdline_str.lower():
                    try:
                        exe_str = p.exe() or ""
                    except Exception:  # noqa: BLE001
                        exe_str = ""
                    try:
                        cwd_str = p.cwd() or ""
                    except Exception:  # noqa: BLE001
                        cwd_str = ""
                if es_candidato_mem:
                    puertos = _puertos_de_proceso(p)

            procs.append(
                Proc(
                    pid=pid,
                    ppid=ppid,
                    nombre=nombre,
                    creado=creado,
                    privado=privado,
                    cmdline=cmdline_str,
                    exe=exe_str,
                    cwd=cwd_str,
                    cpu_s=cpu_s,
                    puertos=puertos,
                )
            )
        except Exception:  # noqa: BLE001 — proceso terminó o negó acceso
            continue

    return Foto(ahora=ahora, procs=tuple(procs), ram_total=ram_total, commit_usado=commit_usado)


def _a_proc_seguro(p: Any) -> Proc | None:
    try:
        pid = int(p.pid)
        ppid = int(p.ppid())
        nombre = str(p.name() or "")
        creado = float(p.create_time() or 0.0)
        mem = p.memory_info()
        privado = int(getattr(mem, "private", None) or getattr(mem, "vms", 0) or 0)
        try:
            cmdline_str = " ".join(p.cmdline() or [])
        except Exception:  # noqa: BLE001
            cmdline_str = ""
        try:
            exe_str = p.exe() or ""
        except Exception:  # noqa: BLE001
            exe_str = ""
        try:
            cwd_str = p.cwd() or ""
        except Exception:  # noqa: BLE001
            cwd_str = ""
        return Proc(
            pid=pid,
            ppid=ppid,
            nombre=nombre,
            creado=creado,
            privado=privado,
            cmdline=cmdline_str,
            exe=exe_str,
            cwd=cwd_str,
            cpu_s=0.0,
            puertos=_puertos_de_proceso(p),
        )
    except Exception:  # noqa: BLE001
        return None


def matar_arbol(
    pid: int,
    creado: float,
    protegido_fn: Callable[[Proc], str | None] | None = None,
    nombre: str | None = None,
    espera_s: float = 5.0,
) -> ResultadoMatar:
    """Vuelve a leer el proceso; verifica identidad (nombre y creado ±1 s), revisa protección en todo el árbol y
    termina descendientes + raíz (`terminate()`, espera 5 s, `kill()`). Nunca sube hacia los padres."""
    psutil = _importar_psutil()
    try:
        raiz = psutil.Process(pid)
        creado_real = float(raiz.create_time())
        nombre_real = str(raiz.name() or "")
    except psutil.NoSuchProcess:
        return ResultadoMatar(False, (), "el proceso ya no existe")
    except Exception as e:  # noqa: BLE001
        return ResultadoMatar(False, (), f"no se pudo inspeccionar pid {pid}: {e}")

    if abs(creado_real - creado) > 1.0:
        return ResultadoMatar(False, (), "el pid cambió de dueño (hora de creación distinta)")
    if nombre is not None and nombre_real.lower() != nombre.lower():
        return ResultadoMatar(False, (), f"el pid cambió de dueño (nombre actual {nombre_real})")

    try:
        descendientes_raw = raiz.children(recursive=True)
    except Exception:  # noqa: BLE001
        descendientes_raw = []

    objetivos = [raiz]
    for h in descendientes_raw:
        try:
            if float(h.create_time()) >= creado_real - 1.0:
                objetivos.append(h)
        except Exception:  # noqa: BLE001
            continue

    if protegido_fn is not None:
        for obj in objetivos:
            proc_info = _a_proc_seguro(obj)
            if proc_info is not None:
                motivo = protegido_fn(proc_info)
                if motivo:
                    return ResultadoMatar(False, (), f"abortado por proceso protegido en el árbol ({proc_info.nombre}: {motivo})")

    pids_objetivo: list[int] = []
    for obj in objetivos:
        try:
            pids_objetivo.append(int(obj.pid))
            obj.terminate()
        except psutil.NoSuchProcess:
            pass
        except Exception:  # noqa: BLE001
            pass

    try:
        _, vivos = psutil.wait_procs(objetivos, timeout=espera_s)
    except Exception:  # noqa: BLE001
        vivos = objetivos

    for v in vivos:
        try:
            v.kill()
        except psutil.NoSuchProcess:
            pass
        except Exception:  # noqa: BLE001
            pass

    if vivos:
        try:
            psutil.wait_procs(vivos, timeout=1.0)
        except Exception:  # noqa: BLE001
            pass

    return ResultadoMatar(True, tuple(pids_objetivo), "árbol terminado")
