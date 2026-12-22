-- Esquema PostgreSQL. Se ejecuta una vez al crear el volumen.
-- Fuente de verdad: evento_crudo y asignacion_box. El resto es derivado o auditoria.

CREATE TABLE tiempo_objetivo (
    categoria SMALLINT PRIMARY KEY CHECK (categoria BETWEEN 1 AND 5),
    minutos   INTEGER  NOT NULL CHECK (minutos >= 0)
);
INSERT INTO tiempo_objetivo (categoria, minutos) VALUES (1, 0), (2, 10), (3, 60), (4, 120), (5, 240);

-- Todo evento recibido, tal cual llego (incluye duplicados e invalidos). Solo se agrega.
CREATE TABLE evento_crudo (
    seq         BIGSERIAL PRIMARY KEY,
    event_id    TEXT,
    payload     JSONB       NOT NULL,
    fecha_hora  TIMESTAMP,
    recibido_en TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX evento_crudo_event_id_idx ON evento_crudo (event_id);

-- Resultado de procesar cada evento crudo (derivado, se reconstruye).
CREATE TABLE evento_resultado (
    seq      BIGINT PRIMARY KEY REFERENCES evento_crudo (seq) ON DELETE CASCADE,
    event_id TEXT,
    estado   TEXT NOT NULL CHECK (estado IN ('valido', 'duplicado', 'rechazado')),
    motivo   TEXT
);

-- Registro de cada cambio de estado (derivado, se reconstruye).
CREATE TABLE transicion_estado (
    id          BIGSERIAL PRIMARY KEY,
    paciente_id TEXT      NOT NULL,
    event_id    TEXT      NOT NULL,
    origen      TEXT,
    destino     TEXT      NOT NULL,
    fecha_hora  TIMESTAMP NOT NULL,
    motivo      TEXT
);
CREATE INDEX transicion_paciente_idx ON transicion_estado (paciente_id, fecha_hora);

-- Escalamientos R4 con su motivo (derivado, se reconstruye).
CREATE TABLE escalamiento (
    paciente_id  TEXT PRIMARY KEY,
    de_categoria SMALLINT  NOT NULL,
    a_categoria  SMALLINT  NOT NULL,
    fecha_hora   TIMESTAMP NOT NULL,
    espera_min   INTEGER   NOT NULL,
    motivo       TEXT      NOT NULL
);

-- Alertas. 'saturacion' se reconstruye; 'pendiente_box' se escribe al ocurrir.
CREATE TABLE alerta (
    id         BIGSERIAL PRIMARY KEY,
    tipo       TEXT NOT NULL CHECK (tipo IN ('saturacion', 'pendiente_box')),
    fecha_hora TIMESTAMP,
    detalle    JSONB NOT NULL DEFAULT '{}'::jsonb,
    creada_en  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Una asignacion de box por persona. UNIQUE impide asignar dos veces.
CREATE TABLE asignacion_box (
    paciente_id  TEXT PRIMARY KEY,
    clave        TEXT NOT NULL UNIQUE,
    estado       TEXT NOT NULL CHECK (estado IN ('ASIGNADO', 'PENDIENTE_BOX')),
    box          TEXT,
    intentos     INTEGER NOT NULL DEFAULT 0,
    ultimo_error TEXT,
    creada_en    TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizada  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((estado = 'ASIGNADO') = (box IS NOT NULL))
);

-- Cada llamada al sistema de camas, para metricas de reintentos y latencia.
CREATE TABLE intento_camas (
    id          BIGSERIAL PRIMARY KEY,
    paciente_id TEXT    NOT NULL,
    clave       TEXT    NOT NULL,
    nro         INTEGER NOT NULL,
    resultado   TEXT    NOT NULL CHECK (resultado IN ('ok', 'http_503', 'timeout', 'error')),
    duracion_ms INTEGER NOT NULL,
    creado_en   TIMESTAMPTZ NOT NULL DEFAULT now()
);
