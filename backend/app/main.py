"""API de urgencia: cola priorizada, escalamiento, alertas y asignacion de box."""
from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from . import db, engine
from .camas_client import CamasClient

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
CAMAS_URL = os.getenv("CAMAS_URL", "http://camas-sim:8001")
AUTOLOAD = os.getenv("AUTOLOAD", "true").lower() == "true"

camas = CamasClient(CAMAS_URL)
_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_locks_guard = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_pool()
    if AUTOLOAD and db.total_eventos() == 0 and (DATA_DIR / "eventos.jsonl").exists():
        db.cargar_archivo(DATA_DIR / "eventos.jsonl")
        db.reconstruir_derivadas()
    yield
    camas.close()
    db.cerrar()


app = FastAPI(title="Urgencia: quien sigue y a quien se le paso el tiempo", version="1.0.0",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ utilidades

def _corte(corte: Optional[str]) -> datetime:
    if corte:
        try:
            return engine.parse_dt(corte)
        except ValueError:
            raise HTTPException(422, "corte debe tener formato ISO, por ejemplo 2026-12-16T11:05")
    c = db.corte_por_defecto()
    if c is None:
        raise HTTPException(409, "No hay eventos cargados. Use POST /api/simulacion/cargar")
    return c


def _estado_a(corte: datetime, pacientes: Optional[set[str]] = None):
    objs = db.objetivos()
    res = engine.procesar(db.eventos_crudos(), corte, pacientes)
    return res, objs


def _asignaciones() -> dict[str, dict[str, Any]]:
    with db.conn() as c:
        filas = c.execute("SELECT paciente_id, estado, box, intentos, ultimo_error FROM asignacion_box").fetchall()
    return {f["paciente_id"]: f for f in filas}


def _cola_con_box(res: engine.Resultado, corte: datetime, objs: dict[int, int]) -> list[dict[str, Any]]:
    cola = engine.calcular_cola(res, corte, objs)
    asg = _asignaciones()
    for fila in cola:
        a = asg.get(fila["paciente_id"])
        fila["box_estado"] = a["estado"] if a else "SIN_ASIGNAR"
        fila["box"] = a["box"] if a else None
    return cola


# ------------------------------------------------------------------ salud y carga

@app.get("/api/salud")
def salud():
    with db.conn() as c:
        c.execute("SELECT 1")
    return {"status": "ok", "eventos": db.total_eventos()}


@app.post("/api/eventos")
def ingerir(payload: Any = Body(...)):
    """Recibe un evento o una lista. Reprocesa y devuelve el resultado de cada uno."""
    eventos = payload if isinstance(payload, list) else [payload]
    if not eventos or not all(isinstance(e, dict) for e in eventos):
        raise HTTPException(422, "Se espera un objeto evento o una lista de objetos")
    seqs = db.insertar_eventos(eventos)
    db.reconstruir_derivadas()
    with db.conn() as c:
        filas = c.execute("SELECT seq, event_id, estado, motivo FROM evento_resultado WHERE seq = ANY(%s) ORDER BY seq",
                          (seqs,)).fetchall()
    return {"recibidos": len(eventos), "resultados": filas}


@app.post("/api/simulacion/cargar")
def cargar(reiniciar: bool = Query(True)):
    ruta = DATA_DIR / "eventos.jsonl"
    if not ruta.exists():
        raise HTTPException(404, f"No existe {ruta}")
    if reiniciar:
        db.vaciar_eventos()
    n = db.cargar_archivo(ruta)
    res = db.reconstruir_derivadas()
    return {"cargados": n, "duplicados": len(res.duplicados), "rechazados": len(res.rechazados)}


@app.post("/api/simulacion/reiniciar")
def reiniciar():
    db.vaciar_eventos()
    return {"status": "vacio"}


# ------------------------------------------------------------------ consultas

@app.get("/api/cola")
def cola(corte: Optional[str] = None, pacientes: Optional[str] = Query(None, description="IDs separados por coma")):
    t = _corte(corte)
    filtro = {p.strip() for p in pacientes.split(",") if p.strip()} if pacientes else None
    res, objs = _estado_a(t, filtro)
    return {"corte": engine.fmt_dt(t), "cola": _cola_con_box(res, t, objs)}


@app.get("/api/resumen")
def resumen(corte: Optional[str] = None):
    t = _corte(corte)
    res, objs = _estado_a(t)
    cola_ = _cola_con_box(res, t, objs)
    c3 = sum(1 for f in cola_ if f["categoria_efectiva"] == engine.CATEGORIA_SATURACION)
    en_atencion = [p for p in res.pacientes.values() if p.estado == engine.EN_ATENCION]
    alertas = [a for a in engine.alertas_saturacion(res, objs, hasta=t)]
    with db.conn() as c:
        pend = c.execute("SELECT count(*) AS n FROM asignacion_box WHERE estado = 'PENDIENTE_BOX'").fetchone()["n"]
    por_cat: dict[int, int] = defaultdict(int)
    for f in cola_:
        por_cat[f["categoria_efectiva"]] += 1
    return {
        "corte": engine.fmt_dt(t),
        "en_espera": len(cola_),
        "excedidos": sum(1 for f in cola_ if f["excedido"]),
        "escalados": sum(1 for f in cola_ if f["escalada"]),
        "en_atencion": len(en_atencion),
        "boxes_ocupados": len({p.box for p in en_atencion}),
        "boxes_total": 8,
        "cerrados": sum(1 for p in res.pacientes.values() if p.estado in (engine.ALTA, engine.HOSPITALIZADO)),
        "en_c3": c3,
        "umbral_saturacion": engine.UMBRAL_SATURACION,
        "saturado": c3 >= engine.UMBRAL_SATURACION,
        "alertas_saturacion": len(alertas),
        "pendientes_box": pend,
        "por_categoria": {str(k): por_cat.get(k, 0) for k in range(1, 6)},
        "eventos_hasta_corte": res.eventos_hasta_corte,
        "duplicados": len(res.duplicados),
        "rechazados": len(res.rechazados),
    }


@app.get("/api/calidad")
def calidad(corte: Optional[str] = None):
    t = _corte(corte)
    res, _ = _estado_a(t)
    return {
        "corte": engine.fmt_dt(t),
        "eventos_hasta_corte": res.eventos_hasta_corte,
        "procesados": res.procesados,
        "duplicados": len(res.duplicados),
        "ids_duplicados": res.duplicados,
        "rechazados": [r.__dict__ for r in res.rechazados],
    }


@app.get("/api/alertas")
def alertas(corte: Optional[str] = None):
    t = _corte(corte)
    res, objs = _estado_a(t)
    with db.conn() as c:
        pend = c.execute("SELECT fecha_hora, detalle, creada_en FROM alerta WHERE tipo = 'pendiente_box' "
                         "ORDER BY id").fetchall()
    return {"corte": engine.fmt_dt(t),
            "saturacion": engine.alertas_saturacion(res, objs, hasta=t),
            "pendiente_box": [{"creada_en": p["creada_en"].isoformat(), **p["detalle"]} for p in pend]}


@app.get("/api/timeline")
def timeline(paso: int = Query(10, ge=1, le=120)):
    """Serie del dia para el grafico: en espera, en C3 y vencidos cada `paso` minutos."""
    fin = db.corte_por_defecto()
    if fin is None:
        raise HTTPException(409, "No hay eventos cargados")
    eventos = db.eventos_crudos()
    objs = db.objetivos()
    parsed = [engine.parse_dt(e["fecha_hora"]) for e in eventos if isinstance(e.get("fecha_hora"), str)]
    inicio = min(parsed).replace(second=0, microsecond=0)
    puntos = []
    t = inicio
    while t <= fin:
        res = engine.procesar(eventos, t)
        cola_ = engine.calcular_cola(res, t, objs)
        puntos.append({"t": engine.fmt_dt(t), "en_espera": len(cola_),
                       "en_c3": sum(1 for f in cola_ if f["categoria_efectiva"] == 3),
                       "excedidos": sum(1 for f in cola_ if f["excedido"])})
        t += timedelta(minutes=paso)
    res_final = engine.procesar(eventos)
    return {"inicio": engine.fmt_dt(inicio), "fin": engine.fmt_dt(fin), "puntos": puntos,
            "alertas": engine.alertas_saturacion(res_final, objs)}


@app.get("/api/pacientes/{paciente_id}/historial")
def historial(paciente_id: str):
    with db.conn() as c:
        trans = c.execute("SELECT origen, destino, fecha_hora, motivo, event_id FROM transicion_estado "
                          "WHERE paciente_id = %s ORDER BY fecha_hora, id", (paciente_id,)).fetchall()
        esc = c.execute("SELECT de_categoria, a_categoria, fecha_hora, espera_min, motivo FROM escalamiento "
                        "WHERE paciente_id = %s", (paciente_id,)).fetchone()
        asg = c.execute("SELECT estado, box, intentos, ultimo_error FROM asignacion_box WHERE paciente_id = %s",
                        (paciente_id,)).fetchone()
    if not trans:
        raise HTTPException(404, f"Sin historial para {paciente_id}")
    return {"paciente_id": paciente_id, "transiciones": trans, "escalamiento": esc, "asignacion_box": asg}


# ------------------------------------------------------------------ asignacion de box

def _lock(paciente_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks[paciente_id]


def _asignar(paciente_id: str, corte_txt: Optional[str] = None) -> dict[str, Any]:
    corte = _corte(corte_txt)
    res, _ = _estado_a(corte)
    p = res.pacientes.get(paciente_id)
    if p is None:
        raise HTTPException(404, f"{paciente_id} no existe")
    if p.estado != engine.EN_ESPERA:
        raise HTTPException(409, f"{paciente_id} esta en estado {p.estado}; solo se asigna box a quien espera")

    with _lock(paciente_id):
        with db.conn() as c:
            previa = c.execute("SELECT estado, box, intentos FROM asignacion_box WHERE paciente_id = %s",
                               (paciente_id,)).fetchone()
        if previa and previa["estado"] == "ASIGNADO":
            return {"paciente_id": paciente_id, "estado": "ASIGNADO", "box": previa["box"],
                    "intentos": 0, "repetida": True}

        r = camas.asignar(paciente_id)
        estado = "ASIGNADO" if r.ok else "PENDIENTE_BOX"
        with db.conn() as c:
            with c.transaction():
                for i in r.intentos:
                    c.execute("INSERT INTO intento_camas (paciente_id, clave, nro, resultado, duracion_ms) "
                              "VALUES (%s,%s,%s,%s,%s)", (paciente_id, r.clave, i.nro, i.resultado, i.duracion_ms))
                c.execute(
                    "INSERT INTO asignacion_box (paciente_id, clave, estado, box, intentos, ultimo_error) "
                    "VALUES (%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (paciente_id) DO UPDATE SET estado = EXCLUDED.estado, box = EXCLUDED.box, "
                    "intentos = asignacion_box.intentos + EXCLUDED.intentos, ultimo_error = EXCLUDED.ultimo_error, "
                    "actualizada = now() WHERE asignacion_box.estado <> 'ASIGNADO'",
                    (paciente_id, r.clave, estado, r.box, len(r.intentos), r.ultimo_error))
                if not r.ok:
                    c.execute("INSERT INTO alerta (tipo, fecha_hora, detalle) VALUES ('pendiente_box', %s, %s)",
                              (corte, json.dumps({"paciente_id": paciente_id, "intentos": len(r.intentos),
                                                  "ultimo_error": r.ultimo_error,
                                                  "mensaje": f"{paciente_id} queda pendiente de box"})))
        return {"paciente_id": paciente_id, "estado": estado, "box": r.box, "intentos": len(r.intentos),
                "detalle_intentos": [i.__dict__ for i in r.intentos], "ultimo_error": r.ultimo_error,
                "repetida": False}


@app.post("/api/asignar/{paciente_id}")
def asignar(paciente_id: str, corte: Optional[str] = None):
    return _asignar(paciente_id, corte)


@app.post("/api/asignar-siguiente")
def asignar_siguiente(corte_txt: Optional[str] = Query(None, alias="corte")):
    """Asigna box a la primera persona de la cola que aun no tiene box."""
    corte = _corte(corte_txt)
    res, objs = _estado_a(corte)
    for fila in _cola_con_box(res, corte, objs):
        if fila["box_estado"] != "ASIGNADO":
            return _asignar(fila["paciente_id"], corte_txt)
    raise HTTPException(409, "No hay personas en la cola sin box")


@app.get("/api/asignaciones")
def asignaciones():
    with db.conn() as c:
        filas = c.execute("SELECT paciente_id, estado, box, intentos, ultimo_error, actualizada "
                          "FROM asignacion_box ORDER BY actualizada DESC").fetchall()
    return {"asignaciones": filas}


@app.get("/api/camas/estado")
def camas_estado():
    try:
        return camas.estado()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Sistema de camas no disponible: {type(exc).__name__}")


@app.post("/api/camas/config")
def camas_config(cfg: dict[str, Any] = Body(...)):
    """Ajusta el simulador (semilla, fast, fail_rate, caido, reiniciar). Solo para demostracion."""
    permitidas = {k: v for k, v in cfg.items() if k in {"seed", "fast", "fail_rate", "caido", "reiniciar"}}
    try:
        r = httpx.post(f"{CAMAS_URL}/admin/config", json=permitidas, timeout=5)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Sistema de camas no disponible: {type(exc).__name__}")


# ------------------------------------------------------------------ metricas

@app.get("/api/metricas")
def metricas(corte: Optional[str] = None):
    t = _corte(corte)
    res, objs = _estado_a(t)
    cola_ = engine.calcular_cola(res, t, objs)
    atendidos_tarde = 0
    espera_total = 0
    atendidos = 0
    for p in res.pacientes.values():
        if p.inicio_atencion and p.triage:
            esp = engine.minutos(p.triage, p.inicio_atencion)
            atendidos += 1
            espera_total += esp
            if esp > objs[p.categoria_original]:
                atendidos_tarde += 1
    with db.conn() as c:
        i = c.execute("SELECT count(*) AS total, count(*) FILTER (WHERE resultado <> 'ok') AS fallidos, "
                      "count(*) FILTER (WHERE resultado = 'http_503') AS http_503, "
                      "count(*) FILTER (WHERE resultado = 'timeout') AS timeouts, "
                      "COALESCE(round(avg(duracion_ms)),0)::int AS latencia_media_ms FROM intento_camas").fetchone()
        a = c.execute("SELECT count(*) FILTER (WHERE estado = 'ASIGNADO') AS asignados, "
                      "count(*) FILTER (WHERE estado = 'PENDIENTE_BOX') AS pendientes, "
                      "COALESCE(sum(intentos),0)::int AS intentos FROM asignacion_box").fetchone()
        reint = c.execute("SELECT count(*) AS n FROM intento_camas WHERE nro > 1").fetchone()["n"]
    return {
        "corte": engine.fmt_dt(t),
        "camas": {"llamadas": i["total"], "fallidas": i["fallidos"], "http_503": i["http_503"],
                  "timeouts": i["timeouts"], "reintentos": reint, "latencia_media_ms": i["latencia_media_ms"],
                  "asignados": a["asignados"], "pendientes_box": a["pendientes"]},
        "tiempos": {"en_espera": len(cola_), "en_espera_excedidos": sum(1 for f in cola_ if f["excedido"]),
                    "escalados": sum(1 for f in cola_ if f["escalada"]),
                    "atendidos": atendidos, "atendidos_fuera_de_tiempo": atendidos_tarde,
                    "espera_media_atendidos_min": round(espera_total / atendidos, 1) if atendidos else None},
        "eventos": {"hasta_corte": res.eventos_hasta_corte, "procesados": res.procesados,
                    "duplicados": len(res.duplicados), "rechazados": len(res.rechazados)},
    }
