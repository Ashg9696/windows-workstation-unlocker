"""CONTRATO DE VIGÍA — tipos e interfaces compartidos.

Lo escribió el coordinador (10-nov-2026). NINGÚN constructor modifica este archivo.
Si crees que el contrato tiene un error, escríbelo en fichas/<tu-ficha>-OBJECION.md y sigue con la
lectura más conservadora. Todas las horas son segundos UTC desde la época (float), nunca hora local.
Las reglas de negocio (qué estado, qué acción) están en CONTRATO.md; aquí solo están las formas.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, runtime_checkable


# --------------------------------------------------------------------------- enumeraciones

class Vida(str, Enum):
    """Resultado de la función VIVO para un encargo."""
    PAUSADO = "PAUSADO"          # pausa declarada: no se vigila ni se despierta
    PENDIENTE = "PENDIENTE"      # aún no parte, o espera a un encargo del que depende
    TRABAJANDO = "TRABAJANDO"    # hay señal de actividad dentro del umbral
    CALLADO = "CALLADO"          # vivo, pero sin señal por más de silencio_max_s (solo si el silencio informa)
    DETENIDO = "DETENIDO"        # murió o cerró su turno sin entregar
    BLOQUEADO = "BLOQUEADO"      # login, cupo, o espera un permiso
    VENCIDO = "VENCIDO"          # pasó plazo_s sin entregar y no está detenido ni bloqueado
    ENTREGADO = "ENTREGADO"      # todos sus entregables existen con su centinela
    NO_MEDIDO = "NO_MEDIDO"      # no hay señal observable y aún no vence el plazo


class Cabal(str, Enum):
    """Resultado de la función CABAL para un encargo ENTREGADO."""
    SIN_REVISAR = "SIN_REVISAR"
    COMPLETO = "COMPLETO"
    INCOMPLETO = "INCOMPLETO"
    NO_MEDIDO = "NO_MEDIDO"      # alguna comprobación no se pudo medir y ninguna falló


class Causa(str, Enum):
    """Diagnóstico de por qué un encargo no avanza."""
    NINGUNA = "NINGUNA"
    TURNO_CERRADO_SIN_ENTREGA = "TURNO_CERRADO_SIN_ENTREGA"
    TURNO_ABIERTO_MUDO = "TURNO_ABIERTO_MUDO"  # chat con el turno abierto y sin escribir hace > VENTANA_MUDO_S
    PROCESO_MUERTO = "PROCESO_MUERTO"
    ENTREGA_INCOMPLETA = "ENTREGA_INCOMPLETA"
    LOGIN = "LOGIN"
    CUPO = "CUPO"
    ESPERA_PERMISO = "ESPERA_PERMISO"
    SIN_SENAL = "SIN_SENAL"      # CALLADO o VENCIDO: vivo o no observable, sin avance
    DESCONOCIDA = "DESCONOCIDA"


class Accion(str, Enum):
    NADA = "NADA"
    DESPERTAR = "DESPERTAR"                  # mensaje al agente: continúa
    RECLAMAR_FALTANTE = "RECLAMAR_FALTANTE"  # mensaje al agente: falta esto
    PEDIR_REAPERTURA = "PEDIR_REAPERTURA"    # _reintentar.json para el despachador
    ALERTAR = "ALERTAR"                      # avisa a G/coordinador; no toca al agente
    ESCALAR = "ESCALAR"                      # se agotaron los intentos: alerta final y deja de insistir
    LANZAR = "LANZAR"                        # F5: encargo en cola que espera cupo o una dependencia


# "cli-despachado": cualquier CLI abierto por un despachador (la familia va en extra["herramienta"]).
# El resto son chats o sesiones a los que se llega por el puente.
PLATAFORMAS = ("cli-despachado", "codex-astra", "claude-chat", "cursor", "grok-bot", "antigravity")
FUENTES = ("cola-despachador", "astras", "carpeta-encargos")


# --------------------------------------------------------------------------- datos

@dataclass(frozen=True)
class Entregable:
    ruta: str                    # ruta absoluta del archivo esperado
    centinela: str | None = None # última línea no vacía exigida (comparación exacta tras strip); None = no se exige
    min_bytes: int = 1


@dataclass(frozen=True)
class Agente:
    plataforma: str              # una de PLATAFORMAS
    ref: str                     # qué identifica al agente: "frente|clase" (cola), id de sesión/chat, etc.


@dataclass(frozen=True)
class Encargo:
    id: str                              # único en todo VIGÍA: "<proyecto>:<fuente>:<clave>"
    proyecto: str
    fuente: str                          # una de FUENTES
    agente: Agente
    orden: str | None                    # ruta de la orden, si existe
    entregables: tuple[Entregable, ...]
    comprobaciones: tuple[str, ...]      # NOMBRES de comprobaciones permitidas por la config del proyecto
    depende_de: tuple[str, ...] = ()     # ids de otros encargos
    silencio_max_s: int = 900
    plazo_s: int = 14400
    despertar_permitido: bool = True
    despertar_max: int = 3
    inicio: float | None = None          # cuándo partió (UTC); None = aún no parte
    pausado: bool = False
    motivo_pausa: str | None = None
    # Datos propios de la fuente (rutas de lanzador, pid, estado de la Astra, etc.). Clave reservada:
    #   "entregado_por_fuente": True/False cuando la entrega no es un archivo (p. ej. acuse ENTREGO de una Astra).
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Senal:
    """Lo que un adaptador observó de un agente. Nunca inventa: lo que no pudo medir va en None."""
    vivo: bool | None                    # True/False medido; None = no observable
    ultima_actividad: float | None       # UTC de la última señal de actividad; None = desconocida
    silencio_informa: bool               # False si el agente no escribe nada hasta terminar (p. ej. `claude -p`)
    turno_abierto: bool | None = None    # solo chats: hay un turno en curso
    texto_error: str | None = None       # cola de la salida de error, para clasificar login/cupo
    espera_permiso: bool = False
    evidencia: str = ""                  # una línea: de dónde salió la señal (archivo, pid, campo)


@dataclass(frozen=True)
class ResultadoComprobacion:
    nombre: str
    ok: bool | None                      # True pasa, False falla, None = NO MEDIDO
    faltante: tuple[str, ...] = ()       # qué falta exactamente, en frases cortas para el agente
    evidencia: str = ""


@dataclass
class EstadoEncargo:
    """Lo que VIGÍA recuerda de un encargo entre vueltas. Se guarda en estado.json."""
    id: str
    vida: Vida = Vida.PENDIENTE
    cabal: Cabal = Cabal.SIN_REVISAR
    causa: Causa = Causa.NINGUNA
    faltante: tuple[str, ...] = ()
    desde: float = 0.0                   # cuándo entró a su `vida` actual
    ultima_actividad: float | None = None
    despertares: int = 0
    ultimo_despertar: float | None = None
    reaperturas: int = 0
    ultima_reapertura: float | None = None
    alertado_por: str | None = None      # causa por la que ya se alertó (para no repetir en cada vuelta)
    escalado: bool = False
    revisado_en: float | None = None     # cuándo se corrió CABAL por última vez sobre la entrega actual
    ausente_desde: float | None = None   # la fuente dejó de listarlo; se conserva 24 h y se descarta
    evidencia: str = ""


@dataclass(frozen=True)
class Decision:
    encargo_id: str
    accion: Accion
    causa: Causa
    motivo: str                          # una línea legible: por qué esta acción y no otra
    mensaje: str | None = None           # texto a enviar al agente (DESPERTAR / RECLAMAR_FALTANTE)


@dataclass(frozen=True)
class ResultadoEnvio:
    ok: bool
    detalle: str                         # respuesta literal del canal, recortada a 300 caracteres


@dataclass(frozen=True)
class Proyecto:
    nombre: str
    raiz: str
    fuentes: tuple[dict[str, Any], ...]          # cada una con "tipo" en FUENTES y sus rutas
    comprobaciones: dict[str, dict[str, Any]]    # nombre -> definición cerrada (ver CONTRATO.md §6)
    pausas: tuple[str, ...] = ()                 # archivos cuya existencia pausa todo el proyecto
    alertas: dict[str, Any] = field(default_factory=dict)
    interruptores: dict[str, bool] = field(default_factory=dict)  # despertar, reabrir_despacho, reiniciar_despachador
    despacho: dict[str, Any] = field(default_factory=dict)        # F5 (RETIRADO el 11-nov): bloque `despacho`; ya no despacha
    despacho_unico: dict[str, Any] = field(default_factory=dict)  # despachador único: `encendido` (falso por defecto) + parámetros


@dataclass(frozen=True)
class Config:
    intervalo_s: int
    modo: str                                    # "observar" | "actuar"
    ruta_puente: str
    carpeta_estado: str
    despertar_esperas_s: tuple[int, ...]         # (600, 1200, 2400)
    despertar_max: int                           # 3
    reaperturas_max: int                         # 2
    latido_despachador_max_s: int                # 300
    proyectos: dict[str, Proyecto]
    astras: dict[str, Any]                       # {"estado": ruta de estado-astras.json, "proyecto_por_chat": {...}, "proyecto_por_defecto": "..."}
    accion_antiguedad_max_s: int = 86400         # sin movimiento por más que esto: no despierta ni reabre, solo escala (0 = sin tope)
    despachador: dict[str, Any] = field(default_factory=dict)   # despachador único: {"base", "codigo"}; vacío = no hay hilo
    escudo: dict[str, Any] = field(default_factory=dict)        # escudo de host (F7); vacío = no hay hilo


# --------------------------------------------------------------------------- interfaces

@runtime_checkable
class Fuente(Protocol):
    tipo: str
    # `proyecto` es None solo para la fuente global `astras` (se pide una vez por vuelta para todos los proyectos).
    # Una fuente que se salta entradas ilegibles las deja en el atributo opcional `ultimos_problemas: list[str]`.
    def encargos(self, proyecto: Proyecto | None, definicion: dict[str, Any], cfg: Config) -> list[Encargo]: ...


@runtime_checkable
class Adaptador(Protocol):
    plataforma: str
    observable: bool         # False: no hay señal fiable; observar() devuelve Senal(vivo=None, ...)
    puede_despertar: bool    # False: no hay canal fiable; VIGÍA alerta en vez de despertar
    def observar(self, encargo: Encargo, cfg: Config) -> Senal: ...
    def despertar(self, encargo: Encargo, mensaje: str, cfg: Config) -> ResultadoEnvio: ...


@runtime_checkable
class Comprobacion(Protocol):
    tipo: str
    def revisar(self, encargo: Encargo, proyecto: Proyecto, definicion: dict[str, Any], ahora: float) -> ResultadoComprobacion: ...
