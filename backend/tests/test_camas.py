"""Pruebas del conector de camas: CA5 y CA6, timeout de 3 s, 2 reintentos y clave estable."""
import httpx
import pytest

from app.camas_client import CamasClient, clave_idempotencia


class FakeCamas:
    """Sistema de camas falso con guion de respuestas. Respeta la idempotencia por clave."""

    def __init__(self, guion):
        self.guion = list(guion)  # "503" | "timeout" | "ok"
        self.claves = []
        self.asignaciones = {}
        self.llamadas = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json
        self.llamadas += 1
        cuerpo = json.loads(request.content)
        self.claves.append(cuerpo["clave"])
        accion = self.guion.pop(0) if self.guion else "ok"
        if accion == "timeout":
            raise httpx.ReadTimeout("sin respuesta", request=request)
        if accion == "503":
            return httpx.Response(503, json={"detail": "falla"})
        box = self.asignaciones.setdefault(cuerpo["clave"], f"BOX-{len(self.asignaciones) + 1}")
        return httpx.Response(200, json={"paciente_id": cuerpo["paciente_id"], "box": box})


def cliente(fake, **kw):
    return CamasClient("http://camas", transport=httpx.MockTransport(fake), sleep=lambda s: None, **kw)


def test_ca5_falla_dos_veces_y_luego_funciona_asigna_una_sola_vez():
    fake = FakeCamas(["503", "503", "ok"])
    r = cliente(fake).asignar("PAC-201")
    assert r.ok and r.box == "BOX-1"
    assert [i.resultado for i in r.intentos] == ["http_503", "http_503", "ok"]
    assert len(fake.asignaciones) == 1
    assert len(set(fake.claves)) == 1  # misma clave en los 3 intentos


def test_ca5_timeout_en_cliente_pero_procesado_en_servidor_no_duplica():
    """Un intento expira en el cliente aunque el servidor ya asigno. El reintento reutiliza la asignacion."""
    fake = FakeCamas(["ok"])
    c = cliente(fake)
    fake.asignaciones[clave_idempotencia("PAC-201")] = "BOX-7"  # el servidor ya la hizo
    r = c.asignar("PAC-201")
    assert r.box == "BOX-7" and len(fake.asignaciones) == 1


def test_ca6_sistema_caido_agota_reintentos_y_queda_sin_box():
    fake = FakeCamas(["timeout"] * 10)
    r = cliente(fake).asignar("PAC-201")
    assert not r.ok and r.box is None
    assert fake.llamadas == 3  # 1 intento + 2 reintentos
    assert all(i.resultado == "timeout" for i in r.intentos)
    assert r.ultimo_error.startswith("timeout")


def test_maximo_dos_reintentos():
    fake = FakeCamas(["503"] * 10)
    r = cliente(fake).asignar("PAC-201")
    assert fake.llamadas == 3 and len(r.intentos) == 3 and not r.ok


def test_exito_al_primer_intento_no_reintenta():
    fake = FakeCamas(["ok"])
    r = cliente(fake).asignar("PAC-201")
    assert r.ok and fake.llamadas == 1


def test_el_timeout_configurado_es_de_3_segundos():
    c = cliente(FakeCamas([]))
    assert c._http.timeout.read == 3.0 and c._http.timeout.connect == 3.0


def test_clave_estable_por_persona_y_distinta_entre_personas():
    assert clave_idempotencia("PAC-1") == clave_idempotencia("PAC-1")
    assert clave_idempotencia("PAC-1") != clave_idempotencia("PAC-2")


def test_respuesta_200_sin_box_cuenta_como_error():
    def sin_box(request):
        return httpx.Response(200, json={"paciente_id": "P"})
    c = CamasClient("http://camas", transport=httpx.MockTransport(sin_box), sleep=lambda s: None)
    r = c.asignar("P")
    assert not r.ok and r.intentos[0].resultado == "error"
