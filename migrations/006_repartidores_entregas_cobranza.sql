BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM schema_migraciones
        WHERE version = '006'
    ) THEN
        RAISE EXCEPTION 'La migración 006 ya fue aplicada';
    END IF;
END $$;

-- Un vendedor puede tener un solo repartidor activo a la vez.
CREATE TABLE repartidor_vendedores (
    id              SERIAL PRIMARY KEY,
    repartidor_id   INTEGER NOT NULL REFERENCES usuarios(id),
    vendedor_id     INTEGER NOT NULL REFERENCES usuarios(id),
    activo          BOOLEAN NOT NULL DEFAULT TRUE,
    asignado_por    INTEGER NOT NULL REFERENCES usuarios(id),
    asignado_en     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    desactivado_en  TIMESTAMPTZ,

    CONSTRAINT repartidor_vendedores_ids_distintos_check
        CHECK (repartidor_id <> vendedor_id),

    CONSTRAINT repartidor_vendedores_estado_fechas_check
        CHECK (
            (activo = TRUE AND desactivado_en IS NULL)
            OR
            (activo = FALSE AND desactivado_en IS NOT NULL)
        )
);

CREATE UNIQUE INDEX uq_repartidor_vendedores_vendedor_activo
    ON repartidor_vendedores (vendedor_id)
    WHERE activo = TRUE;

CREATE INDEX idx_repartidor_vendedores_repartidor_activo
    ON repartidor_vendedores (repartidor_id, activo);

-- Validación referencial de roles: no se puede expresar con un CHECK.
CREATE FUNCTION fn_validar_roles_repartidor_vendedor()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    rol_repartidor VARCHAR(20);
    rol_vendedor VARCHAR(20);
    rol_asignador VARCHAR(20);
BEGIN
    SELECT rol
    INTO rol_repartidor
    FROM usuarios
    WHERE id = NEW.repartidor_id;

    IF rol_repartidor IS DISTINCT FROM 'REPARTIDOR' THEN
        RAISE EXCEPTION
            'El usuario % debe tener rol REPARTIDOR',
            NEW.repartidor_id;
    END IF;

    SELECT rol
    INTO rol_vendedor
    FROM usuarios
    WHERE id = NEW.vendedor_id;

    IF rol_vendedor IS DISTINCT FROM 'VENDEDOR' THEN
        RAISE EXCEPTION
            'El usuario % debe tener rol VENDEDOR',
            NEW.vendedor_id;
    END IF;

    SELECT rol
    INTO rol_asignador
    FROM usuarios
    WHERE id = NEW.asignado_por;

    IF rol_asignador NOT IN ('GERENTE', 'ADMIN') THEN
        RAISE EXCEPTION
            'El usuario que asigna debe tener rol GERENTE o ADMIN';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_validar_roles_repartidor_vendedor
    BEFORE INSERT OR UPDATE OF repartidor_id, vendedor_id, asignado_por
    ON repartidor_vendedores
    FOR EACH ROW
    EXECUTE FUNCTION fn_validar_roles_repartidor_vendedor();


-- Crédito autorizado por el mismo vendedor que registró el pedido.
ALTER TABLE pedidos
    ADD COLUMN condicion_pago VARCHAR(10) NOT NULL DEFAULT 'CONTADO',
    ADD COLUMN credito_autorizado_por INTEGER REFERENCES usuarios(id),
    ADD COLUMN credito_autorizado_en TIMESTAMPTZ;

ALTER TABLE pedidos
    ADD CONSTRAINT pedidos_condicion_pago_check
    CHECK (condicion_pago IN ('CONTADO', 'CREDITO'));

ALTER TABLE pedidos
    ADD CONSTRAINT pedidos_credito_autorizado_check
    CHECK (
        (condicion_pago = 'CONTADO'
            AND credito_autorizado_por IS NULL
            AND credito_autorizado_en IS NULL)
        OR
        (condicion_pago = 'CREDITO'
            AND credito_autorizado_por = vendedor_id
            AND credito_autorizado_en IS NOT NULL)
    );


-- Datos operativos, de recepción y evidencia de una entrega.
ALTER TABLE entregas
    ADD COLUMN inicio_reparto_en TIMESTAMPTZ,
    ADD COLUMN motivo_codigo VARCHAR(20),
    ADD COLUMN receptor_es_cliente BOOLEAN,
    ADD COLUMN receptor_nombre VARCHAR(100),
    ADD COLUMN receptor_dni VARCHAR(20),
    ADD COLUMN receptor_relacion VARCHAR(15),
    ADD COLUMN firma_url VARCHAR(255),
    ADD COLUMN firma_hash VARCHAR(128),
    ADD COLUMN firma_en TIMESTAMPTZ,
    ADD COLUMN saldo_al_firmar NUMERIC(10, 2) NOT NULL DEFAULT 0;

ALTER TABLE entregas
    ADD CONSTRAINT entregas_motivo_codigo_check
    CHECK (
        motivo_codigo IS NULL
        OR motivo_codigo IN (
            'TIENDA_CERRADA',
            'CLIENTE_AUSENTE',
            'RECHAZO_TOTAL',
            'OTRO'
        )
    );

ALTER TABLE entregas
    ADD CONSTRAINT entregas_receptor_check
    CHECK (
        receptor_es_cliente IS NULL
        OR (
            receptor_es_cliente = TRUE
            AND receptor_nombre IS NULL
            AND receptor_dni IS NULL
            AND receptor_relacion IS NULL
        )
        OR (
            receptor_es_cliente = FALSE
            AND receptor_nombre IS NOT NULL
            AND BTRIM(receptor_nombre) <> ''
            AND receptor_dni IS NOT NULL
            AND BTRIM(receptor_dni) <> ''
            AND receptor_relacion IN (
                'ESPOSO/A',
                'HIJO/A',
                'FAMILIAR',
                'VECINO/A',
                'EMPLEADO',
                'OTRO'
            )
        )
    );

ALTER TABLE entregas
    ADD CONSTRAINT entregas_saldo_al_firmar_check
    CHECK (saldo_al_firmar >= 0);

ALTER TABLE entregas
    ADD CONSTRAINT entregas_firma_para_saldo_check
    CHECK (
        saldo_al_firmar = 0
        OR (
            firma_url IS NOT NULL
            AND BTRIM(firma_url) <> ''
            AND firma_hash IS NOT NULL
            AND BTRIM(firma_hash) <> ''
            AND firma_en IS NOT NULL
        )
    );

ALTER TABLE entregas
    ADD CONSTRAINT entregas_no_entregado_evidencia_check
    CHECK (
        estado <> 'NO_ENTREGADO'
        OR motivo_codigo IS NOT NULL
    );

ALTER TABLE entregas
    ADD CONSTRAINT entregas_no_entregado_foto_check
    CHECK (
        estado <> 'NO_ENTREGADO'
        OR motivo_codigo NOT IN ('TIENDA_CERRADA', 'CLIENTE_AUSENTE')
        OR (foto_url IS NOT NULL AND BTRIM(foto_url) <> '')
    );

ALTER TABLE entregas
    ADD CONSTRAINT entregas_entregado_check
    CHECK (
        estado <> 'ENTREGADO'
        OR (
            fecha_hora_entrega IS NOT NULL
            AND receptor_es_cliente IS NOT NULL
        )
    );

CREATE UNIQUE INDEX uq_entregas_pedido_pendiente
    ON entregas (pedido_id)
    WHERE estado = 'PENDIENTE';

CREATE INDEX idx_entregas_repartidor_estado
    ON entregas (repartidor_id, estado, inicio_reparto_en DESC);

CREATE INDEX idx_entregas_estado
    ON entregas (estado, inicio_reparto_en DESC);


-- PRODUCTO_EQUIVOCADO se registra contra la línea del pedido relacionada.
CREATE TABLE entrega_detalles (
    id                       SERIAL PRIMARY KEY,
    entrega_id               INTEGER NOT NULL REFERENCES entregas(id),
    detalle_pedido_id        INTEGER NOT NULL REFERENCES detalle_pedidos(id),
    cantidad_pedida_base     INTEGER NOT NULL,
    cantidad_entregada_base  INTEGER NOT NULL,
    cantidad_rechazada_base  INTEGER NOT NULL DEFAULT 0,
    motivo_rechazo           VARCHAR(25),
    observacion              TEXT,
    subtotal_entregado       NUMERIC(10, 2) NOT NULL,

    CONSTRAINT entrega_detalles_cantidad_pedida_check
        CHECK (cantidad_pedida_base > 0),

    CONSTRAINT entrega_detalles_cantidades_no_negativas_check
        CHECK (
            cantidad_entregada_base >= 0
            AND cantidad_rechazada_base >= 0
        ),

    CONSTRAINT entrega_detalles_cantidades_cuadran_check
        CHECK (
            cantidad_entregada_base + cantidad_rechazada_base
            = cantidad_pedida_base
        ),

    CONSTRAINT entrega_detalles_motivo_rechazo_check
        CHECK (
            (cantidad_rechazada_base = 0 AND motivo_rechazo IS NULL)
            OR
            (
                cantidad_rechazada_base > 0
                AND motivo_rechazo IN (
                    'RECHAZO_CLIENTE',
                    'PRODUCTO_EQUIVOCADO',
                    'DANADO',
                    'OTRO'
                )
            )
        ),

    CONSTRAINT entrega_detalles_subtotal_entregado_check
        CHECK (subtotal_entregado >= 0),

    CONSTRAINT uq_entrega_detalles_entrega_detalle_pedido
        UNIQUE (entrega_id, detalle_pedido_id)
);

CREATE INDEX idx_entrega_detalles_detalle_pedido
    ON entrega_detalles (detalle_pedido_id);


-- Mercadería rechazada que aún debe ser recibida físicamente en almacén.
CREATE TABLE devoluciones_almacen (
    id                  SERIAL PRIMARY KEY,
    entrega_detalle_id  INTEGER NOT NULL REFERENCES entrega_detalles(id),
    producto_id         INTEGER NOT NULL REFERENCES productos(id),
    lote_id             INTEGER NOT NULL REFERENCES lotes(id),
    cantidad_base       INTEGER NOT NULL,
    estado              VARCHAR(15) NOT NULL DEFAULT 'POR_RECIBIR',
    recibido_por        INTEGER REFERENCES usuarios(id),
    recibido_en         TIMESTAMPTZ,

    CONSTRAINT devoluciones_almacen_cantidad_check
        CHECK (cantidad_base > 0),

    CONSTRAINT devoluciones_almacen_estado_check
        CHECK (estado IN ('POR_RECIBIR', 'RECIBIDA')),

    CONSTRAINT devoluciones_almacen_recepcion_check
        CHECK (
            (estado = 'POR_RECIBIR'
                AND recibido_por IS NULL
                AND recibido_en IS NULL)
            OR
            (estado = 'RECIBIDA'
                AND recibido_por IS NOT NULL
                AND recibido_en IS NOT NULL)
        )
);

CREATE INDEX idx_devoluciones_almacen_estado
    ON devoluciones_almacen (estado, producto_id);


-- Cuenta pendiente generada por un saldo de entrega o crédito.
CREATE TABLE cuentas_por_cobrar (
    id                  SERIAL PRIMARY KEY,
    cliente_id          INTEGER NOT NULL REFERENCES clientes(id),
    vendedor_id         INTEGER NOT NULL REFERENCES usuarios(id),
    pedido_id           INTEGER NOT NULL UNIQUE REFERENCES pedidos(id),
    entrega_id          INTEGER REFERENCES entregas(id),
    monto_original      NUMERIC(10, 2) NOT NULL,
    saldo               NUMERIC(10, 2) NOT NULL,
    fecha_emision       DATE NOT NULL DEFAULT CURRENT_DATE,
    fecha_vencimiento   DATE NOT NULL,
    estado              VARCHAR(10) NOT NULL DEFAULT 'PENDIENTE',

    CONSTRAINT cuentas_por_cobrar_monto_original_check
        CHECK (monto_original > 0),

    CONSTRAINT cuentas_por_cobrar_saldo_check
        CHECK (saldo >= 0 AND saldo <= monto_original),

    CONSTRAINT cuentas_por_cobrar_fechas_check
        CHECK (fecha_vencimiento >= fecha_emision),

    CONSTRAINT cuentas_por_cobrar_estado_check
        CHECK (estado IN ('PENDIENTE', 'PAGADA', 'ANULADA')),

    CONSTRAINT cuentas_por_cobrar_estado_saldo_check
        CHECK (
            (estado = 'PENDIENTE' AND saldo > 0)
            OR (estado = 'PAGADA' AND saldo = 0)
            OR estado = 'ANULADA'
        )
);

CREATE INDEX idx_cuentas_por_cobrar_vendedor_estado_vencimiento
    ON cuentas_por_cobrar (vendedor_id, estado, fecha_vencimiento);

CREATE INDEX idx_cuentas_por_cobrar_cliente_estado
    ON cuentas_por_cobrar (cliente_id, estado);


-- Registro de pagos al entregar o en cobranza posterior.
CREATE TABLE pagos (
    id                       SERIAL PRIMARY KEY,
    cliente_id               INTEGER NOT NULL REFERENCES clientes(id),
    pedido_id                INTEGER REFERENCES pedidos(id),
    entrega_id               INTEGER REFERENCES entregas(id),
    cuenta_id                INTEGER REFERENCES cuentas_por_cobrar(id),
    monto                    NUMERIC(10, 2) NOT NULL,
    metodo                   VARCHAR(15) NOT NULL,
    comprobante_url          VARCHAR(255),
    contexto                 VARCHAR(10) NOT NULL,
    registrado_por           INTEGER NOT NULL REFERENCES usuarios(id),
    registrado_en            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    estado_verificacion      VARCHAR(15) NOT NULL,
    verificado_por           INTEGER REFERENCES usuarios(id),
    verificado_en            TIMESTAMPTZ,
    observacion_verificacion TEXT,

    CONSTRAINT pagos_monto_check
        CHECK (monto > 0),

    CONSTRAINT pagos_metodo_check
        CHECK (
            metodo IN (
                'EFECTIVO',
                'YAPE',
                'PLIN',
                'TRANSFERENCIA',
                'OTRO'
            )
        ),

    CONSTRAINT pagos_contexto_check
        CHECK (contexto IN ('ENTREGA', 'COBRANZA')),

    CONSTRAINT pagos_contexto_referencias_check
        CHECK (
            (contexto = 'ENTREGA'
                AND entrega_id IS NOT NULL
                AND pedido_id IS NOT NULL)
            OR
            (contexto = 'COBRANZA'
                AND cuenta_id IS NOT NULL)
        ),

    CONSTRAINT pagos_comprobante_no_efectivo_check
        CHECK (
            metodo = 'EFECTIVO'
            OR (
                comprobante_url IS NOT NULL
                AND BTRIM(comprobante_url) <> ''
            )
        ),

    CONSTRAINT pagos_estado_verificacion_check
        CHECK (
            estado_verificacion IN (
                'NO_REQUIERE',
                'PENDIENTE',
                'VERIFICADO',
                'OBSERVADO'
            )
        ),

    CONSTRAINT pagos_verificacion_metodo_check
        CHECK (
            (metodo = 'EFECTIVO'
                AND estado_verificacion = 'NO_REQUIERE')
            OR
            (metodo <> 'EFECTIVO'
                AND estado_verificacion IN (
                    'PENDIENTE',
                    'VERIFICADO',
                    'OBSERVADO'
                ))
        ),

    CONSTRAINT pagos_datos_verificacion_check
        CHECK (
            (
                estado_verificacion IN ('NO_REQUIERE', 'PENDIENTE')
                AND verificado_por IS NULL
                AND verificado_en IS NULL
            )
            OR
            (
                estado_verificacion IN ('VERIFICADO', 'OBSERVADO')
                AND verificado_por IS NOT NULL
                AND verificado_en IS NOT NULL
            )
        ),

    CONSTRAINT pagos_observacion_observado_check
        CHECK (
            estado_verificacion <> 'OBSERVADO'
            OR (
                observacion_verificacion IS NOT NULL
                AND BTRIM(observacion_verificacion) <> ''
            )
        )
);

CREATE INDEX idx_pagos_cliente_estado_verificacion
    ON pagos (cliente_id, estado_verificacion, registrado_en DESC);

CREATE INDEX idx_pagos_cuenta_registrado
    ON pagos (cuenta_id, registrado_en DESC);

CREATE INDEX idx_pagos_por_verificar
    ON pagos (registrado_en DESC)
    WHERE estado_verificacion = 'PENDIENTE';


-- Saldos vigentes; "vencida" se deriva de la fecha y no se persiste.
CREATE VIEW vw_saldo_cliente AS
SELECT
    cxc.cliente_id,
    cxc.vendedor_id,
    SUM(cxc.saldo) AS saldo_pendiente,
    COUNT(*) AS cuentas_pendientes,
    COUNT(*) FILTER (
        WHERE cxc.fecha_vencimiento < CURRENT_DATE
    ) AS cuentas_vencidas
FROM cuentas_por_cobrar AS cxc
WHERE cxc.estado = 'PENDIENTE'
  AND cxc.saldo > 0
GROUP BY cxc.cliente_id, cxc.vendedor_id;


INSERT INTO schema_migraciones (version, descripcion)
VALUES (
    '006',
    'Repartidores, entregas parciales, devoluciones, cobranza y pagos'
);

COMMIT;
