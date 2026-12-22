"""Acceso a PostgreSQL y reconstruccion de tablas derivadas."""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import engine

_pool: Optional[ConnectionPool] = None


def dsn() -> str:
    return (f"host={os.getenv('POSTGRES_HOST', 'db')} port={os.getenv('POSTGRES_PORT', '5432')} "
            f"dbname={os.getenv('POSTGRES_DB', 'urgencia')} user={os.getenv('POSTGRES_USER', 'urgencia')} "
            f"password={os.getenv('POSTGRES_PASSWORD', '')}")


def init_pool(espera_max_s: int = 60) -> ConnectionPool:
    global _pool
    if _pool is not None:
        return _pool
    limite = time.time() + espera_max_s
    while True:
        try:
            pool = ConnectionPool(dsn(), min_size=1, max_size=10, kwargs={"row_factory": dict_row},
                                  open=False)
            pool.open(wait=True, timeout=5)
            _pool = pool
            return pool
        except Exception:
            if time.time() > limite:
                raise
            time.sleep(1)


@contextmanager
def conn() -> Iterator[psycopg.Connection]:
    assert _pool is not None, "pool no inicializado"
    with _pool.connection() as c:
        yield c


def cerrar() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


# ---------------------------------------------------------------- eventos

def objetivos() -> dict[int, int]:
    with conn() as c:
        filas = c.execute("SELECT categoria, minutos FROM tiempo_objetivo").fetchall()
    return {f["categoria"]: f["minutos"] for f in filas} or engine.OBJETIVOS_DEFAULT


def eventos_crudos() -> list[dict[str, Any]]:
    """Payloads en orden de recepcion."""
    with conn() as c:
        filas = c.execute("SELECT payload FROM evento_crudo ORDER BY seq").fetchall()
    return [f["payload"] for f in filas]


def insertar_eventos(eventos: list[dict[str, Any]]) -> list[int]:
    seqs = []
    with conn() as c:
        for ev in eventos:
            fh = None
            try:
                fh = engine.parse_dt(ev["fecha_hora"])
            except (KeyError, TypeError, ValueError):
                pass
            eid = ev.get("event_id") if isinstance(ev.get("event_id"), str) else None
            fila = c.execute(
                "INSERT INTO evento_crudo (event_id, payload, fecha_hora) VALUES (%s, %s, %s) RETURNING seq",
                (eid, json.dumps(ev), fh)).fetchone()
            seqs.append(fila["seq"])
    return seqs


def total_eventos() -> int:
    with conn() as c:
        return c.execute("SELECT count(*) AS n FROM evento_crudo").fetchone()["n"]


def corte_por_defecto() -> Optional[datetime]:
    """Reloj simulado: la hora del ultimo evento recibido."""
    with conn() as c:
        f = c.execute("SELECT max(fecha_hora) AS m FROM evento_crudo").fetchone()
    return f["m"]


def reconstruir_derivadas() -> engine.Resultado:
    """Reprocesa todos los eventos y reescribe las tablas derivadas (idempotente)."""
    objs = objetivos()
    with conn() as c:
        filas = c.execute("SELECT seq, payload FROM evento_crudo ORDER BY seq").fetchall()
    eventos = [f["payload"] for f in filas]
    res = engine.procesar(eventos)

    # Resultado por evento crudo: primera aparicion de un event_id = valido o rechazado;
    # repeticiones = duplicado.
    rechazo_por_id = {r.event_id: r.motivo for r in res.rechazados}
    vistos: set[str] = set()
    resultados = []
    for f in filas:
        eid = f["payload"].get("event_id")
        if eid in vistos:
            resultados.append((f["seq"], eid, "duplicado", "event_id ya procesado"))
            continue
        if eid:
            vistos.add(eid)
        if eid in rechazo_por_id:
            resultados.append((f["seq"], eid, "rechazado", rechazo_por_id[eid]))
        else:
            resultados.append((f["seq"], eid, "valido", None))

    escalamientos = []
    for p in res.pacientes.values():
        if p.triage is None or p.categoria_original not in engine.CATEGORIAS_ESCALABLES:
            continue
        umbral = 2 * objs[p.categoria_original]
        momento = p.triage + timedelta(minutes=umbral + 1)
        salida = p.inicio_atencion or p.cierre
        if salida is not None and salida < momento:
            continue  # fue atendido antes de superar el doble del objetivo
        cat = p.categoria_original
        escalamientos.append((p.paciente_id, cat, cat - 1, momento, umbral + 1,
                              f"escalada de C{cat} a C{cat - 1}: espera {umbral + 1} min > 2 x {objs[cat]} min"))

    alertas = engine.alertas_saturacion(res, objs)

    with conn() as c:
        with c.transaction():
            c.execute("DELETE FROM evento_resultado")
            c.execute("DELETE FROM transicion_estado")
            c.execute("DELETE FROM escalamiento")
            c.execute("DELETE FROM alerta WHERE tipo = 'saturacion'")
            with c.cursor() as cur:
                cur.executemany("INSERT INTO evento_resultado (seq, event_id, estado, motivo) VALUES (%s,%s,%s,%s)",
                                resultados)
                cur.executemany(
                    "INSERT INTO transicion_estado (paciente_id, event_id, origen, destino, fecha_hora, motivo) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    [(t.paciente_id, t.event_id, t.origen, t.destino, engine.parse_dt(t.fecha_hora), t.motivo)
                     for t in res.transiciones])
                cur.executemany(
                    "INSERT INTO escalamiento (paciente_id, de_categoria, a_categoria, fecha_hora, espera_min, motivo) "
                    "VALUES (%s,%s,%s,%s,%s,%s)", escalamientos)
                cur.executemany("INSERT INTO alerta (tipo, fecha_hora, detalle) VALUES ('saturacion', %s, %s)",
                                [(engine.parse_dt(a["fecha_hora"]), json.dumps(a)) for a in alertas])
    return res


def cargar_archivo(ruta: Path) -> int:
    eventos = [json.loads(l) for l in ruta.read_text(encoding="utf-8").splitlines() if l.strip()]
    insertar_eventos(eventos)
    return len(eventos)


def vaciar_eventos() -> None:
    with conn() as c:
        with c.transaction():
            c.execute("TRUNCATE evento_crudo, evento_resultado, transicion_estado, escalamiento RESTART IDENTITY CASCADE")
            c.execute("DELETE FROM alerta")
            c.execute("TRUNCATE asignacion_box, intento_camas RESTART IDENTITY")
