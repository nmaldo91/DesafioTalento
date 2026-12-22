"""Motor de eventos de urgencia.

Funciones puras, sin base de datos. Reproduce el estado del servicio a un
instante de corte a partir de una lista de eventos que puede traer duplicados,
desorden y transiciones invalidas.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional

TIPOS_VALIDOS = {"llegada", "triage", "inicio_atencion", "alta", "hospitalizacion"}

# Desempate para eventos con la misma hora: el ciclo de vida manda.
ORDEN_TIPO = {"llegada": 0, "triage": 1, "inicio_atencion": 2, "alta": 3, "hospitalizacion": 3}

OBJETIVOS_DEFAULT = {1: 0, 2: 10, 3: 60, 4: 120, 5: 240}
CATEGORIAS_ESCALABLES = {3, 4, 5}  # R4
UMBRAL_SATURACION = 5  # R7: personas en C3 esperando
CATEGORIA_SATURACION = 3
VENTANA_ALERTA_MIN = 60  # R7: maximo una alerta por hora

# Estados del paciente
LLEGADO = "LLEGADO"
EN_ESPERA = "EN_ESPERA"
EN_ATENCION = "EN_ATENCION"
ALTA = "ALTA"
HOSPITALIZADO = "HOSPITALIZADO"


def parse_dt(valor: str) -> datetime:
    return datetime.fromisoformat(valor)


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


@dataclass
class Paciente:
    paciente_id: str
    estado: str = LLEGADO
    llegada: Optional[datetime] = None
    triage: Optional[datetime] = None
    categoria_original: Optional[int] = None
    inicio_atencion: Optional[datetime] = None
    box: Optional[str] = None
    cierre: Optional[datetime] = None


@dataclass
class Transicion:
    paciente_id: str
    event_id: str
    origen: Optional[str]
    destino: str
    fecha_hora: str
    motivo: Optional[str] = None


@dataclass
class Rechazo:
    event_id: str
    paciente_id: Optional[str]
    tipo: Optional[str]
    fecha_hora: Optional[str]
    motivo: str


@dataclass
class Resultado:
    corte: Optional[datetime]
    eventos_hasta_corte: int = 0
    procesados: int = 0
    duplicados: list[str] = field(default_factory=list)
    rechazados: list[Rechazo] = field(default_factory=list)
    transiciones: list[Transicion] = field(default_factory=list)
    pacientes: dict[str, Paciente] = field(default_factory=dict)


def _validar_forma(ev: dict[str, Any]) -> Optional[str]:
    """Devuelve el motivo de rechazo si el evento esta mal formado."""
    if not ev.get("event_id"):
        return "falta event_id"
    if not ev.get("paciente_id"):
        return "falta paciente_id"
    if ev.get("tipo") not in TIPOS_VALIDOS:
        return f"tipo desconocido: {ev.get('tipo')!r}"
    try:
        parse_dt(ev["fecha_hora"])
    except (KeyError, TypeError, ValueError):
        return "fecha_hora invalida"
    if ev["tipo"] == "triage":
        cat = ev.get("categoria")
        if not isinstance(cat, int) or isinstance(cat, bool) or not 1 <= cat <= 5:
            return "triage sin categoria valida (1 a 5)"
    if ev["tipo"] == "inicio_atencion" and not ev.get("box"):
        return "inicio_atencion sin box"
    return None


def procesar(eventos: Iterable[dict[str, Any]], corte: Optional[datetime] = None,
             pacientes: Optional[set[str]] = None) -> Resultado:
    """Procesa eventos hasta `corte` (inclusive) y devuelve el estado resultante.

    - Los eventos se consideran en orden de recepcion para detectar duplicados
      (gana el primero) y en orden cronologico para validar transiciones.
    - `pacientes` limita el analisis a un subconjunto (criterios 1 y 2).
    """
    res = Resultado(corte=corte)
    vistos: set[str] = set()
    aceptables: list[tuple[datetime, int, int, dict[str, Any]]] = []

    for seq, ev in enumerate(eventos):
        motivo = _validar_forma(ev)
        if motivo is None:
            dt = parse_dt(ev["fecha_hora"])
        else:
            dt = None
        if pacientes is not None and ev.get("paciente_id") not in pacientes:
            continue
        if dt is not None and corte is not None and dt > corte:
            continue
        res.eventos_hasta_corte += 1
        eid = ev.get("event_id")
        if eid in vistos:
            res.duplicados.append(eid)
            continue
        if eid:
            vistos.add(eid)
        if motivo is not None:
            res.rechazados.append(Rechazo(str(eid), ev.get("paciente_id"), ev.get("tipo"),
                                          ev.get("fecha_hora"), motivo))
            continue
        aceptables.append((dt, ORDEN_TIPO[ev["tipo"]], seq, ev))

    aceptables.sort(key=lambda x: (x[0], x[1], x[2]))

    for dt, _, _, ev in aceptables:
        _aplicar(res, ev, dt)
    return res


def _rechazar(res: Resultado, ev: dict[str, Any], motivo: str) -> None:
    res.rechazados.append(Rechazo(ev["event_id"], ev["paciente_id"], ev["tipo"],
                                  ev["fecha_hora"], motivo))


def _transicion(res: Resultado, p: Paciente, ev: dict[str, Any], destino: str,
                motivo: Optional[str] = None) -> None:
    res.transiciones.append(Transicion(p.paciente_id, ev["event_id"], p.estado, destino,
                                       ev["fecha_hora"], motivo))
    p.estado = destino


def _aplicar(res: Resultado, ev: dict[str, Any], dt: datetime) -> None:
    tipo, pid = ev["tipo"], ev["paciente_id"]
    p = res.pacientes.get(pid)

    if tipo == "llegada":
        if p is not None:
            _rechazar(res, ev, f"llegada repetida: {pid} ya esta en estado {p.estado}")
            return
        p = Paciente(pid, llegada=dt)
        res.pacientes[pid] = p
        res.transiciones.append(Transicion(pid, ev["event_id"], None, LLEGADO, ev["fecha_hora"]))
        res.procesados += 1
        return

    if p is None:
        _rechazar(res, ev, f"{tipo} sin llegada previa")
        return

    if tipo == "triage":
        if p.estado != LLEGADO:
            _rechazar(res, ev, f"triage fuera de orden: paciente en estado {p.estado}")
            return
        p.triage, p.categoria_original = dt, ev["categoria"]
        _transicion(res, p, ev, EN_ESPERA, f"triage C{ev['categoria']}")
    elif tipo == "inicio_atencion":
        if p.estado != EN_ESPERA:
            _rechazar(res, ev, f"inicio_atencion sin triage previo: paciente en estado {p.estado}"
                      if p.estado == LLEGADO else
                      f"inicio_atencion fuera de orden: paciente en estado {p.estado}")
            return
        p.inicio_atencion, p.box = dt, ev["box"]
        _transicion(res, p, ev, EN_ATENCION, f"box {ev['box']}")
    else:  # alta | hospitalizacion
        if p.estado != EN_ATENCION:
            if p.estado == LLEGADO:
                motivo = f"{tipo} sin triage previo"
            elif p.estado == EN_ESPERA:
                motivo = f"{tipo} sin inicio de atencion previo"
            else:
                motivo = f"{tipo} repetido: paciente ya cerrado ({p.estado})"
            _rechazar(res, ev, motivo)
            return
        p.cierre = dt
        _transicion(res, p, ev, ALTA if tipo == "alta" else HOSPITALIZADO)
    res.procesados += 1


# --------------------------------------------------------------------------
# Cola y escalamiento
# --------------------------------------------------------------------------

def minutos(a: datetime, b: datetime) -> int:
    """Minutos enteros transcurridos entre a y b (b >= a)."""
    return int((b - a).total_seconds() // 60)


def categoria_vigente(p: Paciente, corte: datetime, objetivos: dict[int, int]):
    """Devuelve (categoria_efectiva, escalada, motivo, espera_min) para un paciente en espera."""
    espera = minutos(p.triage, corte)
    cat = p.categoria_original
    if cat in CATEGORIAS_ESCALABLES:
        obj = objetivos[cat]
        if espera > 2 * obj:
            return cat - 1, True, f"escalada de C{cat} a C{cat - 1}: espera {espera} min > 2 x {obj} min", espera
    return cat, False, None, espera


def calcular_cola(res: Resultado, corte: datetime,
                  objetivos: dict[int, int] = OBJETIVOS_DEFAULT) -> list[dict[str, Any]]:
    cola = []
    for p in res.pacientes.values():
        if p.estado != EN_ESPERA:
            continue
        eff, escalada, motivo, espera = categoria_vigente(p, corte, objetivos)
        obj = objetivos[p.categoria_original]  # el objetivo se mide con la categoria del triage
        cola.append({
            "paciente_id": p.paciente_id,
            "categoria_original": p.categoria_original,
            "categoria_efectiva": eff,
            "escalada": escalada,
            "motivo": motivo,
            "triage": fmt_dt(p.triage),
            "espera_min": espera,
            "objetivo_min": obj,
            "excedido": espera > objetivos[p.categoria_original],
            "_orden": (eff, p.triage, p.paciente_id),
        })
    cola.sort(key=lambda x: x["_orden"])
    for i, fila in enumerate(cola, start=1):
        fila["posicion"] = i
        del fila["_orden"]
    return cola


# --------------------------------------------------------------------------
# Alertas de saturacion (R7)
# --------------------------------------------------------------------------

def _intervalos_espera(res: Resultado, fin: datetime):
    """(triage, salida_de_espera, categoria_original) por paciente."""
    for p in res.pacientes.values():
        if p.triage is None:
            continue
        salida = p.inicio_atencion or p.cierre or fin
        yield p.triage, salida, p.categoria_original


def personas_en_c3(res: Resultado, t: datetime, objetivos: dict[int, int] = OBJETIVOS_DEFAULT) -> int:
    """Personas esperando en C3 (categoria vigente tras escalar) en el instante t."""
    n = 0
    for tri, salida, cat in _intervalos_espera(res, t + timedelta(minutes=1)):
        if not (tri <= t < salida):
            continue
        espera = minutos(tri, t)
        eff = cat - 1 if (cat in CATEGORIAS_ESCALABLES and espera > 2 * objetivos[cat]) else cat
        if eff == CATEGORIA_SATURACION:
            n += 1
    return n


def alertas_saturacion(res: Resultado, objetivos: dict[int, int] = OBJETIVOS_DEFAULT,
                       hasta: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Alertas R7: 5 o mas personas en C3 esperando, maximo una por hora.

    La condicion se evalua cada vez que llega un evento aceptado (momento en que
    el servicio "se entera"). Tras una alerta no se emite otra antes de
    VENTANA_ALERTA_MIN minutos.
    """
    instantes = sorted({parse_dt(t.fecha_hora) for t in res.transiciones})
    alertas: list[dict[str, Any]] = []
    ultima: Optional[datetime] = None
    for t in instantes:
        if hasta is not None and t > hasta:
            break
        if ultima is not None and (t - ultima) < timedelta(minutes=VENTANA_ALERTA_MIN):
            continue
        n = personas_en_c3(res, t, objetivos)
        if n >= UMBRAL_SATURACION:
            alertas.append({"fecha_hora": fmt_dt(t), "personas_en_c3": n, "umbral": UMBRAL_SATURACION})
            ultima = t
    return alertas


