-- Migración 014: registro facial privado y auditoría de verificaciones.
-- Los embeddings se almacenan cifrados desde services/rostro_service.py.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '014') THEN
        RAISE EXCEPTION 'La migración 014 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE usuarios_rostros (
    id SERIAL PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    foto_perfil_ruta TEXT NOT NULL,
    modelo_version VARCHAR(100) NOT NULL,
    estado VARCHAR(10) NOT NULL DEFAULT 'ACTIVO',
    registrado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    registrado_por INTEGER NOT NULL REFERENCES usuarios(id),
    autorizado_por INTEGER REFERENCES usuarios(id),
    revocado_en TIMESTAMPTZ,
    revocado_por INTEGER REFERENCES usuarios(id),
    motivo_revocacion TEXT,
    CONSTRAINT usuarios_rostros_estado_check
        CHECK (estado IN ('ACTIVO', 'REVOCADO')),
    CONSTRAINT usuarios_rostros_revocacion_check
        CHECK (
            (estado = 'ACTIVO' AND revocado_en IS NULL AND revocado_por IS NULL)
            OR
            (estado = 'REVOCADO' AND revocado_en IS NOT NULL)
        )
);

CREATE UNIQUE INDEX uq_usuarios_rostros_activo_usuario
    ON usuarios_rostros (usuario_id)
    WHERE estado = 'ACTIVO';

CREATE INDEX idx_usuarios_rostros_usuario_estado
    ON usuarios_rostros (usuario_id, estado);

CREATE TABLE usuarios_rostro_muestras (
    id SERIAL PRIMARY KEY,
    rostro_id INTEGER NOT NULL REFERENCES usuarios_rostros(id) ON DELETE CASCADE,
    pose VARCHAR(10) NOT NULL,
    embedding_cifrado BYTEA NOT NULL,
    calidad NUMERIC(8, 4) NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT usuarios_rostro_muestras_pose_check
        CHECK (pose IN ('FRENTE', 'IZQUIERDA', 'DERECHA')),
    CONSTRAINT usuarios_rostro_muestras_calidad_check
        CHECK (calidad >= 0)
);

CREATE UNIQUE INDEX uq_usuarios_rostro_muestras_pose
    ON usuarios_rostro_muestras (rostro_id, pose);

CREATE INDEX idx_usuarios_rostro_muestras_rostro
    ON usuarios_rostro_muestras (rostro_id);

CREATE TABLE asistencia_verificaciones (
    id SERIAL PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    ventana_id INTEGER REFERENCES asistencia_ventanas(id),
    similitud NUMERIC(8, 6),
    resultado VARCHAR(20) NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT asistencia_verificaciones_resultado_check
        CHECK (resultado IN (
            'COINCIDE', 'REPETIR', 'RECHAZADO', 'SIN_ROSTRO',
            'VARIOS_ROSTROS', 'FUERA_DE_VENTANA', 'ERROR'
        )),
    CONSTRAINT asistencia_verificaciones_similitud_check
        CHECK (similitud IS NULL OR (similitud >= -1 AND similitud <= 1))
);

CREATE INDEX idx_asistencia_verificaciones_usuario_fecha
    ON asistencia_verificaciones (usuario_id, creado_en);

CREATE INDEX idx_asistencia_verificaciones_fecha
    ON asistencia_verificaciones (creado_en);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('014', 'Registro facial cifrado y auditoría de verificaciones de asistencia');

COMMIT;
