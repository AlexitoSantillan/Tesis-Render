-- Migración 012: clave propia, intentos, retención y auditoría de monitoreo.
-- No almacena la clave en claro ni la expone en respuestas.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '012') THEN
        RAISE EXCEPTION 'La migración 012 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE clave_monitoreo (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    hash TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    actualizada_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizada_por INTEGER REFERENCES usuarios(id)
);

CREATE TABLE monitoreo_intentos (
    usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id),
    fallos_consecutivos INTEGER NOT NULL DEFAULT 0 CHECK (fallos_consecutivos >= 0),
    bloqueada_hasta TIMESTAMPTZ NULL
);

ALTER TABLE accesos_monitoreo
    DROP CONSTRAINT IF EXISTS accesos_monitoreo_accion_check;

ALTER TABLE accesos_monitoreo
    ADD CONSTRAINT accesos_monitoreo_accion_check CHECK (
        accion IN (
            'DESBLOQUEO','DESBLOQUEO_FALLIDO','BLOQUEADO',
            'CLAVE_CREADA','CLAVE_CAMBIADA',
            'VER_EN_VIVO','VER_RECORRIDO'
        )
    );

UPDATE parametros_monitoreo
SET retencion_dias = 90
WHERE id = 1 AND retencion_dias = 30;

CREATE INDEX idx_visitas_fecha_vendedor
    ON visitas (fecha, vendedor_id);

CREATE INDEX idx_ubicaciones_vendedor_registrado_desc
    ON ubicaciones_vendedor (vendedor_id, registrado_en DESC);

CREATE INDEX idx_ubicaciones_vendedor_lima_fecha
    ON ubicaciones_vendedor (
        vendedor_id,
        ((registrado_en AT TIME ZONE 'America/Lima')::date),
        registrado_en
    );

CREATE INDEX idx_clientes_coordenadas
    ON clientes (latitud, longitud);

CREATE INDEX idx_visitas_estado_fecha_cliente
    ON visitas (fecha, verificacion_gps, vendedor_id, cliente_id);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('012', 'Clave propia, intentos y ajustes de monitoreo');

COMMIT;
