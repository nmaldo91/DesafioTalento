"""Pruebas del motor de eventos: criterios CA1 a CA4, desorden y dia completo."""
import json
import os
import random
from pathlib import Path

import pytest

from app import engine
from app.engine import calcular_cola, parse_dt, procesar

DATA = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
EVENTOS = [json.loads(l) for l in (DATA / "eventos.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
ESPERADO = json.loads((DATA / "ejemplos_aceptacion.json").read_text(encoding="utf-8"))
CUATRO = {"PAC-101", "PAC-102", "PAC-103", "PAC-104"}


def ev(eid, pid, tipo, hora, **extra):
    return {"event_id": eid, "paciente_id": pid, "tipo": tipo, "fecha_hora": f"2026-12-16T{hora}", **extra}


def test_ca1_orden_de_la_cola_a_las_1105():
    corte = parse_dt(ESPERADO["criterios_1_y_2"]["corte"])
    cola = calcular_cola(procesar(EVENTOS, corte, CUATRO), corte)
    assert [f["paciente_id"] for f in cola] == ["PAC-103", "PAC-104", "PAC-101", "PAC-102"]
    esperado = ESPERADO["criterios_1_y_2"]["cola_esperada"]
    assert [(f["categoria_efectiva"], f["escalada"], f["motivo"]) for f in cola] == \
           [(e["categoria_efectiva"], e["escalada"], e["motivo"]) for e in esperado]


def test_ca2_escalamiento_registra_el_motivo():
    corte = parse_dt("2026-12-16T11:05")
    cola = {f["paciente_id"]: f for f in calcular_cola(procesar(EVENTOS, corte, CUATRO), corte)}
    p104 = cola["PAC-104"]
    assert p104["categoria_original"] == 4 and p104["categoria_efectiva"] == 3
    assert p104["espera_min"] == 245
    assert p104["escalada"] is True
    assert p104["motivo"] == "escalada de C4 a C3: espera 245 min > 2 x 120 min"


def test_ca3_evento_repetido_no_cambia_el_estado():
    base = [ev("E1", "P1", "llegada", "08:00"), ev("E2", "P1", "triage", "08:05", categoria=3)]
    corte = parse_dt("2026-12-16T09:00")
    una_vez = procesar(base, corte)
    dos_veces = procesar(base + [base[1], base[0], base[1]], corte)
    assert dos_veces.duplicados == ["E2", "E1", "E2"]
    assert calcular_cola(una_vez, corte) == calcular_cola(dos_veces, corte)
    assert una_vez.transiciones == dos_veces.transiciones
    assert una_vez.rechazados == dos_veces.rechazados == []


def test_ca4_alta_antes_del_triage_se_rechaza_y_se_informa():
    eventos = [ev("E1", "P1", "llegada", "08:00"), ev("E2", "P1", "alta", "08:10")]
    res = procesar(eventos)
    assert [r.event_id for r in res.rechazados] == ["E2"]
    assert "alta" in res.rechazados[0].motivo
    assert res.pacientes["P1"].estado == engine.LLEGADO  # el rechazo no altera el estado


def test_orden_de_la_cola_misma_categoria_gana_el_que_mas_espera():
    eventos = [ev("1", "A", "llegada", "08:00"), ev("2", "A", "triage", "08:30", categoria=4),
               ev("3", "B", "llegada", "08:01"), ev("4", "B", "triage", "08:10", categoria=4),
               ev("5", "C", "llegada", "08:02"), ev("6", "C", "triage", "08:20", categoria=1)]
    corte = parse_dt("2026-12-16T09:00")
    cola = calcular_cola(procesar(eventos, corte), corte)
    assert [f["paciente_id"] for f in cola] == ["C", "B", "A"]


@pytest.mark.parametrize("cat,espera,sube", [
    (3, 120, False), (3, 121, True),    # estrictamente mayor al doble
    (4, 240, False), (4, 241, True),
    (5, 480, False), (5, 481, True),
    (2, 500, False), (1, 500, False),   # C1 y C2 no escalan (R4)
])
def test_r4_umbral_de_escalamiento(cat, espera, sube):
    eventos = [ev("1", "A", "llegada", "00:00"), ev("2", "A", "triage", "00:00", categoria=cat)]
    from datetime import timedelta
    corte = parse_dt("2026-12-16T00:00") + timedelta(minutes=espera)
    fila = calcular_cola(procesar(eventos, corte), corte)[0]
    assert fila["escalada"] is sube
    assert fila["categoria_efectiva"] == (cat - 1 if sube else cat)


def test_r4_el_escalamiento_ocurre_una_sola_vez():
    eventos = [ev("1", "A", "llegada", "00:00"), ev("2", "A", "triage", "00:00", categoria=5)]
    from datetime import timedelta
    corte = parse_dt("2026-12-16T00:00") + timedelta(days=2)  # espera enorme
    fila = calcular_cola(procesar(eventos, corte), corte)[0]
    assert fila["categoria_efectiva"] == 4  # no baja a C3, C2 ni C1


def test_eventos_desordenados_producen_el_mismo_resultado():
    corte = parse_dt("2026-12-16T12:00")
    referencia = calcular_cola(procesar(EVENTOS, corte), corte)
    for semilla in range(10):
        barajados = EVENTOS[:]
        random.Random(semilla).shuffle(barajados)
        res = procesar(barajados, corte)
        assert calcular_cola(res, corte) == referencia
        assert sorted(r.event_id for r in res.rechazados) == ["EV-0111", "EV-9001", "EV-9003", "EV-9004"]


def test_evento_tardio_con_hora_anterior_se_reubica():
    # Llega primero el triage y despues la llegada, pero con horas coherentes.
    eventos = [ev("2", "A", "triage", "08:05", categoria=3), ev("1", "A", "llegada", "08:00")]
    res = procesar(eventos)
    assert res.rechazados == []
    assert res.pacientes["A"].estado == engine.EN_ESPERA


def test_evento_mal_formado_se_rechaza():
    malos = [ev("1", "A", "llegada", "08:00"),
             ev("2", "A", "triage", "08:05", categoria=9),
             ev("3", "A", "triage", "08:06"),
             ev("4", "A", "inicio_atencion", "08:07"),
             {"event_id": "5", "paciente_id": "A", "tipo": "teletransporte", "fecha_hora": "2026-12-16T08:08"}]
    res = procesar(malos)
    assert [r.event_id for r in res.rechazados] == ["2", "3", "4", "5"]


def test_dia_completo_hasta_las_1200():
    dc = ESPERADO["dia_completo"]
    corte = parse_dt(dc["corte"])
    res = procesar(EVENTOS, corte)
    assert res.eventos_hasta_corte == dc["eventos_hasta_el_corte"]
    assert len(res.duplicados) == dc["duplicados_ignorados"]
    assert [r.event_id for r in res.rechazados] == dc["rechazados"]
    cola = calcular_cola(res, corte)
    assert [(f["paciente_id"], f["categoria_efectiva"], f["escalada"]) for f in cola] == \
           [(e["paciente_id"], e["categoria_efectiva"], e["escalada"]) for e in dc["cola_esperada"]]


def test_r7_alertas_de_saturacion_del_dia():
    res = procesar(EVENTOS)
    marcas = [a["fecha_hora"] for a in engine.alertas_saturacion(res)]
    assert marcas == ESPERADO["dia_completo"]["alertas_saturacion_a_lo_largo_del_dia"]


def test_r7_maximo_una_alerta_por_hora():
    marcas = [parse_dt(a["fecha_hora"]) for a in engine.alertas_saturacion(procesar(EVENTOS))]
    assert all((b - a).total_seconds() >= 3600 for a, b in zip(marcas, marcas[1:]))


def test_registro_de_cada_cambio_de_estado():
    res = procesar(EVENTOS)
    t = [x for x in res.transiciones if x.paciente_id == "PAC-203"]
    assert [x.destino for x in t][:3] == ["LLEGADO", "EN_ESPERA", "EN_ATENCION"]
    assert t[0].origen is None and t[1].origen == "LLEGADO"
