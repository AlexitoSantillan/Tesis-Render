-- Migración 011: visitas con geocerca, ubicaciones y monitoreo seguro.
-- La hora de negocio se calcula siempre en America/Lima desde Flask/SQL.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '011') THEN
        RAISE EXCEPTION 'La migración 011 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE parametros_monitoreo (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    radio_pedido_m NUMERIC(8,2) NOT NULL CHECK (radio_pedido_m > 0),
    radio_permanencia_m NUMERIC(8,2) NOT NULL CHECK (radio_permanencia_m > 0),
    minutos_permanencia INTEGER NOT NULL CHECK (minutos_permanencia > 0),
    precision_max_m NUMERIC(8,2) NOT NULL CHECK (precision_max_m > 0),
    hora_inicio TIME NOT NULL,
    hora_fin TIME NOT NULL,
    dias_activos VARCHAR[] NOT NULL,
    retencion_dias INTEGER NOT NULL CHECK (retencion_dias > 0),
    gap_max_segundos INTEGER NOT NULL CHECK (gap_max_segundos > 0),
    actualizado_por INTEGER REFERENCES usuarios(id),
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT parametros_monitoreo_horario_check CHECK (hora_inicio < hora_fin),
    CONSTRAINT parametros_monitoreo_dias_check CHECK (
        dias_activos <@ ARRAY['LUNES','MARTES','MIERCOLES','JUEVES','VIERNES','SABADO','DOMINGO']::VARCHAR[]
        AND cardinality(dias_activos) > 0
    )
);

INSERT INTO parametros_monitoreo (
    id, radio_pedido_m, radio_permanencia_m, minutos_permanencia,
    precision_max_m, hora_inicio, hora_fin, dias_activos,
    retencion_dias, gap_max_segundos
) VALUES (
    1, 100, 75, 3, 50, '07:30', '17:30',
    ARRAY['LUNES','MARTES','MIERCOLES','JUEVES','VIERNES','SABADO'],
    30, 300
);

CREATE TABLE parametros_monitoreo_historial (
    id SERIAL PRIMARY KEY,
    parametros_id SMALLINT NOT NULL REFERENCES parametros_monitoreo(id),
    configuracion JSONB NOT NULL,
    cambiado_por INTEGER NOT NULL REFERENCES usuarios(id),
    cambiado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE ubicaciones_vendedor
    ADD COLUMN precision_metros NUMERIC(8,2),
    ADD COLUMN simulada BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX idx_ubicaciones_vendedor_fecha
    ON ubicaciones_vendedor (vendedor_id, registrado_en);

ALTER TABLE visitas
    ADD COLUMN origen VARCHAR(12) NOT NULL DEFAULT 'DECLARADA',
    ADD COLUMN pedido_id INTEGER REFERENCES pedidos(id),
    ADD COLUMN resultado VARCHAR(12) NOT NULL DEFAULT 'SIN_COMPRA',
    ADD COLUMN motivo_sin_compra VARCHAR(24),
    ADD COLUMN precision_metros NUMERIC(8,2),
    ADD COLUMN ubicacion_simulada BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN fuera_de_ruta BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN pedido_a_distancia BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN sin_ubicacion BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN verificacion_gps VARCHAR(16) NOT NULL DEFAULT 'PENDIENTE',
    ADD COLUMN permanencia_segundos INTEGER,
    ADD COLUMN verificada_en TIMESTAMPTZ,
    ADD COLUMN registrado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ADD CONSTRAINT visitas_origen_check
        CHECK (origen IN ('PEDIDO','DECLARADA')),
    ADD CONSTRAINT visitas_resultado_check
        CHECK (resultado IN ('CON_PEDIDO','SIN_COMPRA')),
    ADD CONSTRAINT visitas_motivo_check
        CHECK (motivo_sin_compra IS NULL OR motivo_sin_compra IN (
            'CLIENTE_AUSENTE','TIENDA_CERRADA','SIN_DINERO',
            'TIENE_STOCK','SIN_INTERES','OTRO'
        )),
    ADD CONSTRAINT visitas_verificacion_check
        CHECK (verificacion_gps IN ('PENDIENTE','VERIFICADA','SIN_EVIDENCIA')),
    ADD CONSTRAINT visitas_permanencia_check
        CHECK (permanencia_segundos IS NULL OR permanencia_segundos >= 0),
    ADD CONSTRAINT visitas_precision_check
        CHECK (precision_metros IS NULL OR precision_metros >= 0);

UPDATE visitas
SET origen = 'DECLARADA',
    resultado = 'SIN_COMPRA',
    motivo_sin_compra = 'OTRO',
    verificacion_gps = 'PENDIENTE',
    registrado_en = (
        (fecha + COALESCE(hora_inicio, TIME '00:00:00'))
        AT TIME ZONE 'America/Lima'
    );

-- La fila histórica no tenía resultado/motivo; se normaliza antes de añadir
-- la restricción de coherencia que exige motivo para SIN_COMPRA.
ALTER TABLE visitas
    ADD CONSTRAINT visitas_resultado_motivo_check
        CHECK (
            (resultado = 'CON_PEDIDO' AND motivo_sin_compra IS NULL)
            OR (resultado = 'SIN_COMPRA' AND motivo_sin_compra IS NOT NULL)
        );

CREATE INDEX idx_visitas_vendedor_fecha
    ON visitas (vendedor_id, fecha);

CREATE INDEX idx_visitas_cliente_fecha
    ON visitas (cliente_id, fecha);

CREATE TABLE accesos_monitoreo (
    id SERIAL PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    accion VARCHAR(24) NOT NULL CHECK (
        accion IN ('DESBLOQUEO','DESBLOQUEO_FALLIDO','VER_EN_VIVO','VER_RECORRIDO')
    ),
    ip VARCHAR(64),
    creado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_accesos_monitoreo_usuario_fecha
    ON accesos_monitoreo (usuario_id, creado_en);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('011', 'Visitas con geocerca, ubicaciones y monitoreo seguro');

COMMIT;
