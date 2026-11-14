-- Migración 017: compras a proveedores y recepción integrada con ingresos.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '017') THEN
        RAISE EXCEPTION 'La migración 017 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE compras (
    id                       SERIAL PRIMARY KEY,
    proveedor_id             INTEGER NOT NULL REFERENCES proveedores(id),
    tipo_documento           VARCHAR(10) NOT NULL,
    serie                    VARCHAR(20) NOT NULL,
    numero                   VARCHAR(30) NOT NULL,
    fecha_documento          DATE NOT NULL,
    condicion_pago           VARCHAR(10) NOT NULL DEFAULT 'CONTADO',
    plazo_credito_dias       INTEGER NOT NULL DEFAULT 0,
    subtotal                 NUMERIC(12,2) NOT NULL DEFAULT 0,
    igv_monto                NUMERIC(12,2) NOT NULL DEFAULT 0,
    total                    NUMERIC(12,2) NOT NULL DEFAULT 0,
    estado                   VARCHAR(24) NOT NULL DEFAULT 'PENDIENTE_RECEPCION',
    fecha_vencimiento_pago   DATE,
    ingreso_id               INTEGER UNIQUE REFERENCES ingresos_mercaderia(id),
    observaciones            TEXT,
    motivo_cancelacion       TEXT,
    creado_por               INTEGER REFERENCES usuarios(id),
    creado_en                TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en           TIMESTAMPTZ NOT NULL DEFAULT now(),
    recibida_por             INTEGER REFERENCES usuarios(id),
    recibida_en              TIMESTAMPTZ,
    cancelada_por            INTEGER REFERENCES usuarios(id),
    cancelada_en             TIMESTAMPTZ,
    CONSTRAINT compras_tipo_documento_check
        CHECK (tipo_documento IN ('FACTURA','BOLETA','GUIA','OTRO')),
    CONSTRAINT compras_serie_check
        CHECK (char_length(btrim(serie)) BETWEEN 1 AND 20),
    CONSTRAINT compras_numero_check
        CHECK (char_length(btrim(numero)) BETWEEN 1 AND 30),
    CONSTRAINT compras_condicion_pago_check
        CHECK (condicion_pago IN ('CONTADO','CREDITO')),
    CONSTRAINT compras_plazo_check
        CHECK (plazo_credito_dias BETWEEN 0 AND 365),
    CONSTRAINT compras_plazo_condicion_check
        CHECK ((condicion_pago = 'CONTADO' AND plazo_credito_dias = 0)
            OR (condicion_pago = 'CREDITO' AND plazo_credito_dias > 0)),
    CONSTRAINT compras_importes_check
        CHECK (subtotal >= 0 AND igv_monto >= 0 AND total >= 0
            AND total = subtotal + igv_monto),
    CONSTRAINT compras_estado_check
        CHECK (estado IN ('PENDIENTE_RECEPCION','RECIBIDA','CANCELADA')),
    CONSTRAINT compras_vencimiento_check
        CHECK ((estado = 'RECIBIDA' AND condicion_pago = 'CREDITO')
            = (fecha_vencimiento_pago IS NOT NULL)),
    CONSTRAINT compras_recepcion_check
        CHECK ((estado = 'RECIBIDA')
            = (ingreso_id IS NOT NULL AND recibida_por IS NOT NULL AND recibida_en IS NOT NULL)),
    CONSTRAINT compras_cancelacion_check
        CHECK ((estado = 'CANCELADA')
            = (motivo_cancelacion IS NOT NULL AND btrim(motivo_cancelacion) <> ''
               AND cancelada_por IS NOT NULL AND cancelada_en IS NOT NULL))
);

CREATE UNIQUE INDEX uq_compras_documento_no_cancelado
    ON compras (proveedor_id, tipo_documento, serie, numero)
    WHERE estado <> 'CANCELADA';

CREATE INDEX idx_compras_proveedor_id ON compras (proveedor_id);
CREATE INDEX idx_compras_estado ON compras (estado);
CREATE INDEX idx_compras_fecha_documento ON compras (fecha_documento);
CREATE INDEX idx_compras_fecha_vencimiento_pago ON compras (fecha_vencimiento_pago);

CREATE TABLE compra_detalles (
    id                  SERIAL PRIMARY KEY,
    compra_id           INTEGER NOT NULL REFERENCES compras(id) ON DELETE CASCADE,
    producto_id         INTEGER NOT NULL REFERENCES productos(id),
    presentacion_id     INTEGER NOT NULL REFERENCES presentaciones(id),
    cantidad            INTEGER NOT NULL,
    costo_unitario      NUMERIC(12,4) NOT NULL,
    subtotal_linea      NUMERIC(12,2) NOT NULL,
    fecha_vencimiento   DATE,
    codigo_lote         VARCHAR(40),
    CONSTRAINT compra_detalles_cantidad_check CHECK (cantidad > 0),
    CONSTRAINT compra_detalles_costo_check CHECK (costo_unitario >= 0),
    CONSTRAINT compra_detalles_subtotal_check
        CHECK (subtotal_linea >= 0
            AND subtotal_linea = round(cantidad * costo_unitario, 2)),
    CONSTRAINT compra_detalles_lote_check
        CHECK (codigo_lote IS NULL OR char_length(btrim(codigo_lote)) <= 40),
    CONSTRAINT compra_detalles_unico_producto_presentacion
        UNIQUE (compra_id, producto_id, presentacion_id)
);

CREATE INDEX idx_compra_detalles_compra_id ON compra_detalles (compra_id);
CREATE INDEX idx_compra_detalles_producto_id ON compra_detalles (producto_id);
CREATE INDEX idx_compra_detalles_fecha_vencimiento
    ON compra_detalles (fecha_vencimiento);

CREATE OR REPLACE FUNCTION fn_recibir_compra(
    p_compra_id INTEGER,
    p_usuario_id INTEGER,
    p_lineas JSONB
) RETURNS INTEGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_compra RECORD;
    v_detalle RECORD;
    v_item JSONB;
    v_fecha_recepcion DATE := (clock_timestamp() AT TIME ZONE 'America/Lima')::date;
    v_ingreso_id INTEGER;
    v_fecha_vencimiento DATE;
    v_codigo_lote VARCHAR(40);
    v_fecha_pago DATE;
    v_cantidad_detalles INTEGER;
    v_cantidad_items INTEGER;
    v_cantidad_ids INTEGER;
    v_producto_activo BOOLEAN;
    v_presentacion_activa BOOLEAN;
BEGIN
    IF p_lineas IS NULL OR jsonb_typeof(p_lineas) <> 'array' THEN
        RAISE EXCEPTION 'Las líneas de recepción deben ser una lista JSON';
    END IF;

    SELECT c.*, p.razon_social AS proveedor_razon_social
      INTO v_compra
      FROM compras AS c
      INNER JOIN proveedores AS p ON p.id = c.proveedor_id
     WHERE c.id = p_compra_id
     FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'La compra no existe';
    END IF;
    IF v_compra.estado <> 'PENDIENTE_RECEPCION' THEN
        RAISE EXCEPTION 'La compra no está pendiente de recepción';
    END IF;

    SELECT COUNT(*) INTO v_cantidad_detalles
      FROM compra_detalles WHERE compra_id = p_compra_id;
    v_cantidad_items := jsonb_array_length(p_lineas);

    IF v_cantidad_items > 0 THEN
        SELECT COUNT(*), COUNT(DISTINCT (item->>'compra_detalle_id')::INTEGER)
          INTO v_cantidad_items, v_cantidad_ids
          FROM jsonb_array_elements(p_lineas) AS item;
        IF v_cantidad_items <> v_cantidad_ids THEN
            RAISE EXCEPTION 'La recepción contiene líneas repetidas';
        END IF;

        FOR v_item IN SELECT value FROM jsonb_array_elements(p_lineas)
        LOOP
            IF jsonb_typeof(v_item) <> 'object'
               OR NULLIF(v_item->>'compra_detalle_id', '') IS NULL THEN
                RAISE EXCEPTION 'Cada línea debe indicar compra_detalle_id';
            END IF;

            SELECT * INTO v_detalle
              FROM compra_detalles
             WHERE id = (v_item->>'compra_detalle_id')::INTEGER
               AND compra_id = p_compra_id
             FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'La línea de recepción no pertenece a la compra';
            END IF;

            v_fecha_vencimiento := COALESCE(
                NULLIF(v_item->>'fecha_vencimiento', '')::DATE,
                v_detalle.fecha_vencimiento
            );
            v_codigo_lote := COALESCE(
                NULLIF(btrim(v_item->>'codigo_lote'), ''),
                v_detalle.codigo_lote
            );
            IF v_fecha_vencimiento IS NULL THEN
                RAISE EXCEPTION 'La fecha de vencimiento es obligatoria para la línea %', v_detalle.id;
            END IF;
            IF v_fecha_vencimiento <= v_fecha_recepcion THEN
                RAISE EXCEPTION 'La fecha de vencimiento debe ser posterior a la fecha de recepción';
            END IF;
            IF v_codigo_lote IS NOT NULL AND char_length(v_codigo_lote) > 40 THEN
                RAISE EXCEPTION 'El código de lote no puede superar 40 caracteres';
            END IF;

            UPDATE compra_detalles
               SET fecha_vencimiento = v_fecha_vencimiento,
                   codigo_lote = v_codigo_lote
             WHERE id = v_detalle.id;
        END LOOP;
    END IF;

    FOR v_detalle IN
        SELECT * FROM compra_detalles
         WHERE compra_id = p_compra_id
         ORDER BY id
         FOR UPDATE
    LOOP
        SELECT p.activo, pp.activo
          INTO v_producto_activo, v_presentacion_activa
          FROM productos AS p
          INNER JOIN producto_presentaciones AS pp
                  ON pp.producto_id = p.id
                 AND pp.presentacion_id = v_detalle.presentacion_id
         WHERE p.id = v_detalle.producto_id;
        IF NOT FOUND OR NOT v_producto_activo THEN
            RAISE EXCEPTION 'El producto % no existe o está inactivo', v_detalle.producto_id;
        END IF;
        IF NOT v_presentacion_activa THEN
            RAISE EXCEPTION 'La presentación % está inactiva', v_detalle.presentacion_id;
        END IF;
        IF v_detalle.fecha_vencimiento IS NULL THEN
            RAISE EXCEPTION 'La fecha de vencimiento es obligatoria para la línea %', v_detalle.id;
        END IF;
        IF v_detalle.fecha_vencimiento <= v_fecha_recepcion THEN
            RAISE EXCEPTION 'La fecha de vencimiento debe ser posterior a la fecha de recepción';
        END IF;
    END LOOP;

    INSERT INTO ingresos_mercaderia (
        proveedor, documento_ref, fecha_ingreso, usuario_id, observaciones
    ) VALUES (
        v_compra.proveedor_razon_social,
        v_compra.serie || '-' || v_compra.numero,
        v_fecha_recepcion,
        p_usuario_id,
        v_compra.observaciones
    ) RETURNING id INTO v_ingreso_id;

    FOR v_detalle IN
        SELECT * FROM compra_detalles
         WHERE compra_id = p_compra_id
         ORDER BY id
    LOOP
        INSERT INTO ingreso_detalles (
            ingreso_id, producto_id, presentacion_id, cantidad,
            fecha_vencimiento, codigo_lote
        ) VALUES (
            v_ingreso_id, v_detalle.producto_id, v_detalle.presentacion_id,
            v_detalle.cantidad, v_detalle.fecha_vencimiento,
            v_detalle.codigo_lote
        );
    END LOOP;

    v_fecha_pago := CASE
        WHEN v_compra.condicion_pago = 'CREDITO'
        THEN v_fecha_recepcion + v_compra.plazo_credito_dias
        ELSE NULL
    END;

    UPDATE compras
       SET estado = 'RECIBIDA',
           fecha_vencimiento_pago = v_fecha_pago,
           ingreso_id = v_ingreso_id,
           actualizado_en = clock_timestamp(),
           recibida_por = p_usuario_id,
           recibida_en = clock_timestamp()
     WHERE id = p_compra_id;

    RETURN v_ingreso_id;
END;
$$;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('017', 'Compras a proveedores y recepción integrada con ingresos');

COMMIT;
