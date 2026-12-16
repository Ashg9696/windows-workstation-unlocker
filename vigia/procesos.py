"""Procesos de Windows sin dependencias externas (ctypes sobre kernel32). Firma fija (CONTRATO.md §4, F1)."""
from __future__ import annotations

import sys

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
_EPOCA_FILETIME = 116444736000000000  # 1601-01-01 -> 1970-01-01 en intervalos de 100 ns

_k32 = None


def _kernel32():
    """Carga kernel32 una sola vez con firmas explícitas (los HANDLE son de 64 bits)."""
    global _k32
    if _k32 is None:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.GetProcessTimes.restype = wintypes.BOOL
        _k32 = k
    return _k32


def _leer(pid: int) -> tuple[str, float | None]:
    """('vivo', creado) | ('muerto', None) | ('nomedido', None)."""
    if sys.platform != "win32" or not isinstance(pid, int) or isinstance(pid, bool):
        return "nomedido", None
    if pid <= 0:
        return "muerto", None
    import ctypes
    from ctypes import wintypes
    k = _kernel32()
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return "muerto", None
        return "nomedido", None  # p. ej. acceso denegado: existe pero no se puede leer
    try:
        codigo = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(codigo)):
            return "nomedido", None
        if codigo.value != STILL_ACTIVE:
            return "muerto", None  # terminado aunque el handle aún abra
        c, s, x, u = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(s), ctypes.byref(x), ctypes.byref(u)):
            return "nomedido", None
        ft = (c.dwHighDateTime << 32) | c.dwLowDateTime
        return "vivo", (ft - _EPOCA_FILETIME) / 1e7
    finally:
        k.CloseHandle(h)


def creado(pid: int) -> float | None:
    """Hora de creación del proceso (UTC, segundos). None si no existe o no se puede leer."""
    estado, t = _leer(pid)
    return t if estado == "vivo" else None


def vivo(pid: int, creado_utc: float | None = None, tolerancia_s: float = 5.0) -> bool | None:
    """True si el proceso existe Y (si se da creado_utc) su hora de creación calza dentro de la tolerancia.
    False si no existe o si la hora no calza (pid reutilizado por otro programa). None si no se pudo medir."""
    estado, t = _leer(pid)
    if estado == "muerto":
        return False
    if estado == "nomedido":
        return None
    if creado_utc is None:
        return True
    return abs(t - creado_utc) <= tolerancia_s
