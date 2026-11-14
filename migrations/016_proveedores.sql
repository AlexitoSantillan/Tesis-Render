-- Migración 016: catálogo de proveedores y vínculo opcional con productos.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '016') THEN
        RAISE EXCEPTION 'La migración 016 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE proveedores (
    id                   SERIAL PRIMARY KEY,
    ruc                  VARCHAR(11) NOT NULL UNIQUE,
    razon_social         VARCHAR(150) NOT NULL,
    nombre_comercial     VARCHAR(150),
    contacto_nombre      VARCHAR(100),
    telefono             VARCHAR(20),
    correo               VARCHAR(120),
    direccion            VARCHAR(200),
    plazo_credito_dias   INTEGER NOT NULL DEFAULT 0,
    dias_entrega         INTEGER NOT NULL DEFAULT 6,
    observaciones        TEXT,
    activo               BOOLEAN NOT NULL DEFAULT TRUE,
    creado_por           INTEGER REFERENCES usuarios(id),
    creado_en            TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT proveedores_ruc_check
        CHECK (ruc ~ '^[0-9]{11}$'),
    CONSTRAINT proveedores_plazo_credito_check
        CHECK (plazo_credito_dias BETWEEN 0 AND 365),
    CONSTRAINT proveedores_dias_entrega_check
        CHECK (dias_entrega BETWEEN 0 AND 90)
);

CREATE INDEX idx_proveedores_razon_social
    ON proveedores (razon_social);

CREATE INDEX idx_proveedores_activo
    ON proveedores (activo);

ALTER TABLE productos
    ADD COLUMN proveedor_id INTEGER NULL
        REFERENCES proveedores(id) ON DELETE SET NULL;

CREATE INDEX idx_productos_proveedor_id
    ON productos (proveedor_id);

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('016', 'Catálogo de proveedores y vínculo opcional con productos');

COMMIT;
