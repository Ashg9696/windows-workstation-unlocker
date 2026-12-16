"""Guardia profunda del escudo de host: eventos de Windows, energía y tareas programadas (CONTRATO.md §16, F7)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable

from . import reglas
from .reglas import QUE_HACER_ESCUDO, Hallazgo

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

CANDADOS_ENERGIA: tuple[tuple[str, str, str], ...] = (
    ("standby-timeout-ac", "SUB_SLEEP", "STANDBYIDLE"),
    ("hibernate-timeout-ac", "SUB_SLEEP", "HIBERNATEIDLE"),
    ("disk-timeout-ac", "SUB_DISK", "DISKIDLE"),
    ("video-timeout-ac", "SUB_VIDEO", "VIDEOIDLE"),
    ("usb-selective-suspend-ac", "2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"),
    ("pcie-aspm-ac", "SUB_PCIEXPRESS", "ASPM"),
)

CANDADOS_POR_NOMBRE: dict[str, tuple[str, str]] = {
    nombre: (sub, ajuste) for nombre, sub, ajuste in CANDADOS_ENERGIA
}

RESULTADO_DIRECTORIO_INVALIDO = (2147942667, -2147024629)
_RE_HEX = re.compile(r"0x[0-9a-fA-F]+")
_RE_UNIDAD = re.compile(r"\b([A-Z]):")
_RE_RUTA_ABS = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def parsear_powercfg_ac(salida: str) -> int | None:
    """Extrae el valor en corriente (AC) de `powercfg /query`: es la PENÚLTIMA línea con `0x`
    (la última corresponde a batería/DC), sin depender del idioma de Windows."""
    lineas_hex = [ln.strip() for ln in (salida or "").splitlines() if _RE_HEX.search(ln)]
    if len(lineas_hex) < 2:
        return None
    m = _RE_HEX.search(lineas_hex[-2])
    if not m:
        return None
    try:
        return int(m.group(0), 16)
    except ValueError:
        return None


def construir_script_powershell(ultimo_record_id: int | None, prefijos: list[str] | tuple[str, ...]) -> str:
    """Construye el script único de PowerShell para leer eventos de System y tareas programadas de la raíz."""
    prefijos_json = json.dumps(list(prefijos))
    if ultimo_record_id is not None and int(ultimo_record_id) > 0:
        filtro_tiempo = f"$recMin = {int(ultimo_record_id)}; $usarRec = $true"
    else:
        filtro_tiempo = "$desde = (Get-Date).AddHours(-2); $usarRec = $false"

    return f"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
{filtro_tiempo}
$proveedores = @(
    'Ntfs', 'Microsoft-Windows-Ntfs', 'disk', 'Netwtw10', 'Tcpip',
    'Microsoft-Windows-Kernel-Power', 'EventLog', 'Microsoft-Windows-Eventlog',
    'Microsoft-Windows-Resource-Exhaustion-Detector'
)
$ids = @(7, 41, 50, 51, 55, 98, 104, 153, 2004, 4231, 4266, 6008, 7003, 7021)
$hash = @{{ LogName = 'System'; Id = $ids }}
if (-not $usarRec) {{ $hash['StartTime'] = $desde }}
$rawEv = Get-WinEvent -FilterHashtable $hash -MaxEvents 400 2>$null
$eventos = @()
foreach ($e in $rawEv) {{
    if ($usarRec -and $e.RecordId -le $recMin) {{ continue }}
    $p = [string]$e.ProviderName
    $id = [int]$e.Id
    $msg = [string]$e.Message
    if ($msg.Length -gt 300) {{ $msg = $msg.Substring(0, 300) }}
    $utc = [double]([DateTimeOffset]$e.TimeCreated.ToUniversalTime()).ToUnixTimeMilliseconds() / 1000.0
    $eventos += @{{
        id_registro = [int]$e.RecordId
        utc = $utc
        proveedor = $p
        id = $id
        nivel = [int]$e.Level
        texto = $msg
    }}
}}
$prefijos = ConvertFrom-Json '{prefijos_json}'
$tareas = @()
$rawTasks = Get-ScheduledTask -TaskPath '\\' 2>$null
foreach ($t in $rawTasks) {{
    $tn = [string]$t.TaskName
    $calza = $false
    foreach ($pf in $prefijos) {{
        if ($tn.StartsWith([string]$pf, [System.StringComparison]::OrdinalIgnoreCase)) {{ $calza = $true; break }}
    }}
    if (-not $calza) {{ continue }}
    $info = Get-ScheduledTaskInfo -TaskName $tn -TaskPath '\\' 2>$null
    $res = if ($null -ne $info -and $null -ne $info.LastTaskResult) {{ [int64]$info.LastTaskResult }} else {{ 0 }}
    $act = $t.Actions | Select-Object -First 1
    $exeRaw = if ($act -and $act.Execute) {{ [Environment]::ExpandEnvironmentVariables([string]$act.Execute).Trim('"') }} else {{ '' }}
    $wdRaw = if ($act -and $act.WorkingDirectory) {{ [Environment]::ExpandEnvironmentVariables([string]$act.WorkingDirectory).Trim('"') }} else {{ '' }}
    $exeOk = $true
    if ($exeRaw -match '^(?:[A-Za-z]:[\\\\/]|\\\\\\\\)') {{
        $exeOk = [bool](Test-Path -LiteralPath $exeRaw)
    }}
    $wdOk = $true
    if ($wdRaw -ne '') {{
        $wdOk = [bool](Test-Path -LiteralPath $wdRaw)
    }}
    $tareas += @{{
        nombre = $tn
        estado = [string]$t.State
        resultado = $res
        ejecutable = $exeRaw
        carpeta = $wdRaw
        ejecutable_existe = $exeOk
        carpeta_existe = $wdOk
    }}
}}
@{{ eventos = $eventos; tareas = $tareas }} | ConvertTo-Json -Depth 5 -Compress
""".strip()


def _correr_proceso(argv: list[str], timeout_s: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        creationflags=CREATE_NO_WINDOW,
    )


def leer(
    estado: dict[str, Any] | int | None = None,
    cfg: dict[str, Any] | None = None,
    ejecutor: Callable[[list[str], int], subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """Ejecuta UNA llamada a PowerShell oculto (eventos + tareas) y 5 llamadas directas a `powercfg /query`."""
    c = reglas._cfg_efectiva(cfg)
    run_fn = ejecutor or _correr_proceso
    if isinstance(estado, int):
        ultimo_id: int | None = estado
    elif isinstance(estado, dict):
        ultimo_id = estado.get("ultimo_record_id")
    else:
        ultimo_id = None

    prefijos = c.get("tareas", {}).get("prefijos", reglas.DEFECTO["tareas"]["prefijos"])
    script = construir_script_powershell(ultimo_id, prefijos)
    res_ps = run_fn(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], 60)
    eventos: list[dict[str, Any]] = []
    tareas: list[dict[str, Any]] = []
    if res_ps.returncode == 0 and (res_ps.stdout or "").strip():
        try:
            doc = json.loads(res_ps.stdout.strip())
            if isinstance(doc, dict):
                ev_raw = doc.get("eventos") or []
                ta_raw = doc.get("tareas") or []
                eventos = [ev_raw] if isinstance(ev_raw, dict) else list(ev_raw)
                tareas = [ta_raw] if isinstance(ta_raw, dict) else list(ta_raw)
        except ValueError:
            pass

    energia: dict[str, int | None] = {}
    for nombre, sub, ajuste in CANDADOS_ENERGIA:
        res_pw = run_fn(["powercfg.exe", "/query", "SCHEME_CURRENT", sub, ajuste], 15)
        energia[nombre] = parsear_powercfg_ac(res_pw.stdout) if res_pw.returncode == 0 else None

    return {"eventos": eventos, "tareas": tareas, "energia": energia}


def _normalizar_ruta_tarea(t: dict[str, Any]) -> tuple[bool, bool]:
    exe_ok = t.get("ejecutable_existe")
    if exe_ok is None:
        exe = os.path.expandvars(str(t.get("ejecutable") or "")).strip('"')
        exe_ok = os.path.exists(exe) if _RE_RUTA_ABS.match(exe) else True
    carp_ok = t.get("carpeta_existe")
    if carp_ok is None:
        carp = os.path.expandvars(str(t.get("carpeta") or "")).strip('"')
        carp_ok = os.path.exists(carp) if carp else True
    return bool(exe_ok), bool(carp_ok)


def evaluar(
    datos: dict[str, Any],
    estado: dict[str, Any],
    cfg: dict[str, Any] | None,
    ahora: float,
) -> list[Hallazgo]:
    """Evalúa de forma pura los datos leídos por `leer()`. Actualiza en `estado` el último `RecordId` y las marcas de realerta."""
    c = reglas._cfg_efectiva(cfg)
    realerta_s = float(c.get("realerta_s", 21600))
    alertas_dadas: dict[str, float] = estado.setdefault("alertas", {})
    hallazgos: list[Hallazgo] = []

    eventos = sorted(datos.get("eventos") or [], key=lambda x: (int(x.get("id_registro") or 0), float(x.get("utc") or 0.0)))
    max_rec = int(estado.get("ultimo_record_id") or 0)
    wifi_timestamps: list[float] = []

    for ev in eventos:
        rec_id = int(ev.get("id_registro") or 0)
        if rec_id > max_rec:
            max_rec = rec_id
        prov = str(ev.get("proveedor") or "").lower()
        ev_id = int(ev.get("id") or 0)
        nivel = int(ev.get("nivel") if ev.get("nivel") is not None else 4)
        texto = str(ev.get("texto") or "")[:300]
        utc = float(ev.get("utc") if ev.get("utc") is not None else ahora)

        # 1) DISCO: Ntfs 7/50/55, disk 7/51/153, y Ntfs 98 SOLO con nivel 2 o 3 (o 1 crítico)
        es_ntfs = prov in ("ntfs", "microsoft-windows-ntfs")
        es_disk = prov == "disk"
        es_disco = (
            (es_ntfs and ev_id in (7, 50, 55))
            or (es_ntfs and ev_id == 98 and nivel in (1, 2, 3))
            or (es_disk and ev_id in (7, 51, 153))
        )
        if es_disco:
            m_uni = _RE_UNIDAD.search(texto)
            letra = m_uni.group(1) if m_uni else "?"
            unidad_txt = f"{letra}:" if letra != "?" else "?"
            clave_disco = f"DISCO:{letra}:{ev_id}"
            clave_alt = f"DISCO:{unidad_txt}:{ev_id}"
            ult = alertas_dadas.get(clave_disco, alertas_dadas.get(clave_alt))
            if ult is None or (ahora - float(ult)) >= realerta_s:
                alertas_dadas[clave_disco] = ahora
                alertas_dadas[clave_alt] = ahora
                hallazgos.append(
                    Hallazgo(
                        codigo="DISCO",
                        accion="ALERTAR",
                        motivo=f"{ev.get('proveedor', 'Disco')} ID {ev_id} en unidad {unidad_txt}: {texto}",
                        que_hacer=f"Revisa el cable o el dock de {unidad_txt} y no dejes trabajo en esa unidad.",
                        datos={"unidad": letra, "unidad_con_puntos": unidad_txt, "id": ev_id, "nivel": nivel, "id_registro": rec_id},
                    )
                )
            continue

        # 2) WIFI: acumula eventos Netwtw10 7003 / 7021
        if "netwtw" in prov and ev_id in (7003, 7021):
            wifi_timestamps.append(utc)
            continue

        # 3) APAGON: Kernel-Power 41 o EventLog 6008
        if ("kernel-power" in prov and ev_id == 41) or ("eventlog" in prov and ev_id == 6008):
            hallazgos.append(
                Hallazgo(
                    codigo="APAGON",
                    accion="ALERTAR",
                    motivo=f"Apagado o reinicio inesperado ({ev.get('proveedor')} ID {ev_id}): {texto}",
                    que_hacer=QUE_HACER_ESCUDO["APAGON"],
                    datos={"id": ev_id, "id_registro": rec_id},
                )
            )
            continue

        # 4) MEMORIA_AGOTADA: Resource-Exhaustion-Detector 2004
        if ("resource-exhaustion" in prov or ev_id == 2004) and ev_id == 2004:
            hallazgos.append(
                Hallazgo(
                    codigo="MEMORIA_AGOTADA",
                    accion="ALERTAR",
                    motivo=f"Agotamiento de memoria virtual (ID 2004): {texto}",
                    que_hacer=QUE_HACER_ESCUDO["MEMORIA_AGOTADA"],
                    datos={"id": 2004, "texto": texto, "id_registro": rec_id},
                )
            )
            continue

        # 5) REGISTRO_VACIADO: EventLog 104
        if "eventlog" in prov and ev_id == 104:
            hallazgos.append(
                Hallazgo(
                    codigo="REGISTRO_VACIADO",
                    accion="ALERTAR",
                    motivo=f"El registro System fue vaciado (EventLog ID 104): {texto}",
                    que_hacer=QUE_HACER_ESCUDO["REGISTRO_VACIADO"],
                    datos={"id": 104, "id_registro": rec_id},
                )
            )
            continue

        # 5b) PUERTOS_AGOTADOS: Tcpip 4231 (TCP) / 4266 (UDP)
        if "tcpip" in prov and ev_id in (4231, 4266):
            clave_p = f"PUERTOS:{ev_id}"
            ult_p = alertas_dadas.get(clave_p)
            if ult_p is None or (ahora - float(ult_p)) >= realerta_s:
                alertas_dadas[clave_p] = ahora
                hallazgos.append(
                    Hallazgo(
                        codigo="PUERTOS_AGOTADOS",
                        accion="ALERTAR",
                        motivo=f"Agotamiento de puertos efímeros (Tcpip ID {ev_id}): {texto}",
                        que_hacer=QUE_HACER_ESCUDO["PUERTOS_AGOTADOS"],
                        datos={"id": ev_id, "id_registro": rec_id},
                    )
                )

    if max_rec > 0:
        estado["ultimo_record_id"] = max_rec

    # Evaluar ventana deslizante de WIFI (> wifi.eventos en wifi.ventana_s)
    if wifi_timestamps:
        wifi_timestamps.sort()
        max_ev = int(c["wifi"].get("eventos", 15))
        ventana_s = float(c["wifi"].get("ventana_s", 600))
        mejor = 0
        j = 0
        for i, t_ini in enumerate(wifi_timestamps):
            while j < len(wifi_timestamps) and wifi_timestamps[j] - t_ini <= ventana_s:
                j += 1
            mejor = max(mejor, j - i)
        if mejor > max_ev:
            ult_wifi = alertas_dadas.get("WIFI")
            if ult_wifi is None or (ahora - float(ult_wifi)) >= realerta_s:
                alertas_dadas["WIFI"] = ahora
                hallazgos.append(
                    Hallazgo(
                        codigo="WIFI",
                        accion="ALERTAR",
                        motivo=f"{mejor} eventos Netwtw10 (7003/7021) en <= {int(ventana_s)} s (umbral > {max_ev})",
                        que_hacer=QUE_HACER_ESCUDO["WIFI"],
                        datos={"eventos_en_ventana": mejor, "ventana_s": int(ventana_s)},
                    )
                )

    # 6) ENERGIA: candados con valor distinto de 0
    energia_raw = datos.get("energia") or {}
    if isinstance(energia_raw, dict):
        items_energia = []
        for nombre, val in energia_raw.items():
            sub, ajuste = CANDADOS_POR_NOMBRE.get(nombre, ("SCHEME_CURRENT", nombre))
            items_energia.append((nombre, sub, ajuste, val))
    else:
        items_energia = [
            (
                str(it.get("candado") or it.get("nombre") or ""),
                str(it.get("subgrupo") or CANDADOS_POR_NOMBRE.get(str(it.get("candado") or it.get("nombre") or ""), ("", ""))[0]),
                str(it.get("ajuste") or CANDADOS_POR_NOMBRE.get(str(it.get("candado") or it.get("nombre") or ""), ("", ""))[1]),
                it.get("valor"),
            )
            for it in energia_raw
            if isinstance(it, dict)
        ]

    for nombre, sub, ajuste, val in items_energia:
        if val is not None and int(val) != 0:
            hallazgos.append(
                Hallazgo(
                    codigo="ENERGIA",
                    accion="REAPLICAR",
                    motivo=f"Candado {nombre} ({sub}/{ajuste}) en corriente está en {hex(int(val))} (esperado 0x0)",
                    que_hacer=QUE_HACER_ESCUDO["ENERGIA"],
                    interruptor="reaplicar_energia",
                    datos={"candado": nombre, "subgrupo": sub, "ajuste": ajuste, "valor": int(val)},
                )
            )

    # 7) TAREA: habilitada, resultado == 2147942667 o falta ejecutable o falta carpeta
    nunca_set = {x.lower().lstrip("\\") for x in c["tareas"].get("nunca", ())}
    prefijos_cfg = tuple(x.lower() for x in c["tareas"].get("prefijos", ()))
    a_deshabilitar: list[str] = []
    protegidas_rotas: list[str] = []

    for t in datos.get("tareas") or ():
        if not isinstance(t, dict):
            continue
        nombre_t = str(t.get("nombre") or "").lstrip("\\")
        if not nombre_t:
            continue
        if prefijos_cfg and not nombre_t.lower().startswith(prefijos_cfg):
            continue
        estado_t = str(t.get("estado") if t.get("estado") is not None else "Ready").strip().lower()
        if estado_t in ("disabled", "deshabilitado", "deshabilitada", "2", "false"):
            continue
        res_t = int(t.get("resultado") or 0)
        exe_ok, carp_ok = _normalizar_ruta_tarea(t)
        rota = (res_t in RESULTADO_DIRECTORIO_INVALIDO) or (not exe_ok) or (not carp_ok)
        if not rota:
            continue
        if nombre_t.lower() in nunca_set:
            protegidas_rotas.append(nombre_t)
        else:
            a_deshabilitar.append(nombre_t)

    if a_deshabilitar:
        lista_str = ", ".join(a_deshabilitar)
        hallazgos.append(
            Hallazgo(
                codigo="TAREA_ROTA",
                accion="DESHABILITAR",
                motivo=f"Tarea(s) habilitada(s) rota(s): {lista_str}",
                que_hacer=QUE_HACER_ESCUDO["TAREA_ROTA"],
                interruptor="deshabilitar_tareas",
                datos={"tareas": a_deshabilitar},
            )
        )

    if protegidas_rotas:
        lista_prot = ", ".join(protegidas_rotas)
        hallazgos.append(
            Hallazgo(
                codigo="TAREA_ROTA",
                accion="ALERTAR",
                motivo=f"Tarea(s) protegida(s) en tareas.nunca con fallo o ruta ausente: {lista_prot}",
                que_hacer=f"Revisa a mano la(s) tarea(s) protegida(s) ({lista_prot}); el escudo no las deshabilita.",
                interruptor=None,
                datos={"tareas": protegidas_rotas},
            )
        )

    return hallazgos


def aplicar(
    hallazgo: Hallazgo,
    cfg: dict[str, Any] | None,
    ejecutor: Callable[[list[str], int], subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """Ejecuta `REAPLICAR` (powercfg) o `DESHABILITAR` (schtasks) solo si su interruptor está encendido.
    Devuelve `{ejecutada, ok, detalle, alerta_permiso}`."""
    c = reglas._cfg_efectiva(cfg)
    run_fn = ejecutor or _correr_proceso
    inter = c.get("interruptores", {})

    if hallazgo.accion == "REAPLICAR":
        if not inter.get("reaplicar_energia", False):
            return {"ejecutada": False, "ok": True, "detalle": "interruptor reaplicar_energia apagado", "alerta_permiso": None}
        sub = str(hallazgo.datos.get("subgrupo") or "")
        ajuste = str(hallazgo.datos.get("ajuste") or "")
        candado = str(hallazgo.datos.get("candado") or f"{sub}/{ajuste}")
        cmd_exacto = f"powercfg /setacvalueindex SCHEME_CURRENT {sub} {ajuste} 0 && powercfg /setactive SCHEME_CURRENT"
        r1 = run_fn(["powercfg.exe", "/setacvalueindex", "SCHEME_CURRENT", sub, ajuste, "0"], 15)
        r2 = run_fn(["powercfg.exe", "/setactive", "SCHEME_CURRENT"], 15)
        r3 = run_fn(["powercfg.exe", "/query", "SCHEME_CURRENT", sub, ajuste], 15)
        nuevo_val = parsear_powercfg_ac(r3.stdout) if r3.returncode == 0 else None
        if r1.returncode != 0 or r2.returncode != 0 or nuevo_val != 0:
            alerta = Hallazgo(
                codigo="ESCUDO_SIN_PERMISO",
                accion="ALERTAR",
                motivo=f"No se pudo fijar el candado de energía {candado} en 0 (valor tras intento: {nuevo_val})",
                que_hacer=f"Ejecuta en consola de administrador: {cmd_exacto}",
                datos={"comando": cmd_exacto, "candado": candado},
            )
            return {"ejecutada": True, "ok": False, "detalle": f"falló powercfg ({candado})", "alerta_permiso": alerta}
        return {"ejecutada": True, "ok": True, "detalle": f"candado {candado} reaplicado a 0", "alerta_permiso": None}

    if hallazgo.accion == "DESHABILITAR":
        if not inter.get("deshabilitar_tareas", False):
            return {"ejecutada": False, "ok": True, "detalle": "interruptor deshabilitar_tareas apagado", "alerta_permiso": None}
        nombres: list[str] = list(hallazgo.datos.get("tareas") or ())
        fallidas: list[str] = []
        comandos: list[str] = []
        for tn in nombres:
            tn_ruta = tn if tn.startswith("\\") else f"\\{tn}"
            cmd_str = f'schtasks /Change /TN "{tn_ruta}" /DISABLE'
            r_dis = run_fn(["schtasks.exe", "/Change", "/TN", tn_ruta, "/DISABLE"], 15)
            r_q = run_fn(["schtasks.exe", "/Query", "/TN", tn_ruta, "/FO", "CSV", "/NH"], 15)
            salida_q = (r_q.stdout or "").lower()
            deshabilitada_ok = r_dis.returncode == 0 and (
                "disabled" in salida_q or "deshabilitad" in salida_q or (r_q.returncode == 0 and salida_q == "")
            )
            if not deshabilitada_ok:
                fallidas.append(tn)
                comandos.append(cmd_str)
        if fallidas:
            cmds_txt = " && ".join(comandos)
            alerta = Hallazgo(
                codigo="ESCUDO_SIN_PERMISO",
                accion="ALERTAR",
                motivo=f"No se pudo deshabilitar tarea(s) por permisos: {', '.join(fallidas)}",
                que_hacer=f"Ejecuta en consola de administrador: {cmds_txt}",
                datos={"comando": cmds_txt, "tareas": fallidas},
            )
            return {"ejecutada": True, "ok": False, "detalle": f"falló schtasks en {', '.join(fallidas)}", "alerta_permiso": alerta}
        return {"ejecutada": True, "ok": True, "detalle": f"deshabilitadas: {', '.join(nombres)}", "alerta_permiso": None}

    return {"ejecutada": False, "ok": True, "detalle": "sin acción aplicable", "alerta_permiso": None}
