# VIGÍA — uso en una página

VIGÍA vigila encargos, no escribe código ni llama a ningún modelo. Cada vuelta mide si el agente **vive**, si lo que
entregó está **completo** y, si se detuvo, **por qué** y qué hacer. Las reglas están en `CONTRATO.md`.

## Arrancar en observar (el modo seguro)
```
python -m vigia --config proyectos.json --observar            # lazo continuo
python -m vigia --config proyectos.json --una-vez --observar  # una sola vuelta
```
En observar VIGÍA decide y lo anota (`estado/bitacora.jsonl`, `"ejecutada": false`), y escribe las alertas en
`estado/ALERTAS.md`, pero **no envía mensajes, no crea `_reintentar.json` y no publica en el buzón**. Es el modo por
defecto. Mira `estado/ESTADO.md` (resumen + tabla por proyecto) y `estado/ALERTAS.md`.

## Pasar a actuar
1. Corre observar un buen rato y revisa que las decisiones de la bitácora (`DESPERTAR`, `RECLAMAR_FALTANTE`,
   `PEDIR_REAPERTURA`, `ESCALAR`) sean las que tú harías.
2. Cambia `"modo": "actuar"` en `proyectos.json`, o pasa `--actuar` (la bandera manda sobre la config).
3. Cada proyecto tiene sus interruptores (`despertar`, `reabrir_despacho`); con uno apagado VIGÍA **escala** (te avisa)
   en vez de actuar. Un proyecto no declarado (`sin-proyecto`) nace con todos apagados.
4. Pausa total: crea cualquiera de los archivos de `pausas` del proyecto. Mientras exista, VIGÍA no despierta a nadie.

## Dejarlo corriendo solo
`.\instalar-tarea.ps1` registra la tarea "VIGIA-vigilante": cada 5 min mira `estado/vigia-latido.txt` y, si tiene más de
3 min, relanza VIGÍA con el modo guardado en la config. `.\instalar-tarea.ps1 -Desinstalar` la quita. La instalas tú.
**Para reiniciar VIGÍA** (cambios de código) detén solo su proceso, sin `taskkill /T`: ver el README. Los agentes que VIGÍA
lanza o despierta quedan desacoplados de su proceso (`vigia/desacoplar.py`).

## Agregar un proyecto
**No hace falta declararlo.** Con `encargos_raiz` en la config, cada subcarpeta de `encargos/` es un proyecto: el
coordinador crea `encargos/<su-proyecto>/` y deja ahí sus encargos. Nace con `interruptores_por_defecto` (todo apagado:
VIGÍA mide y avisa, no despierta). Solo se declara un proyecto para darle otras fuentes o encenderle interruptores:

En `proyectos.json`, bajo `proyectos`, una entrada con `raiz`, `fuentes` (`cola-despachador`, `carpeta-encargos`; las
Astras son globales y se reparten por `astras.proyecto_por_chat`), `comprobaciones` (tipos cerrados del §6),
`pausas`, `alertas.buzon` (destino del buzón del coordinador, o `null`) e `interruptores`. Copia `proyectos.ejemplo.json`.

## Dejar un encargo (coordinador)
Un archivo `encargos/<proyecto>/<id>.json`:
```json
{ "id": "revision-web-12", "agente": {"plataforma": "claude-chat", "ref": "<UUID de la sesión>"},
  "entregables": [{"ruta": "D:\\...\\entrega.md", "centinela": "ENTREGADO.", "min_bytes": 200}],
  "comprobaciones": ["entregables"], "inicio": "2026-11-10T15:00:00-03:00",
  "despertar": {"permitido": true, "max": 3} }
```
Un JSON ilegible se salta y VIGÍA te avisa. Un `ref` de `claude-chat` **debe ser un UUID** (no `latest` ni alias).

## Dejar una cola para que VIGÍA despache
> **RETIRADO el 11-nov-2026.** Esta función (F5) quedó inactiva: la reemplaza el **despachador único**, un hilo dentro de VIGÍA, apagado
> por defecto y con un interruptor por proyecto (`despacho_unico.encendido`). Cómo encenderlo y volver atrás: `README.md`, sección
> «Despachador único». Lo que sigue describe F5 solo como referencia: con `F5_ACTIVO = False` no lanza nada aunque la config lo pida.

VIGÍA también puede **lanzar** los encargos de una cola, de a N a la vez, y abrir el siguiente cuando uno entrega. Sigue
siendo un programa: no llama a ningún modelo ni reescribe fichas; manda una plantilla fija por el puente. Solo
`claude-chat` es despachable.

1. **Config del proyecto** (declarado en `proyectos`, ver `proyectos.ejemplo.json`): un bloque `despacho` y el interruptor
   `"despachar": true` en sus `interruptores` (apagado por defecto). Sin el bloque, o con el interruptor apagado, no se
   lanza nada. Fuera de las `raices_fichas` / `raices_trabajo` / `modelos` declarados, tampoco.
   ```json
   "despacho": {"max_en_vuelo": 5, "por_vuelta": 1, "modelos": ["claude-sonnet-5-5"],
                "modelo_por_defecto": "claude-sonnet-5-5", "raices_fichas": ["D:\\ruta\\fichas"],
                "raices_trabajo": ["D:\\ruta\\trabajo"], "reintentos": 2, "enfriamiento_s": 600}
   ```
2. **El coordinador deja un encargo con el bloque `lanzar`** (el `ref` del agente no hace falta: lo acuña VIGÍA):
   ```json
   { "id": "REC-6", "agente": {"plataforma": "claude-chat"},
     "lanzar": {"ficha": "D:\\ruta\\fichas\\FICHA.md", "cwd": "D:\\ruta\\trabajo", "modelo": "claude-sonnet-5-5", "prioridad": 10},
     "entregables": [{"ruta": "D:\\ruta\\reporte.md", "centinela": "ENTREGADO.", "min_bytes": 3000}],
     "comprobaciones": ["entregables"], "depende_de": [], "despertar": {"permitido": true, "max": 3} }
   ```
   `ficha` (un `.md`) y `cwd` son obligatorios; `prioridad` menor va antes (100 por defecto; empate = nombre de archivo).
   `depende_de` espera a que el otro encargo esté ENTREGADO y COMPLETO. Un encargo sin `lanzar` funciona como siempre.
3. **Qué hace VIGÍA:** cada vuelta lanza a lo más `por_vuelta` encargos mientras haya cupo (`max_en_vuelo` menos los que
   siguen en vuelo; entregar, vencer o escalarse libera el cupo). Lo anota en `estado/despachos.json` ANTES de llamar al
   puente y manda siempre el mismo texto (modelo, UUID de sesión, ruta de la ficha). `ESTADO.md` muestra bajo cada
   proyecto `Despacho: en vuelo X de N · en cola Y · fallidos Z`, y la «Próxima acción» de un encargo en cola dice
   `LANZAR: espera cupo` o `LANZAR: espera a <dependencia>`. En `--observar` solo escribe `LANZARIA <id>` en la bitácora.
   VIGÍA copia la ficha a `<cwd>\_salidas\<id>.ficha.md` y el agente lee esa copia; el agente solo puede leer dentro de su carpeta de trabajo.
   La carpeta de trabajo debe traer `.claude\settings.json` con los permisos del agente; sin él VIGÍA rechaza el lanzamiento.
4. **Nunca dos veces:** un encargo LANZADO no se relanza pase lo que pase (para eso están DESPERTAR y ESCALAR). Si VIGÍA murió
   a mitad de un envío, el registro queda LANZANDO: con el archivo de sesión presente pasa a LANZADO; sin él y pasados 5 min
   pasa a INCIERTO (alerta `DESPACHO_INCIERTO`, ocupa cupo, no se relanza solo). **Para relanzar un encargo, borra su
   entrada de `estado/despachos.json`.** Si ese archivo está ilegible no se lanza nada y se alerta.

| Alerta | Significa | Tú |
| --- | --- | --- |
| DESPACHO_RECHAZADO | la ficha, la carpeta o el modelo no pasaron la validación | corrige el encargo o la config |
| DESPACHO_FALLIDO | se agotaron los reintentos de lanzamiento | revisa el puente; borra la entrada para reintentar |
| DESPACHO_INCIERTO | no se sabe si el agente partió | míralo a mano; borra la entrada para relanzar |
| DESPACHO_EN_PAUSA | un agente lanzado topó con LOGIN o CUPO: no se lanza nada por `enfriamiento_s` | inicia sesión o espera el cupo |
| DESPACHO_ILEGIBLE | `despachos.json` no se pudo leer | corrígelo |

## Estados (columna Vida)
| Estado | Significa |
| --- | --- |
| PENDIENTE | aún no parte, o espera a otro encargo |
| TRABAJANDO | hay señal de actividad |
| CALLADO | vivo pero sin señal más de `silencio_max_s` |
| DETENIDO | murió o cerró su turno sin entregar |
| BLOQUEADO | login, cupo o espera un permiso |
| VENCIDO | pasó `plazo_s` sin entregar |
| ENTREGADO | todos los entregables están con su centinela (Cabal dice si está completo) |
| NO_MEDIDO | no hay señal observable; VIGÍA no inventa |
| PAUSADO | pausa declarada |

## Qué hace VIGÍA ante cada causa, y qué haces tú
| Causa (alerta) | VIGÍA (en actuar) | Tú |
| --- | --- | --- |
| TURNO_CERRADO_SIN_ENTREGA | despierta a los 10, 20 y 40 min (máx. 3; cada `ask_*` por el puente) | si escala: despierta al agente a mano |
| ENTREGA_INCOMPLETA | reclama solo lo que falta, mismos tiempos y tope | si escala: revisa la entrega |
| PROCESO_MUERTO | escribe `_reintentar.json` (máx. 2) si el despachador late y el archivo está vacío | si escala: reabre el frente a mano |
| LOGIN | solo alerta (nunca despierta) | inicia sesión del agente |
| CUPO | solo alerta | espera la renovación o cambia de cuenta |
| ESPERA_PERMISO | solo alerta | aprueba o niega el permiso |
| SIN_SENAL / DESCONOCIDA | solo alerta | revisa al agente |
| DESPACHADOR_DETENIDO | alerta (una por episodio) | reinicia el despachador |
| FUENTE_CON_ERROR / FUENTE_CON_AVISOS / CONFIG_ILEGIBLE | alerta; conserva el último estado bueno | corrige el archivo |

Una alerta por causa (no una por vuelta); un escalamiento por episodio. Los avisos son por toda la vida del encargo: que el
agente conteste no se los devuelve (máx. 3 y después escala). Un encargo sin movimiento hace más de
`accion_antiguedad_max_s` (24 h por defecto; 0 lo apaga) no se despierta ni se reabre: se escala una vez y decides
tú. Un «encargo viejo» así no escribe una línea por encargo en `ALERTAS.md` (queda escalado en `ESTADO.md` y en la bitácora).
Cuando la causa de una alerta desaparece (o su proyecto/encargo ya no existe) VIGÍA agrega una línea `· RESUELTA · Cierre de «causa»: …`
sin borrar la historia. Si el despachador no escribe el `.resultado.json` del lanzador, la fuente `cola-despachador` admite
`"resultado_lanzador": false` para no exigirlo (`CABAL` no lo dará por INCOMPLETO). Las alertas ya escritas se recuerdan en
`estado/avisadas.json` y no se repiten al reiniciar. Las plataformas sin canal fiable (`cursor`: el puente solo ofrece modo
`ask`, que no edita; `cli-despachado`: su vía es la reapertura) escalan en lugar de despertar.
