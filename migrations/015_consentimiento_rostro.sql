-- Migración 015: consentimiento explícito del registro facial.
-- usuarios_rostros está vacío al aplicar esta migración.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '015') THEN
        RAISE EXCEPTION 'La migración 015 ya fue aplicada.';
    END IF;
    IF EXISTS (SELECT 1 FROM usuarios_rostros) THEN
        RAISE EXCEPTION 'No se puede agregar consentimiento_en: usuarios_rostros ya tiene filas.';
    END IF;
END $$;

ALTER TABLE usuarios_rostros
    ADD COLUMN consentimiento_en TIMESTAMPTZ NOT NULL;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('015', 'Consentimiento explícito del registro facial');

COMMIT;
