"""Sistema de camas simulado. Cumple el contrato de sistema_camas_simulado.md.

- POST /asignar  {"paciente_id", "clave"} -> {"paciente_id", "box"}
    * tarda entre 0 y 6 s y responde 503 una de cada cinco veces
    * una clave ya vista devuelve el mismo box y no asigna otro
- GET  /estado   lista las asignaciones hechas
Extras para pruebas: semilla, modo rapido (esperas / 10) y modo caido.
"""
import asyncio
import os
import random
import threading
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

BOXES = [f"BOX-{i}" for i in range(1, 9)]
MAX_LATENCIA_S = 6.0

app = FastAPI(title="Sistema de camas simulado", version="1.0.0")


class Config:
    def __init__(self) -> None:
        self.seed: Optional[int] = int(os.getenv("CAMAS_SEED")) if os.getenv("CAMAS_SEED") else None
        self.fast: bool = os.getenv("CAMAS_FAST", "0") == "1"
        self.fail_rate: float = float(os.getenv("CAMAS_FAIL_RATE", "0.2"))
        self.caido: bool = False
        self.rng = random.Random(self.seed)
        self.lock = threading.Lock()
        self.asignaciones: dict[str, dict] = {}  # clave -> asignacion
        self.siguiente_box = 0
        self.llamadas = 0

    def reset(self) -> None:
        with self.lock:
            self.rng = random.Random(self.seed)
            self.asignaciones.clear()
            self.siguiente_box = 0
            self.llamadas = 0


cfg = Config()


class AsignarIn(BaseModel):
    paciente_id: str = Field(min_length=1)
    clave: str = Field(min_length=1)


class ConfigIn(BaseModel):
    seed: Optional[int] = None
    fast: Optional[bool] = None
    fail_rate: Optional[float] = Field(default=None, ge=0, le=1)
    caido: Optional[bool] = None
    reiniciar: bool = False


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/asignar")
async def asignar(body: AsignarIn):
    with cfg.lock:
        cfg.llamadas += 1
        # Se decide todo al recibir la llamada: la secuencia depende solo de la semilla.
        espera = cfg.rng.uniform(0, MAX_LATENCIA_S)
        falla = cfg.rng.random() < cfg.fail_rate
        caido = cfg.caido
        previa = cfg.asignaciones.get(body.clave)
        if not (falla or caido):
            if previa is None:
                # Se confirma antes de dormir: si el cliente corta por timeout la
                # asignacion ya existe y el reintento con la misma clave la reutiliza.
                previa = {"paciente_id": body.paciente_id, "clave": body.clave,
                          "box": BOXES[cfg.siguiente_box % len(BOXES)]}
                cfg.siguiente_box += 1
                cfg.asignaciones[body.clave] = previa
    if cfg.fast:
        espera /= 10
    if caido:
        await asyncio.sleep(MAX_LATENCIA_S / (10 if cfg.fast else 1) * 2)  # no responde a tiempo
        raise HTTPException(status_code=503, detail="sistema de camas caido")
    await asyncio.sleep(espera)
    if falla:
        raise HTTPException(status_code=503, detail="falla simulada del sistema de camas")
    return {"paciente_id": previa["paciente_id"], "box": previa["box"]}


@app.get("/estado")
def estado():
    with cfg.lock:
        items = list(cfg.asignaciones.values())
    por_persona: dict[str, int] = {}
    for a in items:
        por_persona[a["paciente_id"]] = por_persona.get(a["paciente_id"], 0) + 1
    return {
        "asignaciones": items,
        "total": len(items),
        "personas_con_mas_de_un_box": [p for p, n in por_persona.items() if n > 1],
        "llamadas_recibidas": cfg.llamadas,
        "config": {"seed": cfg.seed, "fast": cfg.fast, "fail_rate": cfg.fail_rate, "caido": cfg.caido},
    }


@app.post("/admin/config")
def configurar(body: ConfigIn):
    """Ajusta el simulador en caliente (semilla, modo rapido, tasa de falla, modo caido)."""
    if body.seed is not None:
        cfg.seed = body.seed
        cfg.rng = random.Random(cfg.seed)
    if body.fast is not None:
        cfg.fast = body.fast
    if body.fail_rate is not None:
        cfg.fail_rate = body.fail_rate
    if body.caido is not None:
        cfg.caido = body.caido
    if body.reiniciar:
        cfg.reset()
    return estado()["config"]
