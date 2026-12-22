"""Conector al sistema de camas (R5 y R6).

- Espera como maximo 3 s por intento.
- Reintenta hasta 2 veces (3 intentos en total).
- Usa la misma clave de idempotencia en todos los intentos, de modo que un
  intento que expiro en el cliente pero se proceso en el servidor no genera un
  segundo box.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import httpx

TIMEOUT_S = 3.0
MAX_REINTENTOS = 2


def clave_idempotencia(paciente_id: str) -> str:
    """Clave estable por persona: la misma persona siempre produce la misma clave."""
    return "asig-" + hashlib.sha256(paciente_id.encode("utf-8")).hexdigest()[:24]


@dataclass
class Intento:
    nro: int
    resultado: str  # ok | http_503 | timeout | error
    duracion_ms: int
    detalle: Optional[str] = None


@dataclass
class ResultadoAsignacion:
    paciente_id: str
    clave: str
    box: Optional[str] = None
    intentos: list[Intento] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.box is not None

    @property
    def ultimo_error(self) -> Optional[str]:
        for i in reversed(self.intentos):
            if i.resultado != "ok":
                return f"{i.resultado}" + (f": {i.detalle}" if i.detalle else "")
        return None


class CamasClient:
    def __init__(self, base_url: str, timeout_s: float = TIMEOUT_S, max_reintentos: int = MAX_REINTENTOS,
                 espera_entre_intentos_s: float = 0.2,
                 transport: Optional[httpx.BaseTransport] = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.max_reintentos = max_reintentos
        self.espera = espera_entre_intentos_s
        self._sleep = sleep
        self._http = httpx.Client(base_url=base_url, timeout=httpx.Timeout(timeout_s),
                                  transport=transport)

    def asignar(self, paciente_id: str) -> ResultadoAsignacion:
        clave = clave_idempotencia(paciente_id)
        res = ResultadoAsignacion(paciente_id, clave)
        for nro in range(1, self.max_reintentos + 2):
            inicio = time.perf_counter()
            try:
                r = self._http.post("/asignar", json={"paciente_id": paciente_id, "clave": clave})
                ms = int((time.perf_counter() - inicio) * 1000)
                if r.status_code == 200:
                    box = r.json().get("box")
                    if box:
                        res.intentos.append(Intento(nro, "ok", ms))
                        res.box = box
                        return res
                    res.intentos.append(Intento(nro, "error", ms, "respuesta sin box"))
                elif r.status_code == 503:
                    res.intentos.append(Intento(nro, "http_503", ms))
                else:
                    res.intentos.append(Intento(nro, "error", ms, f"HTTP {r.status_code}"))
            except httpx.TimeoutException:
                ms = int((time.perf_counter() - inicio) * 1000)
                res.intentos.append(Intento(nro, "timeout", ms, f"sin respuesta en {self._http.timeout.read}s"))
            except (httpx.HTTPError, ValueError) as exc:
                ms = int((time.perf_counter() - inicio) * 1000)
                res.intentos.append(Intento(nro, "error", ms, type(exc).__name__))
            if nro <= self.max_reintentos:
                self._sleep(self.espera * nro)
        return res

    def estado(self) -> dict:
        r = self._http.get("/estado")
        r.raise_for_status()
        return r.json()

    def close(self) -> None:
        self._http.close()
