-- Migración 010: documentos opcionales y datos fiscales de clientes.
-- Los clientes existentes conservan SIN_DOCUMENTO.

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM schema_migraciones WHERE version = '010'
    ) THEN
        RAISE EXCEPTION 'La migración 010 ya fue aplicada.';
    END IF;
END $$;

ALTER TABLE clientes
    ADD COLUMN tipo_documento VARCHAR NOT NULL DEFAULT 'SIN_DOCUMENTO',
    ADD COLUMN numero_documento VARCHAR NULL,
    ADD COLUMN razon_social VARCHAR NULL,
    ADD COLUMN direccion_fiscal VARCHAR NULL,
    ADD COLUMN estado_sunat VARCHAR NULL,
    ADD COLUMN condicion_sunat VARCHAR NULL,
    ADD COLUMN documento_verificado BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN documento_verificado_en TIMESTAMPTZ NULL,
    ADD CONSTRAINT clientes_tipo_documento_check
        CHECK (tipo_documento IN ('SIN_DOCUMENTO', 'DNI', 'RUC')),
    ADD CONSTRAINT clientes_documento_coherencia_check
        CHECK (
            (
                tipo_documento = 'SIN_DOCUMENTO'
                AND numero_documento IS NULL
                AND razon_social IS NULL
                AND direccion_fiscal IS NULL
            )
            OR (
                tipo_documento = 'DNI'
                AND numero_documento IS NOT NULL
                AND numero_documento ~ '^[0-9]{8}$'
            )
            OR (
                tipo_documento = 'RUC'
                AND numero_documento IS NOT NULL
                AND numero_documento ~ '^[0-9]{11}$'
            )
        );

CREATE INDEX idx_clientes_tipo_numero_documento
    ON clientes (tipo_documento, numero_documento);

INSERT INTO schema_migraciones (version, descripcion)
VALUES (
    '010',
    'Documentos opcionales y datos fiscales de clientes'
);

COMMIT;
