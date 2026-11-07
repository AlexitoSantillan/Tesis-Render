BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM schema_migraciones
        WHERE version = '005'
    ) THEN
        RAISE EXCEPTION 'La migración 005 ya fue aplicada';
    END IF;
END $$;

-- Se conserva "precio" como precio por menor por compatibilidad.
ALTER TABLE producto_presentaciones
    ADD COLUMN precio_mayor NUMERIC(10, 2);

ALTER TABLE producto_presentaciones
    ADD CONSTRAINT producto_presentaciones_precio_mayor_check
    CHECK (precio_mayor IS NULL OR precio_mayor > 0);

-- Los pedidos existentes, incluido el #6, quedan como MENOR.
ALTER TABLE pedidos
    ADD COLUMN tipo_precio VARCHAR(5) NOT NULL DEFAULT 'MENOR';

ALTER TABLE pedidos
    ADD CONSTRAINT pedidos_tipo_precio_check
    CHECK (tipo_precio IN ('MENOR', 'MAYOR'));

-- Solo tiene significado para usuarios con rol VENDEDOR.
ALTER TABLE usuarios
    ADD COLUMN tipo_vendedor VARCHAR(10);

ALTER TABLE usuarios
    ADD CONSTRAINT usuarios_tipo_vendedor_check
    CHECK (
        tipo_vendedor IS NULL
        OR tipo_vendedor IN ('COBERTURA', 'MAYORISTA')
    );

UPDATE usuarios
SET tipo_vendedor = 'COBERTURA'
WHERE rol = 'VENDEDOR'
  AND tipo_vendedor IS NULL;

INSERT INTO schema_migraciones (version, descripcion)
VALUES (
    '005',
    'Precio por mayor opcional, tipo de precio por pedido y tipo de vendedor'
);

COMMIT;
