-- Migracion 019: relacion opcional entre ingresos de mercaderia y proveedores.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '019') THEN
        RAISE EXCEPTION 'La migracion 019 ya fue aplicada.';
    END IF;
END $$;

ALTER TABLE ingresos_mercaderia
    ADD COLUMN proveedor_id INTEGER NULL
    REFERENCES proveedores(id);

CREATE INDEX idx_ingresos_mercaderia_proveedor_id
    ON ingresos_mercaderia (proveedor_id);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('019', 'Relacion opcional entre ingresos de mercaderia y proveedores');

COMMIT;
