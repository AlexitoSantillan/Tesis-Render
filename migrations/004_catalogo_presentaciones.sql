-- Catálogo comercial de presentaciones y marca de presentaciones armadas.
-- Esta migración es idempotente y no modifica productos ni movimientos existentes.

BEGIN;

ALTER TABLE presentaciones
    ADD COLUMN IF NOT EXISTS es_armada BOOLEAN NOT NULL DEFAULT FALSE;

INSERT INTO presentaciones (codigo, nombre, codigo_sunat, orden, activo, es_armada)
VALUES
    ('DSP', 'Display', NULL, 15, TRUE, FALSE),
    ('BTL', 'Botella', NULL, 55, TRUE, FALSE),
    ('MLL', 'Malla', NULL, 65, TRUE, TRUE)
ON CONFLICT (codigo) DO UPDATE
SET nombre = EXCLUDED.nombre,
    orden = EXCLUDED.orden,
    es_armada = EXCLUDED.es_armada;

UPDATE presentaciones
SET es_armada = FALSE
WHERE codigo <> 'MLL'
  AND es_armada = TRUE;

INSERT INTO schema_migraciones (version, descripcion)
VALUES (
    '004',
    'Catalogo comercial: display, botella, malla y marca de presentacion armada'
)
ON CONFLICT (version) DO NOTHING;

COMMIT;
