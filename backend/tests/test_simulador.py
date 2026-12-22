"""Pruebas contra el sistema de camas simulado real (en proceso), con semilla y modo rapido."""
import importlib.util
import random
import sys
from pathlib import Path

import httpx
import pytest

SIM = Path(__file__).resolve().parents[2] / "camas-sim" / "app.py"
pytest.importorskip("fastapi")
if not SIM.exists():
    pytest.skip("camas-sim no disponible", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from app.camas_client import CamasClient, clave_idempotencia  # noqa: E402

spec = importlib.util.spec_from_file_location("camas_sim", SIM)
sim = importlib.util.module_from_spec(spec)
sys.modules["camas_sim"] = sim
spec.loader.exec_module(sim)


class SyncASGI(httpx.BaseTransport):
    """Conecta el conector sincrono al simulador en proceso."""

    def __init__(self, tc: TestClient):
        self.tc = tc

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        r = self.tc.request(request.method, request.url.path, content=request.content,
                            headers={"content-type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)


def semilla_con_patron(patron):
    """Busca una semilla cuyas primeras llamadas fallen segun `patron` (True = 503)."""
    for s in range(5000):
        rng = random.Random(s)
        obtenido = []
        for _ in patron:
            rng.uniform(0, 6)
            obtenido.append(rng.random() < 0.2)
        if obtenido == list(patron):
            return s
    raise AssertionError("sin semilla")


@pytest.fixture
def tc():
    with TestClient(sim.app) as c:
        yield c


def configurar(tc, **kw):
    r = tc.post("/admin/config", json={"fast": True, "fail_rate": 0.2, "caido": False, "reiniciar": True, **kw})
    assert r.status_code == 200


def test_ca5_simulador_falla_dos_veces_y_luego_asigna_una_sola_vez(tc):
    configurar(tc, seed=semilla_con_patron([True, True, False]))
    c = CamasClient("http://camas", transport=SyncASGI(tc), sleep=lambda s: None)
    r = c.asignar("PAC-201")
    assert [i.resultado for i in r.intentos] == ["http_503", "http_503", "ok"]
    estado = tc.get("/estado").json()
    assert estado["total"] == 1 and estado["personas_con_mas_de_un_box"] == []
    assert estado["llamadas_recibidas"] == 3


def test_misma_clave_devuelve_el_mismo_box(tc):
    configurar(tc, seed=1, fail_rate=0.0)
    cuerpo = {"paciente_id": "PAC-1", "clave": clave_idempotencia("PAC-1")}
    a = tc.post("/asignar", json=cuerpo).json()
    b = tc.post("/asignar", json=cuerpo).json()
    assert a == b
    assert tc.get("/estado").json()["total"] == 1


def test_personas_distintas_reciben_boxes_distintos(tc):
    configurar(tc, seed=1, fail_rate=0.0)
    boxes = {tc.post("/asignar", json={"paciente_id": f"P{i}", "clave": f"k{i}"}).json()["box"] for i in range(8)}
    assert len(boxes) == 8


def test_misma_semilla_repite_la_secuencia_de_fallos(tc):
    def secuencia():
        configurar(tc, seed=7)
        return [tc.post("/asignar", json={"paciente_id": f"P{i}", "clave": f"k{i}"}).status_code for i in range(15)]
    assert secuencia() == secuencia()
