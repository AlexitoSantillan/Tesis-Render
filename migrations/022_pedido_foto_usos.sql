-- Migracion 022: usos diarios del analisis de notas de pedido por foto.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '022') THEN
        RAISE EXCEPTION 'La migracion 022 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE pedido_foto_usos (
    id SERIAL PRIMARY KEY,
    vendedor_id INTEGER NOT NULL REFERENCES usuarios(id),
    fecha DATE NOT NULL,
    tokens_entrada INTEGER NOT NULL DEFAULT 0 CHECK (tokens_entrada >= 0),
    tokens_salida INTEGER NOT NULL DEFAULT 0 CHECK (tokens_salida >= 0),
    modelo VARCHAR(120) NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_pedido_foto_usos_vendedor_fecha
    ON pedido_foto_usos (vendedor_id, fecha);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('022', 'Usos diarios del analisis de pedidos por foto');

COMMIT;
