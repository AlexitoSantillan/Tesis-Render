-- Migración 013: ventana diaria y metadatos de asistencia.
-- La ventana es única por fecha y el flujo de negocio solo registra ENTRADA.
-- Las columnas nuevas de asistencias son compatibles con las filas históricas.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '013') THEN
        RAISE EXCEPTION 'La migración 013 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE asistencia_ventanas (
    id SERIAL PRIMARY KEY,
    fecha DATE NOT NULL UNIQUE,
    abierta_en TIMESTAMPTZ NOT NULL,
    cierra_en TIMESTAMPTZ NOT NULL,
    cerrada_en TIMESTAMPTZ,
    abierta_por INTEGER NOT NULL REFERENCES usuarios(id),
    cerrada_por INTEGER REFERENCES usuarios(id),
    CONSTRAINT asistencia_ventanas_cierra_check CHECK (
        cierra_en = abierta_en + INTERVAL '30 minutes'
    ),
    CONSTRAINT asistencia_ventanas_cierre_check CHECK (
        cerrada_en IS NULL OR cerrada_en >= abierta_en
    )
);

ALTER TABLE asistencias
    ADD COLUMN ventana_id INTEGER REFERENCES asistencia_ventanas(id),
    ADD COLUMN registrado_en TIMESTAMPTZ;

ALTER TABLE asistencias
    ALTER COLUMN registrado_en SET DEFAULT CURRENT_TIMESTAMP;

CREATE UNIQUE INDEX uq_asistencias_entrada_usuario_fecha
    ON asistencias (usuario_id, fecha)
    WHERE tipo = 'ENTRADA';

CREATE INDEX idx_asistencias_fecha
    ON asistencias (fecha);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('013', 'Ventanas diarias y metadatos de asistencia');

COMMIT;
