"""Reglas puras del escudo de host (CONTRATO.md §16, F7).

Sin psutil, sin disco, sin reloj propio: todo entra por argumentos.
"""
from __future__ import annotations

import copy
import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any

GB = 1024 ** 3

INTERRUPTORES_ESCUDO = (
    "matar_fugas",
    "matar_zombis",
    "reaplicar_energia",
    "deshabilitar_tareas",
)

DEFECTO: dict[str, Any] = {
    "encendido": True,
    "rapida_s": 90,
    "profunda_s": 1800,
    "interruptores": {
        "matar_fugas": False,
        "matar_zombis": False,
        "reaplicar_energia": False,
        "deshabilitar_tareas": False,
    },
    "fugas": {
        "limites_gb": {
            "node.exe": 20,
            "chrome-headless-shell.exe": 6,
            "pytest.exe": 20,
            "python.exe": 20,
        },
        "commit_pct_ram": 90,
        "piso_global_gb": 4,
        "tope_muertes": 3,
        "tope_ventana_s": 600,
    },
    "zombis": [
        {"nombre": "rg.exe", "min_s": 300, "sin_cpu": True},
        {"nombre": "chrome-headless-shell.exe", "min_s": 1200},
        {
            "nombre": "python.exe",
            "cmdline_contiene": "fixture_server.py",
            "ruta_contiene": "\\temp\\",
            "min_s": 1800,
            "sin_cpu": True,
        },
    ],
    "nunca_matar": {
        "nombres": [
            "claude*",
            "cursor*",
            "code*",
            "antigravity*",
            "codex*",
            "chatgpt*",
            "gemini*",
            "vmmem*",
            "explorer.exe",
            "dwm.exe",
        ],
        "cmdline_contiene": [
            "servidor_mcp",
            "-m vigia",
            "puente.py",
            "buzon_coordinador",
            "despachador",
        ],
        "puertos": [8791],
    },
    "tareas": {
        "prefijos": ["core_app", "webapp", "LRC", "Empleos", "Apagado"],
        "nunca": [
            "LRC-Despacho",
            "LRC-SyncSheets",
            "LRC-Respaldo",
            "core_app-Servidor",
            "EPYON_Backup_Pizarra",
            "core_app-mantencion-IA",
            "core_app-apagado",
            "webapp-XC093-MedirCuotas",
            "VIGIA-vigilante",
        ],
    },
    "wifi": {"eventos": 15, "ventana_s": 600},
    "realerta_s": 21600,
}

CLAVES_ZOMBI = ("nombre", "min_s", "sin_cpu", "cmdline_contiene", "ruta_contiene")

QUE_HACER_ESCUDO: dict[str, str] = {
    "FUGA_MEMORIA": "Revisa el proceso con fuga de memoria en escudo-forense.jsonl o ajusta su límite en proyectos.json.",
    "COMMIT_ALTO": "El commit global supera el umbral sin candidatos matables: cierra programas pesados o revisa los procesos listados.",
    "ZOMBI": "Revisa los procesos huérfanos en escudo-forense.jsonl o activa matar_zombis si deseas limpieza automática.",
    "MCP_HUERFANO": "Hay instancias huérfanas de servidor_mcp_gpt.py sin padre vivo: ciérralas a mano cuando no haya turnos activos.",
    "DISCO": "Revisa el cable o el dock de la unidad afectada y no dejes trabajo activo en ese volumen.",
    "WIFI": "Tormenta de roaming Wi-Fi detectada: fija la banda preferida o baja Roaming Aggressiveness en el adaptador Intel.",
    "PUERTOS_AGOTADOS": "Windows agotó los puertos efímeros TCP/UDP (Tcpip 4231/4266): cierra procesos con fugas de sockets.",
    "APAGON": "El equipo registró un reinicio inesperado (Kernel-Power 41 / EventLog 6008): revisa escudo-forense.jsonl.",
    "MEMORIA_AGOTADA": "Windows registró agotamiento de memoria virtual (ID 2004): revisa qué proceso creció antes del evento.",
    "REGISTRO_VACIADO": "El registro de eventos System fue vaciado (EventLog 104): la evidencia previa del escudo sigue en escudo-forense.jsonl.",
    "ENERGIA": "Un candado de energía en corriente cambió a valor distinto de 0: ponlo en 0 con powercfg o activa reaplicar_energia.",
    "TAREA_ROTA": "Hay tareas programadas habilitadas con ruta inexistente o error 2147942667: deshabilítalas con schtasks.",
    "ESCUDO_FRENADO": "El escudo alcanzó el tope de muertes en la ventana: revisa qué está lanzando procesos con fuga en bucle.",
    "ESCUDO_SIN_SONDA": "psutil no está disponible en este entorno Python: instálalo para habilitar la guardia rápida del escudo.",
    "ESCUDO_SIN_PERMISO": "Faltan permisos para aplicar el cambio en el host: ejecuta el comando indicado en una consola de administrador.",
    "ESCUDO_DETENIDO": "El hilo del escudo de host se detuvo; VIGÍA lo reintentará automáticamente cada 30 s.",
}


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    nombre: str
    creado: float
    privado: int
    cmdline: str = ""
    exe: str = ""
    cwd: str = ""
    cpu_s: float = 0.0
    puertos: tuple[int, ...] = ()


@dataclass(frozen=True)
class Foto:
    ahora: float
    procs: tuple[Proc, ...] | list[Proc]
    ram_total: int
    commit_usado: int


@dataclass(frozen=True)
class Hallazgo:
    codigo: str
    accion: str                    # "MATAR" | "ALERTAR" | "REAPLICAR" | "DESHABILITAR"
    motivo: str
    que_hacer: str
    proc: Proc | None = None
    arbol_pids: tuple[int, ...] = ()
    padres: tuple[str, ...] = ()
    interruptor: str | None = None
    datos: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- validación y normalización de config

def _entero_pos(v: Any, campo: str, minimo: int = 1) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{campo}: debe ser un entero")
    if v < minimo:
        raise ValueError(f"{campo}: debe ser >= {minimo}")
    return v


def _numero_pos(v: Any, campo: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{campo}: debe ser un número")
    if v <= 0:
        raise ValueError(f"{campo}: debe ser > 0")
    return float(v)


def _bool_estricto(v: Any, campo: str) -> bool:
    if not isinstance(v, bool):
        raise ValueError(f"{campo}: debe ser true o false")
    return v


def _texto_no_vacio(v: Any, campo: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{campo}: debe ser un texto no vacío")
    return v


def validar_escudo(crudo: Any) -> dict[str, Any]:
    """Valida el bloque `escudo` de `proyectos.json` y completa con `DEFECTO`.
    Ausente (`None` o `{}`) -> `{}` (no hay hilo)."""
    if crudo is None:
        return {}
    if not isinstance(crudo, dict):
        raise ValueError("escudo: debe ser un objeto")
    if not crudo:
        return {}
    for k in crudo:
        if k not in DEFECTO:
            raise ValueError(f"escudo.{k}: clave desconocida (válidas: {', '.join(DEFECTO)})")

    out = copy.deepcopy(DEFECTO)
    if "encendido" in crudo:
        out["encendido"] = _bool_estricto(crudo["encendido"], "escudo.encendido")
    for k in ("rapida_s", "profunda_s", "realerta_s"):
        if k in crudo:
            out[k] = _entero_pos(crudo[k], f"escudo.{k}", 1)

    if "interruptores" in crudo:
        inter = crudo["interruptores"]
        if not isinstance(inter, dict):
            raise ValueError("escudo.interruptores: debe ser un objeto")
        for k, v in inter.items():
            if k not in INTERRUPTORES_ESCUDO:
                raise ValueError(
                    f"escudo.interruptores.{k}: clave desconocida (válidas: {', '.join(INTERRUPTORES_ESCUDO)})"
                )
            out["interruptores"][k] = _bool_estricto(v, f"escudo.interruptores.{k}")

    if "fugas" in crudo:
        fugas = crudo["fugas"]
        if not isinstance(fugas, dict):
            raise ValueError("escudo.fugas: debe ser un objeto")
        for k in fugas:
            if k not in DEFECTO["fugas"]:
                raise ValueError(f"escudo.fugas.{k}: clave desconocida")
        if "limites_gb" in fugas:
            lim = fugas["limites_gb"]
            if not isinstance(lim, dict):
                raise ValueError("escudo.fugas.limites_gb: debe ser un objeto")
            nuevos_lim = dict(out["fugas"]["limites_gb"])
            for nk, nv in lim.items():
                _texto_no_vacio(nk, f"escudo.fugas.limites_gb.{nk}")
                nuevos_lim[nk] = _numero_pos(nv, f"escudo.fugas.limites_gb.{nk}")
            out["fugas"]["limites_gb"] = nuevos_lim
        for k, minimo in (("commit_pct_ram", 1), ("piso_global_gb", 1), ("tope_muertes", 1), ("tope_ventana_s", 1)):
            if k in fugas:
                if k in ("commit_pct_ram", "piso_global_gb") and isinstance(fugas[k], float):
                    out["fugas"][k] = _numero_pos(fugas[k], f"escudo.fugas.{k}")
                else:
                    out["fugas"][k] = _entero_pos(fugas[k], f"escudo.fugas.{k}", minimo)

    if "zombis" in crudo:
        z_lista = crudo["zombis"]
        if not isinstance(z_lista, list):
            raise ValueError("escudo.zombis: debe ser una lista")
        z_out = []
        for i, item in enumerate(z_lista):
            cz = f"escudo.zombis[{i}]"
            if not isinstance(item, dict):
                raise ValueError(f"{cz}: debe ser un objeto")
            for k in item:
                if k not in CLAVES_ZOMBI:
                    raise ValueError(f"{cz}.{k}: clave desconocida")
            if "nombre" not in item or "min_s" not in item:
                raise ValueError(f"{cz}: faltan 'nombre' o 'min_s'")
            regla: dict[str, Any] = {
                "nombre": _texto_no_vacio(item["nombre"], f"{cz}.nombre"),
                "min_s": _entero_pos(item["min_s"], f"{cz}.min_s", 1),
            }
            if "sin_cpu" in item:
                regla["sin_cpu"] = _bool_estricto(item["sin_cpu"], f"{cz}.sin_cpu")
            for k in ("cmdline_contiene", "ruta_contiene"):
                if k in item:
                    regla[k] = _texto_no_vacio(item[k], f"{cz}.{k}")
            z_out.append(regla)
        out["zombis"] = z_out

    if "nunca_matar" in crudo:
        nm = crudo["nunca_matar"]
        if not isinstance(nm, dict):
            raise ValueError("escudo.nunca_matar: debe ser un objeto")
        for k in nm:
            if k not in DEFECTO["nunca_matar"]:
                raise ValueError(f"escudo.nunca_matar.{k}: clave desconocida")
        for k in ("nombres", "cmdline_contiene"):
            if k in nm:
                if not isinstance(nm[k], list):
                    raise ValueError(f"escudo.nunca_matar.{k}: debe ser una lista")
                out["nunca_matar"][k] = [
                    _texto_no_vacio(x, f"escudo.nunca_matar.{k}[{i}]") for i, x in enumerate(nm[k])
                ]
        if "puertos" in nm:
            if not isinstance(nm["puertos"], list):
                raise ValueError("escudo.nunca_matar.puertos: debe ser una lista")
            out["nunca_matar"]["puertos"] = [
                _entero_pos(x, f"escudo.nunca_matar.puertos[{i}]", 1) for i, x in enumerate(nm["puertos"])
            ]

    if "tareas" in crudo:
        tar = crudo["tareas"]
        if not isinstance(tar, dict):
            raise ValueError("escudo.tareas: debe ser un objeto")
        for k in tar:
            if k not in DEFECTO["tareas"]:
                raise ValueError(f"escudo.tareas.{k}: clave desconocida")
        for k in ("prefijos", "nunca"):
            if k in tar:
                if not isinstance(tar[k], list):
                    raise ValueError(f"escudo.tareas.{k}: debe ser una lista")
                out["tareas"][k] = [_texto_no_vacio(x, f"escudo.tareas.{k}[{i}]") for i, x in enumerate(tar[k])]

    if "wifi" in crudo:
        wf = crudo["wifi"]
        if not isinstance(wf, dict):
            raise ValueError("escudo.wifi: debe ser un objeto")
        for k in wf:
            if k not in DEFECTO["wifi"]:
                raise ValueError(f"escudo.wifi.{k}: clave desconocida")
        for k in ("eventos", "ventana_s"):
            if k in wf:
                out["wifi"][k] = _entero_pos(wf[k], f"escudo.wifi.{k}", 1)

    return out


def _cfg_efectiva(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not cfg:
        return copy.deepcopy(DEFECTO)
    if all(k in cfg for k in ("fugas", "zombis", "nunca_matar", "tareas", "wifi", "interruptores")):
        return cfg
    return validar_escudo(cfg)


# --------------------------------------------------------------------------- parentesco, protección y árboles

def _mapa_procs(foto: Foto) -> dict[int, Proc]:
    return {p.pid: p for p in foto.procs}


def _padre_valido(hijo: Proc, por_pid: dict[int, Proc]) -> Proc | None:
    if hijo.ppid <= 0 or hijo.ppid == hijo.pid:
        return None
    padre = por_pid.get(hijo.ppid)
    if padre is None:
        return None
    # Si el supuesto padre nació después que el hijo, el PID fue reutilizado por otro proceso.
    if padre.creado > hijo.creado:
        return None
    return padre


def cadena_padres(p: Proc, foto: Foto) -> tuple[str, ...]:
    """Nombres de los ancestros vivos de `p` en `foto` (desde el padre inmediato hacia la raíz)."""
    por_pid = _mapa_procs(foto)
    nombres: list[str] = []
    vistos = {p.pid}
    actual = p
    while True:
        padre = _padre_valido(actual, por_pid)
        if padre is None or padre.pid in vistos:
            break
        vistos.add(padre.pid)
        nombres.append(padre.nombre)
        actual = padre
    return tuple(nombres)


def _ancestros_de_pid(pid_objetivo: int, foto: Foto) -> set[int]:
    por_pid = _mapa_procs(foto)
    res: set[int] = set()
    if pid_objetivo <= 0:
        return res
    res.add(pid_objetivo)
    actual = por_pid.get(pid_objetivo)
    while actual is not None:
        padre = _padre_valido(actual, por_pid)
        if padre is None or padre.pid in res:
            break
        res.add(padre.pid)
        actual = padre
    return res


def huerfano(p: Proc, foto: Foto) -> bool:
    """True si su `ppid` no está en la foto o si el proceso con ese pid se creó DESPUÉS que `p`."""
    return _padre_valido(p, _mapa_procs(foto)) is None


def arbol(p: Proc, foto: Foto) -> list[Proc]:
    """`p` y todos sus descendientes válidos (guardando contra PID reutilizado y ciclos)."""
    por_pid = _mapa_procs(foto)
    hijos_por_ppid: dict[int, list[Proc]] = {}
    for proc in foto.procs:
        padre = _padre_valido(proc, por_pid)
        if padre is not None:
            hijos_por_ppid.setdefault(padre.pid, []).append(proc)

    resultado: list[Proc] = []
    visitados: set[int] = set()
    cola = [p]
    while cola:
        actual = cola.pop(0)
        if actual.pid in visitados:
            continue
        visitados.add(actual.pid)
        resultado.append(actual)
        for h in hijos_por_ppid.get(actual.pid, ()):
            if h.pid not in visitados:
                cola.append(h)
    return resultado


def _calza_nombre(nombre_proc: str, patron: str) -> bool:
    n = nombre_proc.lower()
    p = patron.lower()
    if fnmatch.fnmatchcase(n, p):
        return True
    if n.endswith(".exe") and fnmatch.fnmatchcase(n[:-4], p):
        return True
    return False


def protegido(p: Proc, foto: Foto, cfg: dict[str, Any] | None, pid_propio: int) -> str | None:
    """Devuelve el motivo si `p` NO se puede matar, o `None` si no está protegido."""
    c = _cfg_efectiva(cfg)
    if p.pid == pid_propio:
        return "proceso propio de VIGÍA"
    if p.pid in _ancestros_de_pid(pid_propio, foto):
        return "ancestro de VIGÍA"

    nm = c.get("nunca_matar", DEFECTO["nunca_matar"])
    for pat in nm.get("nombres", ()):
        if _calza_nombre(p.nombre, pat):
            return f"nombre protegido ({pat})"

    cmd_low = (p.cmdline or "").lower()
    for marca in nm.get("cmdline_contiene", ()):
        if marca.lower() in cmd_low:
            return f"cmdline protegido ({marca})"

    puertos_prot = set(nm.get("puertos", ()))
    if puertos_prot and p.puertos:
        inter = puertos_prot.intersection(p.puertos)
        if inter:
            puerto = sorted(inter)[0]
            return f"puerto protegido ({puerto})"

    return None


# --------------------------------------------------------------------------- fugas, zombis, MCP y freno

def _limite_individual_bytes(p: Proc, cfg_fugas: dict[str, Any]) -> int | None:
    """Devuelve el límite individual en bytes si `p` es candidato de fuga, o `None` si no es candidato."""
    limites_raw = cfg_fugas.get("limites_gb", DEFECTO["fugas"]["limites_gb"])
    limites = {k.lower(): float(v) for k, v in limites_raw.items()}
    nom = p.nombre.lower()
    nom_exe = nom if nom.endswith(".exe") else f"{nom}.exe"

    # python.exe solo es candidato de fuga si su cmdline contiene pytest
    if nom_exe == "python.exe":
        if "pytest" not in (p.cmdline or "").lower():
            return None
        lim_gb = limites.get("python.exe", limites.get("pytest.exe", 20.0))
        return int(lim_gb * GB)

    # chrome.exe / chromium.exe solo si su ruta o cmdline contiene ms-playwright
    if nom_exe in ("chrome.exe", "chromium.exe"):
        ruta_completa = f"{p.exe} {p.cmdline} {p.cwd}".lower()
        if "ms-playwright" not in ruta_completa:
            return None
        lim_gb = limites.get(nom_exe, limites.get("chrome-headless-shell.exe", 6.0))
        return int(lim_gb * GB)

    if nom in limites:
        return int(limites[nom] * GB)
    if nom_exe in limites:
        return int(limites[nom_exe] * GB)
    return None


def _proteccion_en_arbol(p: Proc, foto: Foto, cfg: dict[str, Any], pid_propio: int) -> tuple[str | None, list[Proc]]:
    rama = arbol(p, foto)
    motivo_propio = protegido(p, foto, cfg, pid_propio)
    if motivo_propio:
        return motivo_propio, rama
    for desc in rama[1:]:
        mot_desc = protegido(desc, foto, cfg, pid_propio)
        if mot_desc:
            return f"hijo protegido en árbol ({desc.nombre} pid={desc.pid}: {mot_desc})", rama
    return None, rama


def fugas(foto: Foto, anterior: Foto | None, cfg: dict[str, Any] | None, pid_propio: int) -> list[Hallazgo]:
    """Detecta fugas individuales (1 lectura) y por commit global alto (2 lecturas consecutivas)."""
    c = _cfg_efectiva(cfg)
    cfg_fugas = c["fugas"]
    limites_raw = cfg_fugas.get("limites_gb", DEFECTO["fugas"]["limites_gb"])
    umbral_protegido_bytes = int(max((float(v) for v in limites_raw.values()), default=20.0) * GB)

    hallazgos: list[Hallazgo] = []
    pids_marcados: set[int] = set()

    # a) Fuga individual
    for p in foto.procs:
        lim_bytes = _limite_individual_bytes(p, cfg_fugas)
        mot_prot = protegido(p, foto, c, pid_propio)
        if lim_bytes is not None:
            if p.privado < lim_bytes:
                continue
        elif mot_prot is not None and p.privado >= umbral_protegido_bytes:
            lim_bytes = umbral_protegido_bytes
        else:
            continue

        mot_arbol, rama = _proteccion_en_arbol(p, foto, c, pid_propio)
        gb_priv = round(p.privado / GB, 2)
        lim_gb = round(lim_bytes / GB, 2)
        padres = cadena_padres(p, foto)
        if mot_arbol is not None:
            hallazgos.append(
                Hallazgo(
                    codigo="FUGA_MEMORIA",
                    accion="ALERTAR",
                    motivo=f"{p.nombre} (pid {p.pid}) usa {gb_priv} GB (>= {lim_gb} GB) pero está protegido: {mot_arbol}",
                    que_hacer=f"Revisa a mano {p.nombre} (pid {p.pid}, {gb_priv} GB); el escudo no lo mata ({mot_arbol}).",
                    proc=p,
                    arbol_pids=tuple(x.pid for x in rama),
                    padres=padres,
                    interruptor=None,
                )
            )
        else:
            pids_marcados.add(p.pid)
            hallazgos.append(
                Hallazgo(
                    codigo="FUGA_MEMORIA",
                    accion="MATAR",
                    motivo=f"{p.nombre} (pid {p.pid}) usa {gb_priv} GB privados (límite {lim_gb} GB)",
                    que_hacer=QUE_HACER_ESCUDO["FUGA_MEMORIA"],
                    proc=p,
                    arbol_pids=tuple(x.pid for x in rama),
                    padres=padres,
                    interruptor="matar_fugas",
                )
            )

    # b) Commit global >= commit_pct_ram % de ram_total en ESTA foto y en la ANTERIOR
    pct = float(cfg_fugas.get("commit_pct_ram", 90)) / 100.0
    actual_alto = foto.ram_total > 0 and foto.commit_usado >= foto.ram_total * pct
    anterior_alto = (
        anterior is not None
        and anterior.ram_total > 0
        and anterior.commit_usado >= anterior.ram_total * pct
    )
    if actual_alto and anterior_alto:
        piso_bytes = int(float(cfg_fugas.get("piso_global_gb", 4)) * GB)
        candidatos_globales: list[tuple[Proc, list[Proc]]] = []
        for p in foto.procs:
            if p.pid in pids_marcados:
                continue
            if _limite_individual_bytes(p, cfg_fugas) is None or p.privado < piso_bytes:
                continue
            mot_arbol, rama = _proteccion_en_arbol(p, foto, c, pid_propio)
            if mot_arbol is None:
                candidatos_globales.append((p, rama))

        if candidatos_globales:
            elegido, rama = max(candidatos_globales, key=lambda par: par[0].privado)
            gb_priv = round(elegido.privado / GB, 2)
            commit_gb = round(foto.commit_usado / GB, 1)
            ram_gb = round(foto.ram_total / GB, 1)
            hallazgos.append(
                Hallazgo(
                    codigo="FUGA_MEMORIA",
                    accion="MATAR",
                    motivo=(
                        f"commit global alto ({commit_gb}/{ram_gb} GB) en 2 lecturas; "
                        f"mayor candidato {elegido.nombre} (pid {elegido.pid}, {gb_priv} GB)"
                    ),
                    que_hacer=QUE_HACER_ESCUDO["FUGA_MEMORIA"],
                    proc=elegido,
                    arbol_pids=tuple(x.pid for x in rama),
                    padres=cadena_padres(elegido, foto),
                    interruptor="matar_fugas",
                )
            )
        elif not pids_marcados:
            top3 = sorted(foto.procs, key=lambda x: x.privado, reverse=True)[:3]
            resumen_top3 = ", ".join(f"{x.nombre} (pid {x.pid}: {round(x.privado / GB, 2)} GB)" for x in top3)
            commit_gb = round(foto.commit_usado / GB, 1)
            ram_gb = round(foto.ram_total / GB, 1)
            hallazgos.append(
                Hallazgo(
                    codigo="COMMIT_ALTO",
                    accion="ALERTAR",
                    motivo=f"commit global en {commit_gb}/{ram_gb} GB sin candidato matable >= {cfg_fugas.get('piso_global_gb', 4)} GB. Top 3: {resumen_top3}",
                    que_hacer=QUE_HACER_ESCUDO["COMMIT_ALTO"],
                    proc=top3[0] if top3 else None,
                    datos={"top3": [{"pid": x.pid, "nombre": x.nombre, "privado": x.privado} for x in top3]},
                )
            )

    return hallazgos


def zombis(foto: Foto, anterior: Foto | None, cfg: dict[str, Any] | None, pid_propio: int) -> list[Hallazgo]:
    """Detecta procesos huérfanos que cumplen las reglas de `cfg['zombis']`."""
    c = _cfg_efectiva(cfg)
    reglas_zombi = c.get("zombis", DEFECTO["zombis"])
    ant_por_pid: dict[int, Proc] = {}
    if anterior is not None:
        for pa in anterior.procs:
            ant_por_pid[pa.pid] = pa

    hallazgos: list[Hallazgo] = []
    vistos: set[int] = set()

    for regla in reglas_zombi:
        nom_regla = str(regla.get("nombre", "")).lower()
        min_s = float(regla.get("min_s", 300))
        exige_sin_cpu = bool(regla.get("sin_cpu", False))
        cmd_sub = str(regla.get("cmdline_contiene", "")).lower()
        ruta_sub = str(regla.get("ruta_contiene", "")).lower().replace("/", "\\")

        for p in foto.procs:
            if p.pid in vistos:
                continue
            if not _calza_nombre(p.nombre, nom_regla):
                continue
            if cmd_sub and cmd_sub not in (p.cmdline or "").lower():
                continue
            if ruta_sub:
                combinada = f"{p.cmdline} {p.exe} {p.cwd}".lower().replace("/", "\\")
                if ruta_sub not in combinada:
                    continue
            # Debe ser huérfano (para chrome-headless-shell.exe solo la raíz huérfana pasa huerfano())
            if not huerfano(p, foto):
                continue
            edad_s = foto.ahora - p.creado
            if edad_s < min_s:
                continue
            if exige_sin_cpu:
                if anterior is None:
                    continue
                pa = ant_por_pid.get(p.pid)
                if pa is not None and abs(pa.creado - p.creado) <= 1.0:
                    if p.cpu_s > pa.cpu_s:
                        continue
                elif p.cpu_s > 0.0:
                    continue

            mot_arbol, rama = _proteccion_en_arbol(p, foto, c, pid_propio)
            if mot_arbol is not None:
                continue
            vistos.add(p.pid)
            for desc in rama:
                vistos.add(desc.pid)
            hallazgos.append(
                Hallazgo(
                    codigo="ZOMBI",
                    accion="MATAR",
                    motivo=f"zombi huérfano {p.nombre} (pid {p.pid}, edad {int(edad_s)} s)",
                    que_hacer=QUE_HACER_ESCUDO["ZOMBI"],
                    proc=p,
                    arbol_pids=tuple(x.pid for x in rama),
                    padres=cadena_padres(p, foto),
                    interruptor="matar_zombis",
                )
            )

    return hallazgos


def mcp_huerfanos(foto: Foto) -> list[Hallazgo]:
    """`servidor_mcp_gpt.py` huérfanos -> solo alerta, nunca MATAR. Varios con padre vivo = normal."""
    hallazgos: list[Hallazgo] = []
    for p in foto.procs:
        if "servidor_mcp_gpt.py" not in (p.cmdline or "").lower():
            continue
        if huerfano(p, foto):
            edad_s = max(0, int(foto.ahora - p.creado))
            hallazgos.append(
                Hallazgo(
                    codigo="MCP_HUERFANO",
                    accion="ALERTAR",
                    motivo=f"servidor_mcp_gpt.py huérfano (pid {p.pid}, edad {edad_s} s)",
                    que_hacer=QUE_HACER_ESCUDO["MCP_HUERFANO"],
                    proc=p,
                    arbol_pids=(p.pid,),
                    padres=cadena_padres(p, foto),
                    interruptor=None,
                )
            )
    return hallazgos


def freno(muertes_recientes: list[float] | tuple[float, ...], cfg: dict[str, Any] | None, ahora: float) -> bool:
    """True si ya se alcanzó `tope_muertes` dentro de `tope_ventana_s`."""
    c = _cfg_efectiva(cfg)
    tope = int(c["fugas"].get("tope_muertes", 3))
    ventana = float(c["fugas"].get("tope_ventana_s", 600))
    recientes = [t for t in muertes_recientes if 0 <= ahora - t <= ventana]
    return len(recientes) >= tope


# --------------------------------------------------------------------------- sanitización de secretos

_RE_AUTH_BEARER = re.compile(
    r"(?i)(\bauthorization(?:\s*[:=]\s*|\s+)bearer(?:\s*[:=]\s*|\s+))([^\s\"']+|\"[^\"]*\"|'[^']*')"
)
_RE_SECRETO = re.compile(
    r"(?i)(\b[a-z0-9_.-]*(?:key|token|secret|password|authorization|bearer))(\s*[:=]\s*|\s+)(?!bearer\b)([^\s\"']+|\"[^\"]*\"|'[^']*')"
)


def ocultar_secretos(cmdline: str) -> str:
    """Reemplaza por `***` el valor que sigue a key/token/secret/password/authorization/bearer y corta a 500."""
    if not cmdline:
        return ""
    texto = _RE_AUTH_BEARER.sub(r"\1***", str(cmdline))
    texto = _RE_SECRETO.sub(r"\1\2***", texto)
    return texto[:500]
