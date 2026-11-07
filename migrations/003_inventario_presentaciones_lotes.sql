-- =====================================================================
-- 003_inventario_presentaciones_lotes.sql
-- Albeyro Intelligent System - BD "albeyro" (PostgreSQL 17)
--
-- Reemplaza a la antigua 001_unidades_stock.sql (que NO se ejecuto).
-- Modelo:
--   * Cada producto tiene una PRESENTACION BASE (la minima que se puede
--     vender o regalar). Todo el stock se controla en esa base (entero).
--   * Las demas presentaciones (caja, tira, pack, pomo...) son una
--     equivalencia entera en la base y un precio propio.
--   * El stock vive en LOTES con fecha de vencimiento obligatoria.
--   * Las ventas descuentan primero el lote que vence antes (FEFO).
--
-- UN SOLO ARCHIVO: primero borra los productos/pedidos de PRUEBA y luego crea
-- el modelo definitivo. NO borra usuarios ni clientes.
-- Hacer respaldo antes. Ejecutar con psql desde terminal (usa \prompt y \if).
-- Es transaccional: si algo falla, no queda nada a medias.
-- =====================================================================
\set ON_ERROR_STOP on

\echo
\echo 'Se borraran TODOS los productos, pedidos, entregas y movimientos de stock de prueba.'
\echo 'Usuarios y clientes NO se tocan.'
\prompt 'Escribe SI (en mayusculas) para continuar: ' confirmacion
SELECT (:'confirmacion' = 'SI') AS confirmado \gset

\if :confirmado
BEGIN;

TRUNCATE TABLE movimientos_stock, entregas, detalle_pedidos, pedidos,
               producto_precios, productos
    RESTART IDENTITY CASCADE;


CREATE TABLE IF NOT EXISTS schema_migraciones (
    version     VARCHAR(50) PRIMARY KEY,
    descripcion TEXT,
    aplicada_en TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM schema_migraciones WHERE version = '003') THEN
        RAISE EXCEPTION 'La migracion 003 ya fue aplicada.';
    END IF;
    IF EXISTS (SELECT 1 FROM productos)
       OR EXISTS (SELECT 1 FROM detalle_pedidos)
       OR EXISTS (SELECT 1 FROM movimientos_stock) THEN
        RAISE EXCEPTION 'Hay datos en productos/detalle_pedidos/movimientos_stock. Ejecuta primero 002_limpiar_datos_prueba.sql.';
    END IF;
END $$;

-- ---------------------------------------------------------------------
-- 1. Rol SECRETARIA
-- ---------------------------------------------------------------------
ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_rol_check;
ALTER TABLE usuarios ADD CONSTRAINT usuarios_rol_check
    CHECK (rol IN ('GERENTE','ADMIN','SECRETARIA','VENDEDOR','REPARTIDOR'));

-- ---------------------------------------------------------------------
-- 2. Catalogo de presentaciones (editable, no es una lista fija)
--    codigo_sunat = Catalogo SUNAT N° 03 (unidad de medida).
--    TIRA y POMO quedan en NULL: validar con tu facturador/OSE.
-- ---------------------------------------------------------------------
CREATE TABLE presentaciones (
    id           SERIAL PRIMARY KEY,
    codigo       VARCHAR(10) NOT NULL UNIQUE,
    nombre       VARCHAR(40) NOT NULL,
    codigo_sunat VARCHAR(3),
    orden        SMALLINT NOT NULL DEFAULT 100,
    activo       BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO presentaciones (codigo, nombre, codigo_sunat, orden) VALUES
    ('CJA',  'Caja',   'BX',  10),
    ('PQT',  'Pack',   'PK',  20),
    ('TIRA', 'Tira',   NULL,  30),
    ('POMO', 'Pomo',   NULL,  40),
    ('BLS',  'Bolsa',  'BG',  50),
    ('UND',  'Unidad', 'NIU', 60);

-- ---------------------------------------------------------------------
-- 3. Productos: presentacion base, categoria, stock minimo, datos SUNAT
--    (las columnas viejas unidad_venta, cantidad_por_caja, stock_en_cajas
--     y stock_en_unidades quedan en desuso; se eliminaran mas adelante)
-- ---------------------------------------------------------------------
ALTER TABLE productos
    ADD COLUMN categoria            VARCHAR(60),
    ADD COLUMN presentacion_base_id INTEGER NOT NULL REFERENCES presentaciones(id),
    ADD COLUMN stock_minimo         INTEGER NOT NULL DEFAULT 0 CHECK (stock_minimo >= 0),
    ADD COLUMN afectacion_igv       VARCHAR(2) NOT NULL DEFAULT '10'
        CHECK (afectacion_igv IN ('10','20','30')),   -- Catalogo 07: gravado / exonerado / inafecto
    ADD COLUMN codigo_sunat         VARCHAR(8);       -- Catalogo 25 (opcional)

CREATE INDEX idx_productos_categoria ON productos (categoria);

-- ---------------------------------------------------------------------
-- 4. Presentaciones por producto
--    equivalencia = cuantas unidades de la BASE contiene (base = 1)
-- ---------------------------------------------------------------------
CREATE TABLE producto_presentaciones (
    id                SERIAL PRIMARY KEY,
    producto_id       INTEGER NOT NULL REFERENCES productos(id) ON DELETE CASCADE,
    presentacion_id   INTEGER NOT NULL REFERENCES presentaciones(id),
    equivalencia      INTEGER NOT NULL CHECK (equivalencia > 0),
    precio            NUMERIC(10,2) CHECK (precio >= 0),        -- con IGV incluido
    vendible          BOOLEAN NOT NULL DEFAULT TRUE,
    solo_bonificacion BOOLEAN NOT NULL DEFAULT FALSE,
    codigo_sunat      VARCHAR(3),                               -- reemplaza al del catalogo si se llena
    activo            BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (producto_id, presentacion_id),
    CHECK (NOT (vendible AND solo_bonificacion)),
    CHECK (NOT vendible OR precio IS NOT NULL)
);
-- Una sola presentacion con equivalencia 1 por producto: la base
CREATE UNIQUE INDEX uq_producto_base_unica
    ON producto_presentaciones (producto_id) WHERE equivalencia = 1;

-- La base del producto debe existir en sus presentaciones con equivalencia 1
-- (se valida al final de la transaccion, para poder insertar en cualquier orden)
CREATE OR REPLACE FUNCTION fn_validar_base_producto() RETURNS trigger AS $$
DECLARE
    v_producto INTEGER;
BEGIN
    IF TG_TABLE_NAME = 'productos' THEN
        v_producto := COALESCE(NEW.id, OLD.id);
    ELSE
        v_producto := COALESCE(OLD.producto_id, NEW.producto_id);
    END IF;

    IF EXISTS (SELECT 1 FROM productos WHERE id = v_producto)
       AND NOT EXISTS (
            SELECT 1
              FROM productos p
              JOIN producto_presentaciones pp
                ON pp.producto_id = p.id
               AND pp.presentacion_id = p.presentacion_base_id
               AND pp.equivalencia = 1
               AND pp.activo
             WHERE p.id = v_producto) THEN
        RAISE EXCEPTION 'El producto % debe tener su presentacion base activa con equivalencia 1.', v_producto;
    END IF;
    RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_base_en_productos
    AFTER INSERT OR UPDATE OF presentacion_base_id ON productos
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fn_validar_base_producto();

CREATE CONSTRAINT TRIGGER trg_base_en_presentaciones
    AFTER INSERT OR UPDATE OR DELETE ON producto_presentaciones
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fn_validar_base_producto();

-- ---------------------------------------------------------------------
-- 5. Ingresos de mercaderia (cabecera + detalle) y lotes
-- ---------------------------------------------------------------------
CREATE TABLE ingresos_mercaderia (
    id            SERIAL PRIMARY KEY,
    proveedor     VARCHAR(150),
    documento_ref VARCHAR(40),                 -- guia o factura del proveedor
    fecha_ingreso DATE NOT NULL DEFAULT CURRENT_DATE,
    usuario_id    INTEGER NOT NULL REFERENCES usuarios(id),
    observaciones TEXT,
    creado_en     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE ingreso_detalles (
    id                SERIAL PRIMARY KEY,
    ingreso_id        INTEGER NOT NULL REFERENCES ingresos_mercaderia(id) ON DELETE CASCADE,
    producto_id       INTEGER NOT NULL REFERENCES productos(id),
    presentacion_id   INTEGER NOT NULL REFERENCES presentaciones(id),
    cantidad          INTEGER NOT NULL CHECK (cantidad > 0),
    equivalencia      INTEGER NOT NULL CHECK (equivalencia > 0),   -- la llena el sistema
    cantidad_base     INTEGER GENERATED ALWAYS AS (cantidad * equivalencia) STORED,
    fecha_vencimiento DATE NOT NULL,                               -- obligatoria
    codigo_lote       VARCHAR(40)
);

CREATE TABLE lotes (
    id                 SERIAL PRIMARY KEY,
    producto_id        INTEGER NOT NULL REFERENCES productos(id),
    ingreso_detalle_id INTEGER UNIQUE REFERENCES ingreso_detalles(id),
    codigo_lote        VARCHAR(40),
    fecha_vencimiento  DATE NOT NULL,
    cantidad_inicial   INTEGER NOT NULL CHECK (cantidad_inicial > 0),
    cantidad_actual    INTEGER NOT NULL CHECK (cantidad_actual >= 0),
    creado_en          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (cantidad_actual <= cantidad_inicial)
);
CREATE INDEX idx_lotes_fefo ON lotes (producto_id, fecha_vencimiento, id)
    WHERE cantidad_actual > 0;

-- ---------------------------------------------------------------------
-- 6. Movimientos de stock (se recrea: la tabla anterior solo tenia datos de prueba)
--    cantidad_base es con signo: + ingresa, - sale
-- ---------------------------------------------------------------------
DROP TABLE movimientos_stock;
CREATE TABLE movimientos_stock (
    id                    SERIAL PRIMARY KEY,
    producto_id           INTEGER NOT NULL REFERENCES productos(id),
    lote_id               INTEGER REFERENCES lotes(id),
    pedido_id             INTEGER REFERENCES pedidos(id),
    tipo                  VARCHAR(12) NOT NULL
        CHECK (tipo IN ('INGRESO','SALIDA','DEVOLUCION','AJUSTE')),
    cantidad_base         INTEGER NOT NULL CHECK (cantidad_base <> 0),
    stock_base_resultante INTEGER NOT NULL CHECK (stock_base_resultante >= 0),
    usuario_id            INTEGER REFERENCES usuarios(id),
    observaciones         TEXT,
    registrado_en         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_mov_producto ON movimientos_stock (producto_id, registrado_en DESC);

-- ---------------------------------------------------------------------
-- 7. Detalle de pedidos: presentacion, equivalencia (snapshot), bonificacion
-- ---------------------------------------------------------------------
ALTER TABLE detalle_pedidos DROP CONSTRAINT IF EXISTS detalle_pedidos_unidad_check;
ALTER TABLE detalle_pedidos ALTER COLUMN unidad DROP NOT NULL;   -- en desuso
ALTER TABLE detalle_pedidos
    ADD COLUMN presentacion_id INTEGER NOT NULL REFERENCES presentaciones(id),
    ADD COLUMN equivalencia    INTEGER NOT NULL CHECK (equivalencia > 0),   -- la llena el sistema
    ADD COLUMN es_bonificacion BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN cantidad_base   INTEGER GENERATED ALWAYS AS (cantidad * equivalencia) STORED,
    ADD CONSTRAINT ck_bonificacion_sin_precio
        CHECK (NOT es_bonificacion OR (precio_unitario = 0 AND subtotal = 0));

-- Lotes de los que salio cada linea (para devolver al mismo lote al cancelar)
CREATE TABLE detalle_pedido_lotes (
    id                SERIAL PRIMARY KEY,
    detalle_pedido_id INTEGER NOT NULL REFERENCES detalle_pedidos(id) ON DELETE CASCADE,
    lote_id           INTEGER NOT NULL REFERENCES lotes(id),
    cantidad_base     INTEGER NOT NULL CHECK (cantidad_base > 0)
);

-- ---------------------------------------------------------------------
-- 8. Triggers: el sistema llena la equivalencia y crea el lote
-- ---------------------------------------------------------------------
-- 8.1 Ingreso: toma la equivalencia vigente de la presentacion
CREATE OR REPLACE FUNCTION fn_ingreso_detalle_antes() RETURNS trigger AS $$
BEGIN
    SELECT equivalencia INTO NEW.equivalencia
      FROM producto_presentaciones
     WHERE producto_id = NEW.producto_id
       AND presentacion_id = NEW.presentacion_id
       AND activo;
    IF NEW.equivalencia IS NULL THEN
        RAISE EXCEPTION 'El producto % no tiene activa la presentacion %.', NEW.producto_id, NEW.presentacion_id;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_ingreso_detalle_antes
    BEFORE INSERT ON ingreso_detalles
    FOR EACH ROW EXECUTE FUNCTION fn_ingreso_detalle_antes();

-- 8.2 Ingreso: crea el lote y el movimiento
CREATE OR REPLACE FUNCTION fn_ingreso_detalle_despues() RETURNS trigger AS $$
DECLARE
    v_lote   INTEGER;
    v_total  INTEGER;
    v_user   INTEGER;
BEGIN
    PERFORM 1 FROM productos WHERE id = NEW.producto_id FOR UPDATE;

    INSERT INTO lotes (producto_id, ingreso_detalle_id, codigo_lote, fecha_vencimiento,
                       cantidad_inicial, cantidad_actual)
    VALUES (NEW.producto_id, NEW.id, NEW.codigo_lote, NEW.fecha_vencimiento,
            NEW.cantidad_base, NEW.cantidad_base)
    RETURNING id INTO v_lote;

    SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
      FROM lotes WHERE producto_id = NEW.producto_id;
    SELECT usuario_id INTO v_user FROM ingresos_mercaderia WHERE id = NEW.ingreso_id;

    INSERT INTO movimientos_stock (producto_id, lote_id, tipo, cantidad_base,
                                   stock_base_resultante, usuario_id)
    VALUES (NEW.producto_id, v_lote, 'INGRESO', NEW.cantidad_base, v_total, v_user);
    RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_ingreso_detalle_despues
    AFTER INSERT ON ingreso_detalles
    FOR EACH ROW EXECUTE FUNCTION fn_ingreso_detalle_despues();

-- 8.3 Pedido: toma la equivalencia vigente y valida que se pueda vender/regalar
CREATE OR REPLACE FUNCTION fn_detalle_pedido_antes() RETURNS trigger AS $$
DECLARE
    r producto_presentaciones%ROWTYPE;
BEGIN
    SELECT * INTO r
      FROM producto_presentaciones
     WHERE producto_id = NEW.producto_id
       AND presentacion_id = NEW.presentacion_id
       AND activo;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El producto % no tiene activa la presentacion %.', NEW.producto_id, NEW.presentacion_id;
    END IF;
    IF NEW.es_bonificacion THEN
        IF NOT (r.solo_bonificacion OR r.vendible) THEN
            RAISE EXCEPTION 'Esa presentacion no se puede bonificar.';
        END IF;
    ELSIF NOT r.vendible THEN
        RAISE EXCEPTION 'Esa presentacion no esta disponible para venta.';
    END IF;
    NEW.equivalencia := r.equivalencia;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_detalle_pedido_antes
    BEFORE INSERT ON detalle_pedidos
    FOR EACH ROW EXECUTE FUNCTION fn_detalle_pedido_antes();

-- ---------------------------------------------------------------------
-- 9. Confirmar y cancelar pedidos (atomico, FEFO, sin deadlocks)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_confirmar_pedido(p_pedido_id INTEGER, p_usuario_id INTEGER)
RETURNS void AS $$
DECLARE
    v_estado   VARCHAR(20);
    d          RECORD;
    l          RECORD;
    v_falta    INTEGER;
    v_toma     INTEGER;
    v_total    INTEGER;
BEGIN
    SELECT estado INTO v_estado FROM pedidos WHERE id = p_pedido_id FOR UPDATE;
    IF v_estado IS NULL THEN
        RAISE EXCEPTION 'Pedido % no existe.', p_pedido_id;
    END IF;
    IF v_estado <> 'PENDIENTE' THEN
        RAISE EXCEPTION 'Solo se confirman pedidos PENDIENTE (estado actual: %).', v_estado;
    END IF;

    -- Bloqueo de productos en orden fijo (evita deadlocks entre pedidos)
    PERFORM 1 FROM productos
     WHERE id IN (SELECT producto_id FROM detalle_pedidos WHERE pedido_id = p_pedido_id)
     ORDER BY id FOR UPDATE;

    FOR d IN
        SELECT id, producto_id, cantidad_base
          FROM detalle_pedidos
         WHERE pedido_id = p_pedido_id
         ORDER BY producto_id, id
    LOOP
        v_falta := d.cantidad_base;
        FOR l IN
            SELECT id, cantidad_actual
              FROM lotes
             WHERE producto_id = d.producto_id
               AND cantidad_actual > 0
               AND fecha_vencimiento >= CURRENT_DATE
             ORDER BY fecha_vencimiento, id
             FOR UPDATE
        LOOP
            EXIT WHEN v_falta = 0;
            v_toma := LEAST(l.cantidad_actual, v_falta);
            UPDATE lotes SET cantidad_actual = cantidad_actual - v_toma WHERE id = l.id;
            INSERT INTO detalle_pedido_lotes (detalle_pedido_id, lote_id, cantidad_base)
            VALUES (d.id, l.id, v_toma);

            SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
              FROM lotes WHERE producto_id = d.producto_id;
            INSERT INTO movimientos_stock (producto_id, lote_id, pedido_id, tipo,
                                           cantidad_base, stock_base_resultante, usuario_id)
            VALUES (d.producto_id, l.id, p_pedido_id, 'SALIDA', -v_toma, v_total, p_usuario_id);

            v_falta := v_falta - v_toma;
        END LOOP;

        IF v_falta > 0 THEN
            RAISE EXCEPTION 'Stock insuficiente del producto % (faltan % unidades base).', d.producto_id, v_falta;
        END IF;
    END LOOP;

    UPDATE pedidos SET estado = 'CONFIRMADO', fecha_confirmacion = NOW() WHERE id = p_pedido_id;
END $$ LANGUAGE plpgsql;

-- Regla provisional: PENDIENTE y CONFIRMADO se pueden cancelar (CONFIRMADO devuelve
-- el stock a sus lotes). EN_REPARTO / ENTREGADO NO se cancelan hasta definir la regla
-- de negocio (devolucion de mercaderia).
CREATE OR REPLACE FUNCTION fn_cancelar_pedido(p_pedido_id INTEGER, p_usuario_id INTEGER)
RETURNS void AS $$
DECLARE
    v_estado VARCHAR(20);
    x        RECORD;
    v_total  INTEGER;
BEGIN
    SELECT estado INTO v_estado FROM pedidos WHERE id = p_pedido_id FOR UPDATE;
    IF v_estado IS NULL THEN
        RAISE EXCEPTION 'Pedido % no existe.', p_pedido_id;
    END IF;
    IF v_estado IN ('EN_REPARTO','ENTREGADO') THEN
        RAISE EXCEPTION 'No se puede cancelar un pedido % (falta definir la regla de devolucion).', v_estado;
    END IF;
    IF v_estado = 'CANCELADO' THEN
        RAISE EXCEPTION 'El pedido ya esta cancelado.';
    END IF;

    IF v_estado = 'CONFIRMADO' THEN
        PERFORM 1 FROM productos
         WHERE id IN (SELECT producto_id FROM detalle_pedidos WHERE pedido_id = p_pedido_id)
         ORDER BY id FOR UPDATE;

        FOR x IN
            SELECT dpl.lote_id, dpl.cantidad_base, dp.producto_id
              FROM detalle_pedido_lotes dpl
              JOIN detalle_pedidos dp ON dp.id = dpl.detalle_pedido_id
             WHERE dp.pedido_id = p_pedido_id
             ORDER BY dp.producto_id, dpl.id
        LOOP
            UPDATE lotes SET cantidad_actual = cantidad_actual + x.cantidad_base
             WHERE id = x.lote_id;
            SELECT COALESCE(SUM(cantidad_actual), 0) INTO v_total
              FROM lotes WHERE producto_id = x.producto_id;
            INSERT INTO movimientos_stock (producto_id, lote_id, pedido_id, tipo,
                                           cantidad_base, stock_base_resultante, usuario_id)
            VALUES (x.producto_id, x.lote_id, p_pedido_id, 'DEVOLUCION', x.cantidad_base, v_total, p_usuario_id);
        END LOOP;
        DELETE FROM detalle_pedido_lotes
         WHERE detalle_pedido_id IN (SELECT id FROM detalle_pedidos WHERE pedido_id = p_pedido_id);
    END IF;

    UPDATE pedidos SET estado = 'CANCELADO' WHERE id = p_pedido_id;
END $$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------
-- 10. Vista de stock por producto (estados del dashboard)
--     stock_vendible excluye lotes vencidos.
-- ---------------------------------------------------------------------
CREATE VIEW v_productos_stock AS
SELECT p.id AS producto_id, p.codigo, p.nombre, p.categoria, p.activo,
       p.presentacion_base_id, p.stock_minimo,
       COALESCE(l.total, 0)                      AS stock_total_base,
       COALESCE(l.vendible, 0)                   AS stock_vendible_base,
       COALESCE(l.total, 0) - COALESCE(l.vendible, 0) AS stock_vencido_base,
       l.prox_venc                               AS proximo_vencimiento,
       CASE
           WHEN NOT p.activo                              THEN 'INACTIVO'
           WHEN COALESCE(l.vendible, 0) = 0               THEN 'AGOTADO'
           WHEN COALESCE(l.vendible, 0) <= p.stock_minimo THEN 'STOCK_BAJO'
           WHEN l.prox_venc <= CURRENT_DATE + 30          THEN 'POR_VENCER'
           ELSE 'DISPONIBLE'
       END AS estado
  FROM productos p
  LEFT JOIN LATERAL (
        SELECT SUM(cantidad_actual) AS total,
               SUM(cantidad_actual) FILTER (WHERE fecha_vencimiento >= CURRENT_DATE) AS vendible,
               MIN(fecha_vencimiento) FILTER (WHERE fecha_vencimiento >= CURRENT_DATE) AS prox_venc
          FROM lotes
         WHERE producto_id = p.id AND cantidad_actual > 0
  ) l ON TRUE;

-- ---------------------------------------------------------------------
INSERT INTO schema_migraciones (version, descripcion)
VALUES ('003', 'Presentaciones, lotes con vencimiento, ingresos y rol SECRETARIA');

COMMIT;
\echo 'Listo: inventario con presentaciones y lotes creado.'
\else
\echo 'Cancelado: no se cambio nada.'
\endif
