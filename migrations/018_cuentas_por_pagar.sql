-- Migración 018: cuentas por pagar y pagos a proveedores.

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '018') THEN
        RAISE EXCEPTION 'La migración 018 ya fue aplicada.';
    END IF;
END $$;

CREATE TABLE cuentas_por_pagar (
    id                    SERIAL PRIMARY KEY,
    compra_id             INTEGER NOT NULL UNIQUE REFERENCES compras(id),
    proveedor_id          INTEGER NOT NULL REFERENCES proveedores(id),
    monto_original        NUMERIC(12,2) NOT NULL,
    saldo                 NUMERIC(12,2) NOT NULL,
    fecha_emision         DATE NOT NULL,
    fecha_vencimiento     DATE NOT NULL,
    estado                VARCHAR(10) NOT NULL DEFAULT 'PENDIENTE',
    creado_en             TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT cuentas_por_pagar_monto_check
        CHECK (monto_original > 0),
    CONSTRAINT cuentas_por_pagar_saldo_check
        CHECK (saldo >= 0 AND saldo <= monto_original),
    CONSTRAINT cuentas_por_pagar_fechas_check
        CHECK (fecha_vencimiento >= fecha_emision),
    CONSTRAINT cuentas_por_pagar_estado_check
        CHECK (estado IN ('PENDIENTE','PAGADA','ANULADA')),
    CONSTRAINT cuentas_por_pagar_estado_saldo_check
        CHECK ((estado = 'PENDIENTE' AND saldo > 0)
            OR (estado = 'PAGADA' AND saldo = 0)
            OR estado = 'ANULADA')
);

CREATE INDEX idx_cuentas_por_pagar_proveedor_id
    ON cuentas_por_pagar (proveedor_id);
CREATE INDEX idx_cuentas_por_pagar_estado
    ON cuentas_por_pagar (estado);
CREATE INDEX idx_cuentas_por_pagar_fecha_vencimiento
    ON cuentas_por_pagar (fecha_vencimiento);

CREATE TABLE pagos_proveedores (
    id                       SERIAL PRIMARY KEY,
    cuenta_id                INTEGER NOT NULL REFERENCES cuentas_por_pagar(id),
    proveedor_id             INTEGER NOT NULL REFERENCES proveedores(id),
    monto                    NUMERIC(12,2) NOT NULL,
    metodo_pago              VARCHAR(20) NOT NULL,
    referencia_comprobante   VARCHAR(255),
    observaciones            TEXT,
    fecha_pago               DATE NOT NULL,
    estado                   VARCHAR(10) NOT NULL DEFAULT 'REGISTRADO',
    registrado_por           INTEGER NOT NULL REFERENCES usuarios(id),
    creado_en                TIMESTAMPTZ NOT NULL DEFAULT now(),
    anulado_por              INTEGER REFERENCES usuarios(id),
    anulado_en               TIMESTAMPTZ,
    motivo_anulacion         TEXT,
    CONSTRAINT pagos_proveedores_monto_check
        CHECK (monto > 0),
    CONSTRAINT pagos_proveedores_metodo_check
        CHECK (metodo_pago IN ('EFECTIVO','YAPE','PLIN','TRANSFERENCIA','OTRO')),
    CONSTRAINT pagos_proveedores_comprobante_check
        CHECK (metodo_pago = 'EFECTIVO'
            OR (referencia_comprobante IS NOT NULL
                AND btrim(referencia_comprobante) <> '')),
    CONSTRAINT pagos_proveedores_estado_check
        CHECK (estado IN ('REGISTRADO','ANULADO')),
    CONSTRAINT pagos_proveedores_anulacion_check
        CHECK ((estado = 'ANULADO')
            = (motivo_anulacion IS NOT NULL AND btrim(motivo_anulacion) <> ''
               AND anulado_por IS NOT NULL AND anulado_en IS NOT NULL))
);

CREATE INDEX idx_pagos_proveedores_cuenta_id
    ON pagos_proveedores (cuenta_id);
CREATE INDEX idx_pagos_proveedores_proveedor_id
    ON pagos_proveedores (proveedor_id);

CREATE OR REPLACE FUNCTION fn_registrar_pago_proveedor(
    p_cuenta_id INTEGER,
    p_monto NUMERIC,
    p_metodo_pago VARCHAR,
    p_referencia_comprobante VARCHAR,
    p_observaciones TEXT,
    p_usuario_id INTEGER
) RETURNS INTEGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_cuenta RECORD;
    v_monto NUMERIC(12,2);
    v_metodo VARCHAR(20);
    v_pago_id INTEGER;
    v_nuevo_saldo NUMERIC(12,2);
    v_ahora TIMESTAMPTZ := clock_timestamp();
    v_hoy DATE := (clock_timestamp() AT TIME ZONE 'America/Lima')::date;
BEGIN
    IF p_monto IS NULL OR p_monto <= 0 OR p_monto <> round(p_monto, 2) THEN
        RAISE EXCEPTION 'El monto debe ser mayor que cero y tener máximo dos decimales';
    END IF;
    v_monto := round(p_monto, 2);
    v_metodo := upper(btrim(COALESCE(p_metodo_pago, '')));
    IF v_metodo NOT IN ('EFECTIVO','YAPE','PLIN','TRANSFERENCIA','OTRO') THEN
        RAISE EXCEPTION 'El método de pago no es válido';
    END IF;
    IF v_metodo <> 'EFECTIVO'
       AND (p_referencia_comprobante IS NULL OR btrim(p_referencia_comprobante) = '') THEN
        RAISE EXCEPTION 'La referencia o comprobante es obligatoria para este método';
    END IF;

    SELECT * INTO v_cuenta
      FROM cuentas_por_pagar
     WHERE id = p_cuenta_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta por pagar no existe';
    END IF;
    IF v_cuenta.estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'La cuenta por pagar no está pendiente';
    END IF;
    IF v_monto > v_cuenta.saldo THEN
        RAISE EXCEPTION 'El pago supera el saldo de la cuenta';
    END IF;

    INSERT INTO pagos_proveedores (
        cuenta_id, proveedor_id, monto, metodo_pago, referencia_comprobante,
        observaciones, fecha_pago, estado, registrado_por, creado_en
    ) VALUES (
        p_cuenta_id, v_cuenta.proveedor_id, v_monto, v_metodo,
        NULLIF(btrim(p_referencia_comprobante), ''), p_observaciones,
        v_hoy, 'REGISTRADO', p_usuario_id, v_ahora
    ) RETURNING id INTO v_pago_id;

    v_nuevo_saldo := round(v_cuenta.saldo - v_monto, 2);
    UPDATE cuentas_por_pagar
       SET saldo = v_nuevo_saldo,
           estado = CASE WHEN v_nuevo_saldo = 0 THEN 'PAGADA' ELSE 'PENDIENTE' END,
           actualizado_en = v_ahora
     WHERE id = p_cuenta_id;

    RETURN v_pago_id;
END;
$$;

CREATE OR REPLACE FUNCTION fn_anular_pago_proveedor(
    p_pago_id INTEGER,
    p_motivo TEXT,
    p_usuario_id INTEGER
) RETURNS INTEGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_pago RECORD;
    v_cuenta RECORD;
    v_ahora TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_motivo IS NULL OR btrim(p_motivo) = '' THEN
        RAISE EXCEPTION 'El motivo de anulación es obligatorio';
    END IF;

    SELECT cuenta_id INTO v_pago
      FROM pagos_proveedores
     WHERE id = p_pago_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El pago del proveedor no existe';
    END IF;

    SELECT * INTO v_cuenta
      FROM cuentas_por_pagar
     WHERE id = v_pago.cuenta_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta por pagar no existe';
    END IF;
    IF v_cuenta.estado = 'ANULADA' THEN
        RAISE EXCEPTION 'La cuenta por pagar está anulada';
    END IF;

    SELECT * INTO v_pago
      FROM pagos_proveedores
     WHERE id = p_pago_id
     FOR UPDATE;
    IF v_pago.estado <> 'REGISTRADO' THEN
        RAISE EXCEPTION 'El pago ya está anulado';
    END IF;

    UPDATE pagos_proveedores
       SET estado = 'ANULADO',
           anulado_por = p_usuario_id,
           anulado_en = v_ahora,
           motivo_anulacion = btrim(p_motivo)
     WHERE id = p_pago_id;

    UPDATE cuentas_por_pagar
       SET saldo = round(saldo + v_pago.monto, 2),
           estado = 'PENDIENTE',
           actualizado_en = v_ahora
     WHERE id = v_pago.cuenta_id;

    RETURN p_pago_id;
END;
$$;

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
    v_ahora TIMESTAMPTZ := clock_timestamp();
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

    IF v_compra.condicion_pago = 'CREDITO' AND v_compra.total > 0 THEN
        INSERT INTO cuentas_por_pagar (
            compra_id, proveedor_id, monto_original, saldo,
            fecha_emision, fecha_vencimiento
        ) VALUES (
            p_compra_id, v_compra.proveedor_id, v_compra.total, v_compra.total,
            v_fecha_recepcion, v_fecha_pago
        ) ON CONFLICT (compra_id) DO NOTHING;
    END IF;

    RETURN v_ingreso_id;
END;
$$;

INSERT INTO cuentas_por_pagar (
    compra_id, proveedor_id, monto_original, saldo,
    fecha_emision, fecha_vencimiento
)
SELECT c.id,
       c.proveedor_id,
       c.total,
       c.total,
       (c.recibida_en AT TIME ZONE 'America/Lima')::date,
       c.fecha_vencimiento_pago
  FROM compras AS c
 WHERE c.estado = 'RECIBIDA'
   AND c.condicion_pago = 'CREDITO'
   AND c.total > 0
   AND c.fecha_vencimiento_pago IS NOT NULL
   AND NOT EXISTS (
       SELECT 1 FROM cuentas_por_pagar AS cxp WHERE cxp.compra_id = c.id
   );

CREATE OR REPLACE VIEW vw_saldo_proveedor AS
SELECT p.id AS proveedor_id,
       p.ruc,
       p.razon_social,
       COALESCE(SUM(cxp.saldo) FILTER (
           WHERE cxp.estado = 'PENDIENTE' AND cxp.saldo > 0
       ), 0)::NUMERIC(12,2) AS saldo_pendiente,
       COUNT(cxp.id) FILTER (
           WHERE cxp.estado = 'PENDIENTE' AND cxp.saldo > 0
       ) AS cuentas_pendientes,
       COUNT(cxp.id) FILTER (
           WHERE cxp.estado = 'PENDIENTE'
             AND cxp.saldo > 0
             AND cxp.fecha_vencimiento <
                 (clock_timestamp() AT TIME ZONE 'America/Lima')::date
       ) AS cuentas_vencidas,
       MIN(cxp.fecha_vencimiento) FILTER (
           WHERE cxp.estado = 'PENDIENTE' AND cxp.saldo > 0
       ) AS proximo_vencimiento
  FROM proveedores AS p
  LEFT JOIN cuentas_por_pagar AS cxp ON cxp.proveedor_id = p.id
 GROUP BY p.id, p.ruc, p.razon_social;

INSERT INTO schema_migraciones (version, descripcion)
VALUES ('018', 'Cuentas por pagar, pagos a proveedores y alerta de vencimiento');

COMMIT;
