-- Migración 021: perfil, foto y marcas de seguridad de la cuenta activa.
-- Es idempotente: las columnas y la restricción se crean solo si faltan.

BEGIN;

ALTER TABLE usuarios
    ADD COLUMN IF NOT EXISTS telefono VARCHAR(20),
    ADD COLUMN IF NOT EXISTS foto_perfil_ruta TEXT,
    ADD COLUMN IF NOT EXISTS ultimo_login_en TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS password_cambiado_en TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'usuarios_telefono_formato_check'
          AND conrelid = 'usuarios'::regclass
    ) THEN
        ALTER TABLE usuarios
            ADD CONSTRAINT usuarios_telefono_formato_check
            CHECK (
                telefono IS NULL
                OR (
                    char_length(telefono) BETWEEN 6 AND 20
                    AND telefono ~ '^[0-9+ ]{6,20}$'
                    AND telefono ~ '[0-9]'
                )
            );
    END IF;
END $$;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('021', 'Perfil, foto y seguridad de la cuenta activa')
ON CONFLICT (version) DO NOTHING;

COMMIT;
