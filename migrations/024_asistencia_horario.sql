-- Migracion 024: horario oficial y tolerancia para el tablero de asistencia.
-- No modifica la duracion ni la forma de apertura de asistencia_ventanas.

BEGIN;

CREATE TABLE IF NOT EXISTS parametros_asistencia (
    id SMALLINT PRIMARY KEY,
    hora_entrada_oficial TIME NOT NULL DEFAULT TIME '07:30',
    tolerancia_minutos INTEGER NOT NULL DEFAULT 40,
    temprano_hasta TIME NOT NULL DEFAULT TIME '07:45',
    dias_laborales VARCHAR(10)[] NOT NULL DEFAULT ARRAY[
        'LUNES', 'MARTES', 'MIERCOLES', 'JUEVES', 'VIERNES', 'SABADO'
    ]::VARCHAR(10)[],
    actualizado_por INTEGER REFERENCES usuarios(id),
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT parametros_asistencia_id_check CHECK (id = 1),
    CONSTRAINT parametros_asistencia_tolerancia_check
        CHECK (tolerancia_minutos BETWEEN 0 AND 240),
    CONSTRAINT parametros_asistencia_temprano_check
        CHECK (temprano_hasta >= hora_entrada_oficial
               AND temprano_hasta <= hora_entrada_oficial
                                      + make_interval(mins => tolerancia_minutos)),
    CONSTRAINT parametros_asistencia_dias_check
        CHECK (
            cardinality(dias_laborales) > 0
            AND dias_laborales <@ ARRAY[
                'LUNES', 'MARTES', 'MIERCOLES', 'JUEVES',
                'VIERNES', 'SABADO', 'DOMINGO'
            ]::VARCHAR(10)[]
        )
);

CREATE TABLE IF NOT EXISTS parametros_asistencia_historial (
    id SERIAL PRIMARY KEY,
    parametros_id SMALLINT NOT NULL REFERENCES parametros_asistencia(id),
    hora_entrada_oficial TIME NOT NULL,
    tolerancia_minutos INTEGER NOT NULL,
    temprano_hasta TIME NOT NULL,
    dias_laborales VARCHAR(10)[] NOT NULL,
    cambiado_por INTEGER REFERENCES usuarios(id),
    cambiado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_parametros_asistencia_historial_fecha
    ON parametros_asistencia_historial (cambiado_en DESC);

INSERT INTO parametros_asistencia (
    id, hora_entrada_oficial, tolerancia_minutos, temprano_hasta, dias_laborales
)
VALUES (
    1, TIME '07:30', 40, TIME '07:45',
    ARRAY['LUNES', 'MARTES', 'MIERCOLES', 'JUEVES', 'VIERNES', 'SABADO']
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('024', 'Horario oficial y tolerancia del tablero de asistencia')
ON CONFLICT (version) DO NOTHING;

COMMIT;
