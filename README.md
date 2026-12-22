# Urgencia: quién sigue y a quién se le pasó el tiempo

Servicio que recibe los eventos de una urgencia, calcula quién debe ser atendido a continuación, escala a quien espera demasiado, alerta la saturación y asigna box a través de un sistema de camas que falla a veces.

Datos 100 % ficticios. Fecha de referencia: 16-12-2026.

## Cómo levantarlo

Requisitos: Docker Desktop.

```bash
cp .env.example .env          # ajuste POSTGRES_PASSWORD
docker compose up -d --build --wait
```

| URL | Contenido |
|---|---|
| http://localhost:8080 | Centro de mando del turno (UI) |
| http://localhost:8080/docs | Documentación interactiva de la API (OpenAPI) |
| http://localhost:8080/camas/estado | Estado del sistema de camas simulado |

Al iniciar con la base vacía se cargan los 311 eventos de `data/eventos.jsonl`.

### Pruebas

```powershell
powershell -ExecutionPolicy Bypass -File scripts/test.ps1    # 33 pruebas unitarias y de aceptación (en contenedor)
powershell -ExecutionPolicy Bypass -File scripts/smoke.ps1   # 17 verificaciones de punta a punta contra el stack
```

No requieren Python local. `test.ps1` usa una imagen `python:3.12-slim`.

## 1. Arquitectura

```
Navegador ──> Nginx :8080 ──┬── /         UI React (estáticos compilados)
                            ├── /api/*    Backend FastAPI ──┬── PostgreSQL 16
                            │                               └── Conector ──> Sistema de camas simulado
                            └── /camas/*  Sistema de camas simulado (inspección)
```

| Servicio | Tecnología | Responsabilidad |
|---|---|---|
| `nginx` | Nginx 1.27 | Sirve la UI, proxy inverso, gzip, cabeceras de seguridad (CSP, nosniff, DENY). |
| `backend` | Python 3.12, FastAPI, psycopg 3 | Motor de eventos, cola, escalamiento, alertas, conector de camas, métricas. |
| `camas-sim` | FastAPI | Implementa el contrato `POST /asignar` y `GET /estado`, con semilla, modo rápido y modo caído. |
| `db` | PostgreSQL 16 | Eventos crudos, resultados, transiciones, escalamientos, alertas, asignaciones e intentos. |

### Decisión central: event sourcing con proyección pura

- `evento_crudo` guarda todo lo recibido, tal cual y en orden de recepción (incluidos duplicados e inválidos). Es la fuente de verdad y solo se agrega.
- `app/engine.py` es una función pura: `procesar(eventos, corte) -> estado`. No toca la base, así que se prueba sin infraestructura.
- Las tablas `evento_resultado`, `transicion_estado`, `escalamiento` y `alerta (saturacion)` son proyecciones. Se reconstruyen en una transacción cada vez que entra un evento.
- Ventajas:
  - **Tolerancia al desorden**: un evento tardío se reubica en su lugar cronológico y el estado se recalcula.
  - **Reproducibilidad**: cualquier hora del día se consulta con `?corte=2026-12-16T11:05`.
  - **Idempotencia**: el resultado depende del conjunto de `event_id` únicos, no de cuántas veces llegaron.
- Costo aceptado: reprocesar todo es O(n) por evento. Con unos 300 eventos por turno tarda milisegundos. A mayor escala se haría una proyección incremental con instantáneas.

`asignacion_box` e `intento_camas` no son proyecciones. Registran efectos externos y se escriben al ocurrir.

### Reloj simulado

Los datos son de un día pasado. El "ahora" del servicio es la hora del último evento recibido, y todas las consultas aceptan `corte` para viajar en el tiempo. La UI lo expone como una barra de tiempo.

## 2. Modelo de estados

```
            llegada           triage(C1..C5)         inicio_atencion(box)        alta
  (nuevo) ──────────> LLEGADO ─────────────> EN_ESPERA ───────────────> EN_ATENCION ─────> ALTA
                                                │                           │
                                                │ asignación de box          └── hospitalizacion ──> HOSPITALIZADO
                                                ├─ ASIGNADO
                                                └─ PENDIENTE_BOX (sigue EN_ESPERA y en la cola)
```

- Cualquier evento que no corresponda al estado actual se **rechaza con motivo** y no altera el estado. Ejemplos: alta sin triage, triage sin llegada, segunda llegada, inicio sin triage.
- Cada transición aceptada queda en `transicion_estado` (origen, destino, evento, hora, motivo). Consulta: `GET /api/pacientes/{id}/historial`.
- El estado de box es ortogonal al clínico. Una persona `PENDIENTE_BOX` sigue `EN_ESPERA` y no sale de la cola (R6).

## 3. Modelo de priorización

| Regla | Implementación |
|---|---|
| R2 Objetivos | Tabla `tiempo_objetivo` (C1 0, C2 10, C3 60, C4 120, C5 240 min). |
| R3 Orden | `(categoria_efectiva ASC, hora_triage ASC, paciente_id)`. Mayor espera = triage más antiguo. `paciente_id` solo desempata de forma determinista. |
| R4 Escalamiento | Si la categoría del triage es C3, C4 o C5 y `espera > 2 × objetivo`, sube **una** categoría. Es estrictamente mayor: 240 min en C4 no escala, 241 sí. No hay cascada: C5 escala solo hasta C4. Se registra el motivo: `escalada de C4 a C3: espera 245 min > 2 x 120 min`. |
| "Excedido" | `espera > objetivo` de la categoría del triage. |
| R7 Saturación | En el instante de cada evento aceptado se cuentan las personas esperando con categoría **vigente** C3 (incluye las escaladas desde C4). Si son 5 o más y pasaron 60 min o más desde la alerta anterior, se emite una alerta. |

### Supuestos y cómo se resolvieron

1. **Orden de eventos con la misma hora.** Se ordena por `fecha_hora` y luego por ciclo de vida (llegada < triage < inicio < cierre). Así un triage y una llegada del mismo minuto no producen un rechazo falso.
2. **Duplicados.** Gana la primera aparición de un `event_id`. Las siguientes se ignoran aunque cambien el contenido.
3. **Granularidad de R7.** El enunciado no dice cada cuánto se evalúa. Probé dos interpretaciones contra `ejemplos_aceptacion.json`:
   - Evaluar minuto a minuto da 12 alertas (07:14, 08:14, 10:06, 11:06…) y **no coincide**.
   - Evaluar cuando llega un evento, que es cuando el servicio "se entera", da exactamente las 11 marcas esperadas. Es la que se adoptó.
4. **Minutos de espera.** Son minutos enteros transcurridos (`floor`). Los eventos no traen segundos.
5. **Asignar box no es `inicio_atencion`.** La asignación reserva un box en el sistema de camas. El cambio clínico a `EN_ATENCION` llega por el evento `inicio_atencion` del sistema de triage.

## 4. Conector de camas (R5, R6)

- `httpx` con `Timeout(3.0)` por intento. Como máximo 1 intento más 2 reintentos, con pausa lineal de 0,2 y 0,4 s.
- **Clave de idempotencia estable**: `asig-` + SHA-256(paciente_id). Es la misma en todos los reintentos y en cualquier llamada futura para esa persona.
- **Caso de carrera cubierto**: si el servidor asignó pero la respuesta llegó después de los 3 s, el reintento con la misma clave devuelve el mismo box. El simulador confirma la asignación antes de dormir la latencia, que es justo el caso que pone a prueba esta propiedad.
- **Tres barreras contra la doble asignación**:
  1. Lock por persona en el backend.
  2. Clave idempotente en el sistema de camas.
  3. `PRIMARY KEY (paciente_id)` y `UNIQUE (clave)` en `asignacion_box`. Un `ON CONFLICT ... WHERE estado <> 'ASIGNADO'` impide sobrescribir una asignación existente.
- Al agotar los reintentos la persona queda `PENDIENTE_BOX`, se inserta una alerta `pendiente_box` y sigue en la cola. Puede reintentarse después con la misma clave.
- Cada intento queda en `intento_camas` (resultado, duración), que alimenta `/api/metricas`.

### Simulador

- Latencia uniforme de 0 a 6 s y falla HTTP 503 con probabilidad 0,2.
- `CAMAS_SEED` fija la secuencia de fallos y latencias.
- `CAMAS_FAST=1` divide las esperas por 10.
- `POST /admin/config` cambia semilla, modo rápido, tasa de falla y modo caído en caliente. La UI usa esto para demostrar CA6.

## 5. Cómo validé los casos límite

| Criterio | Prueba |
|---|---|
| CA1 | `test_ca1_orden_de_la_cola_a_las_1105`: orden y campos exactos de `ejemplos_aceptacion.json`. |
| CA2 | `test_ca2_escalamiento_registra_el_motivo`: 245 min, C4 a C3, texto del motivo exacto. |
| CA3 | `test_ca3_evento_repetido_no_cambia_el_estado`: cola, transiciones y rechazos idénticos con y sin repetidos. |
| CA4 | `test_ca4_alta_antes_del_triage_se_rechaza_y_se_informa`. |
| CA5 | Con un falso guionado (503, 503, ok) y **contra el simulador real** con una semilla que produce ese patrón: 3 llamadas, 1 asignación, misma clave. |
| CA6 | Timeouts en los 3 intentos dan `PENDIENTE_BOX`. En la prueba de humo: simulador caído, la persona sigue en la cola y al reintentar se recupera. |
| Día completo | 161 eventos, 5 duplicados, rechazos `EV-9001, EV-9003, EV-9004, EV-0111` y la cola de 25 en orden exacto al corte 12:00. |
| R7 | Las 11 marcas exactas y separación de 60 min o más. |
| R4 límites | Parametrizado: 120/121, 240/241, 480/481. C1 y C2 nunca escalan. C5 no escala dos veces. |
| Desorden | Se barajan los 311 eventos con 10 semillas y la cola y los rechazos son idénticos. Un triage recibido antes que su llegada se reubica. |
| Mal formados | Categoría 9, triage sin categoría, inicio sin box, tipo desconocido. |
| Doble asignación | `GET /camas/estado` informa `personas_con_mas_de_un_box: []` tras asignar dos veces. |

## 6. API

| Método | Ruta | Uso |
|---|---|---|
| POST | `/api/eventos` | Recibe un evento o una lista. Devuelve `valido`, `duplicado` o `rechazado` con motivo. |
| GET | `/api/cola?corte=&pacientes=` | Cola priorizada con escalamiento, espera, objetivo y estado de box. |
| GET | `/api/resumen?corte=` | KPI del turno. |
| GET | `/api/calidad?corte=` | Duplicados y rechazados con motivo. |
| GET | `/api/alertas?corte=` | Saturación y pendientes de box. |
| GET | `/api/timeline?paso=` | Serie del día para el gráfico. |
| GET | `/api/metricas?corte=` | Reintentos, fallas, latencia, asignados y pendientes. Atendidos fuera de tiempo. |
| GET | `/api/pacientes/{id}/historial` | Cada cambio de estado, escalamiento y box. |
| POST | `/api/asignar/{id}` | Asigna box vía conector. |
| POST | `/api/asignar-siguiente` | Asigna box a la primera persona de la cola sin box. |
| POST | `/api/simulacion/cargar` | Reinicia y recarga `eventos.jsonl`. |

## 7. UI

La UI es un extra: el enunciado la deja fuera de alcance. Usa la identidad de UC CHRISTUS tomada de `via.ucchristus.ai`: púrpura `#671E75`, azul `#307FE2` y tipografía Inter. Tiene modo claro y oscuro.

La organicé con el principio de "respuesta primero":
- El titular de cada sección es la conclusión, por ejemplo "Saturación en C3: 12 personas esperan (umbral 5)".
- Los KPI separan grupos sin traslape: en espera, sobre el objetivo, escalados, en C3, boxes y pendientes.
- Cada gráfico responde una pregunta concreta.
- Accesibilidad: el estado nunca se comunica solo con color, el foco es visible y se respeta `prefers-reduced-motion`.

![UI](docs/ui.png)

## 8. Uso de IA

Herramienta: **Kiro** (agente de IA en el IDE).

**Lo que hizo la IA:**
- Analizó el enunciado y los datos. Encontró los 9 `event_id` repetidos y los 5 eventos sospechosos (`EV-9001`…`EV-0111`).
- Propuso la arquitectura y escribió el código del motor, el conector, el simulador, la API, la UI, Docker y las pruebas.
- Extrajo los colores corporativos de la hoja CSS de `via.ucchristus.ai`, porque el sitio es una SPA sin contenido legible sin JavaScript.

**Lo que se corrigió o decidió durante el trabajo, verificado contra los datos:**
1. **Alertas R7.** La primera versión evaluaba minuto a minuto y producía 12 alertas desfasadas (08:14 en vez de 08:18). Se cambió a evaluar al llegar cada evento, lo que reproduce las 11 marcas exactas.
2. **Objetivo mostrado en escalados.** La UI mostraba el objetivo de la categoría escalada ("objetivo 10") mientras el motivo decía "2 × 60". Se unificó con el objetivo de la categoría del triage.
3. **Mensaje de CA4.** "alta antes de la atencion" se cambió a "alta sin triage previo", que es lo que pide el criterio.
4. **Idempotencia ante timeout.** Se hizo explícito en el simulador que la asignación se confirma antes de la latencia. Sin eso, el caso de "timeout pero procesado" no se pondría a prueba.
5. **Ruido de la terminal Windows.** Las pruebas se ejecutan en contenedor y escriben su resultado a archivo (`scripts/*-result.txt`).

**Revisión humana pendiente o recomendada:** validar con el jurado la interpretación de R7 (evaluación por evento), que es un supuesto documentado.

## Estructura

```
02_Proyecto/
├── backend/        app/engine.py (motor puro), camas_client.py, db.py, main.py, tests/
├── camas-sim/      sistema de camas simulado
├── db/init.sql     esquema PostgreSQL
├── frontend/       React + Vite
├── nginx/          Dockerfile multi-etapa y configuración
├── data/           archivos del desafío
├── scripts/        test.ps1, smoke.ps1, verify.cmd
└── docker-compose.yml
```
