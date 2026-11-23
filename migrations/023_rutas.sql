-- Migracion 023: zonas, rutas y asignacion de vendedores/clientes a rutas.
-- Idempotente: puede ejecutarse mas de una vez sin duplicar objetos.

BEGIN;

CREATE TABLE IF NOT EXISTS zonas (
    id SERIAL PRIMARY KEY,
    nombre VARCHAR(120) NOT NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_zonas_nombre_lower
    ON zonas (LOWER(nombre));

CREATE TABLE IF NOT EXISTS rutas (
    id SERIAL PRIMARY KEY,
    zona_id INTEGER NOT NULL REFERENCES zonas(id),
    nombre VARCHAR(120) NOT NULL,
    punto_desde VARCHAR(200) NOT NULL,
    punto_hasta VARCHAR(200) NOT NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    creado_por INTEGER REFERENCES usuarios(id),
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_rutas_zona_nombre_lower
    ON rutas (zona_id, LOWER(nombre));
CREATE INDEX IF NOT EXISTS idx_rutas_zona ON rutas (zona_id);
CREATE INDEX IF NOT EXISTS idx_rutas_activo ON rutas (activo);

CREATE TABLE IF NOT EXISTS ruta_vendedores (
    id SERIAL PRIMARY KEY,
    ruta_id INTEGER NOT NULL REFERENCES rutas(id),
    vendedor_id INTEGER NOT NULL REFERENCES usuarios(id),
    dia_visita VARCHAR(10) NOT NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ruta_vendedores_dia_visita_check CHECK (
        dia_visita IN ('LUNES', 'MARTES', 'MIERCOLES', 'JUEVES',
                       'VIERNES', 'SABADO', 'DOMINGO')
    )
);

CREATE INDEX IF NOT EXISTS idx_ruta_vendedores_ruta
    ON ruta_vendedores (ruta_id);
CREATE INDEX IF NOT EXISTS idx_ruta_vendedores_vendedor
    ON ruta_vendedores (vendedor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ruta_vendedores_ruta_dia_activo
    ON ruta_vendedores (ruta_id, dia_visita)
    WHERE activo = TRUE;
CREATE UNIQUE INDEX IF NOT EXISTS uq_ruta_vendedores_vendedor_dia_activo
    ON ruta_vendedores (vendedor_id, dia_visita)
    WHERE activo = TRUE;

ALTER TABLE asignaciones_clientes
    ADD COLUMN IF NOT EXISTS ruta_id INTEGER;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'asignaciones_clientes_ruta_id_fkey'
          AND conrelid = 'asignaciones_clientes'::regclass
    ) THEN
        ALTER TABLE asignaciones_clientes
            ADD CONSTRAINT asignaciones_clientes_ruta_id_fkey
            FOREIGN KEY (ruta_id) REFERENCES rutas(id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_asignaciones_ruta
    ON asignaciones_clientes (ruta_id);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('023', 'Zonas, rutas y asignacion de vendedores y clientes')
ON CONFLICT (version) DO NOTHING;

COMMIT;
