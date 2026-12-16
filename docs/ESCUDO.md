# Escudo de Host Windows (`vigia.escudo`, F7)

El módulo `vigia.escudo` protege el host Windows frente a fugas de memoria comprometida, procesos huérfanos de pruebas/búsqueda, reversión de candados de energía en corriente, tareas programadas rotas (`0x8007010B` / ruta inexistente) y eventos críticos de disco (`Ntfs` / `disk`) o tormentas de roaming Wi-Fi (`Netwtw10`).

Opera de forma 100 % determinista (cero gasto de tokens IA) dentro del proceso de VIGÍA mediante el hilo vigilado `escudo-host`.

---

## 1. Diagnóstico en Solo Lectura (sin tocar el host ni `estado/`)

```powershell
python -m vigia.escudo diagnostico --config proyectos.json
```

Toma una foto instantánea de procesos/memoria (`sonda.tomar_foto`) y una lectura profunda (`profunda.leer`), evalúa todas las reglas y muestra en consola qué haría, sin matar procesos, sin cambiar energía/tareas y sin escribir en `estado/` (incluso si los interruptores estuvieran en `true`).

---

## 2. Configuración en `proyectos.json`

Sin el bloque `"escudo"` (o con `"encendido": false`), el hilo no se levanta.
Los 4 interruptores de acción nacen apagados (`false`) por defecto (modo observación del escudo):

```json
"escudo": {
  "encendido": true,
  "rapida_s": 90,
  "profunda_s": 1800,
  "interruptores": {
    "matar_fugas": false,
    "matar_zombis": false,
    "reaplicar_energia": false,
    "deshabilitar_tareas": false
  }
}
```

---

## 3. Archivos de Estado y Evidencia Forense

Cuando el escudo corre dentro del lazo de VIGÍA, escribe en `carpeta_estado`:
- `escudo-forense.jsonl`: bitácora forense por hallazgo (con secretos redactados vía `ocultar_secretos` y recortados a 500 caracteres).
- `escudo.json`: último `RecordId` leído del registro `System`, marcas de realerta y ventana de muertes recientes.
- `escudo-latido.txt`: hora, commit usado / RAM total en GB, total de procesos y hallazgos de la última foto.
- `ESTADO.md`: línea `Escudo: <encendido|apagado> · foto hh:mm · commit N/128 GB · K hallazgos · interruptores: …`.

---

## 4. Códigos de Alerta en `ALERTAS.md`

| Código | Causa | Acción del escudo (con interruptor encendido) |
| :--- | :--- | :--- |
| `FUGA_MEMORIA` | Proceso candidato supera su límite individual o es el mayor en commit global alto sostenido | `matar_fugas`: termina el árbol sino hay procesos protegidos |
| `COMMIT_ALTO` | Commit global >= `commit_pct_ram` % en 2 lecturas sin candidato matable >= `piso_global_gb` | Solo alerta con el top 3 de procesos |
| `ZOMBI` | Proceso huérfano (`rg.exe`, `chrome-headless-shell.exe`, `fixture_server.py` en `Temp`) supera su edad sin CPU | `matar_zombis`: termina el árbol |
| `MCP_HUERFANO` | `servidor_mcp_gpt.py` sin padre vivo | Solo alerta (nunca mata) |
| `DISCO` | Evento `Ntfs` (7, 50, 55, o 98 nivel 2/3) o `disk` (7, 51, 153) | Solo alerta (1 por unidad/ID cada `realerta_s`) |
| `WIFI` | Más de `wifi.eventos` eventos `Netwtw10` 7003/7021 en `wifi.ventana_s` | Solo alerta (cada `realerta_s`) |
| `APAGON` | `Kernel-Power` 41 o `EventLog` 6008 | Solo alerta |
| `MEMORIA_AGOTADA` | `Resource-Exhaustion-Detector` 2004 | Solo alerta |
| `REGISTRO_VACIADO` | `EventLog` 104 | Solo alerta |
| `ENERGIA` | Candado de energía en AC distinto de `0` | `reaplicar_energia`: reaplica `0` con `powercfg` |
| `TAREA_ROTA` | Tarea habilitada con `2147942667` o ruta ausente | `deshabilitar_tareas`: deshabilita con `schtasks /Disable` (salvo `tareas.nunca`) |
| `ESCUDO_FRENADO` | Se alcanzó `tope_muertes` dentro de `tope_ventana_s` | Deja de matar hasta que se vacíe la ventana |
| `ESCUDO_SIN_SONDA` | `psutil` no disponible | Alerta una sola vez |
| `ESCUDO_SIN_PERMISO` | `powercfg` o `schtasks` falló por falta de administrador | Alerta con el comando exacto a ejecutar como administrador |
| `ESCUDO_DETENIDO` | El hilo `escudo-host` murió por error inesperado | Reintenta cada 30 s y escribe `RESUELTA` al recuperarse |
