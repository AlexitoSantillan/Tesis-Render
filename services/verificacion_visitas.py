"""Cálculo de permanencia de vendedores dentro de la geocerca."""

from math import asin, cos, radians, sin, sqrt


def distancia_haversine_m(latitud_a, longitud_a, latitud_b, longitud_b):
    """Distancia en metros entre dos puntos WGS84 aproximados."""
    radio_tierra = 6_371_000.0
    phi1, phi2 = radians(float(latitud_a)), radians(float(latitud_b))
    delta_phi = radians(float(latitud_b) - float(latitud_a))
    delta_lambda = radians(float(longitud_b) - float(longitud_a))
    valor = (
        sin(delta_phi / 2) ** 2
        + cos(phi1) * cos(phi2) * sin(delta_lambda / 2) ** 2
    )
    return 2 * radio_tierra * asin(sqrt(valor))


def segundos_permanencia(puntos, cliente_latitud, cliente_longitud,
                         radio_metros, gap_max_segundos):
    """Suma intervalos consecutivos dentro del radio, cortando huecos grandes."""
    if not puntos or cliente_latitud is None or cliente_longitud is None:
        return 0
    ordenados = sorted(puntos, key=lambda punto: punto[0])
    total = 0
    anterior_dentro = False
    anterior_hora = None
    for hora, latitud, longitud in ordenados:
        distancia = distancia_haversine_m(
            latitud, longitud, cliente_latitud, cliente_longitud
        )
        dentro = distancia <= float(radio_metros)
        if (
            anterior_hora is not None
            and anterior_dentro
            and dentro
        ):
            delta = (hora - anterior_hora).total_seconds()
            if 0 <= delta <= int(gap_max_segundos):
                total += int(delta)
        anterior_hora = hora
        anterior_dentro = dentro
    return total


def verificar_fecha(cursor, fecha, ahora):
    """Verifica en un solo conjunto SQL todas las visitas pendientes de una fecha.

    Se prefiltan las ubicaciones por caja geográfica antes de aplicar Haversine.
    Las ubicaciones simuladas, sin precisión o fuera del umbral no cuentan.
    """
    cursor.execute(
        """
        WITH cfg AS (
            SELECT radio_permanencia_m::double precision AS radio,
                   minutos_permanencia * 60 AS segundos_min,
                   gap_max_segundos,
                   precision_max_m::double precision AS precision_max,
                   6371000.0 AS tierra,
                   111000.0 AS metros_grado
            FROM parametros_monitoreo
            WHERE id = 1
        ), pendientes AS (
            SELECT DISTINCT v.vendedor_id, v.cliente_id, v.fecha,
                   c.latitud::double precision AS cliente_lat,
                   c.longitud::double precision AS cliente_lon,
                   cfg.*
            FROM visitas v
            JOIN clientes c ON c.id = v.cliente_id
            CROSS JOIN cfg
            WHERE v.fecha = %s
              AND v.verificacion_gps = 'PENDIENTE'
        ), pings AS (
            SELECT uv.vendedor_id, (uv.registrado_en AT TIME ZONE 'America/Lima')::date AS fecha,
                   uv.registrado_en, uv.latitud::double precision AS latitud,
                   uv.longitud::double precision AS longitud,
                   LEAD(uv.registrado_en) OVER (
                       PARTITION BY uv.vendedor_id,(uv.registrado_en AT TIME ZONE 'America/Lima')::date
                       ORDER BY uv.registrado_en
                   ) AS siguiente_en,
                   LEAD(uv.latitud::double precision) OVER (
                       PARTITION BY uv.vendedor_id,(uv.registrado_en AT TIME ZONE 'America/Lima')::date
                       ORDER BY uv.registrado_en
                   ) AS siguiente_lat,
                   LEAD(uv.longitud::double precision) OVER (
                       PARTITION BY uv.vendedor_id,(uv.registrado_en AT TIME ZONE 'America/Lima')::date
                       ORDER BY uv.registrado_en
                   ) AS siguiente_lon
            FROM ubicaciones_vendedor uv
            JOIN (SELECT DISTINCT vendedor_id,fecha FROM pendientes) p
              ON p.vendedor_id=uv.vendedor_id
             AND p.fecha=(uv.registrado_en AT TIME ZONE 'America/Lima')::date
            WHERE uv.precision_metros IS NOT NULL
              AND uv.precision_metros <= (SELECT precision_max FROM cfg)
              AND COALESCE(uv.simulada,FALSE)=FALSE
        ), intervalos AS (
            SELECT p.vendedor_id,p.fecha,p.registrado_en,p.siguiente_en,
                   p.latitud,p.longitud,p.siguiente_lat,p.siguiente_lon,
                   EXTRACT(EPOCH FROM (p.siguiente_en-p.registrado_en))::integer AS segundos
            FROM pings p
            WHERE p.siguiente_en IS NOT NULL
              AND EXTRACT(EPOCH FROM (p.siguiente_en-p.registrado_en))
                  BETWEEN 0 AND (SELECT gap_max_segundos FROM cfg)
        ), asignados AS (
            SELECT k.vendedor_id,k.cliente_id,k.fecha,k.radio,k.segundos_min,
                   k.cliente_lat,k.cliente_lon,k.tierra,i.segundos,
                   k.tierra * 2 * ASIN(SQRT(LEAST(1.0,
                       POWER(SIN(RADIANS(i.latitud-k.cliente_lat)/2),2)
                       + COS(RADIANS(k.cliente_lat))*COS(RADIANS(i.latitud))
                         * POWER(SIN(RADIANS(i.longitud-k.cliente_lon)/2),2)))) AS d1,
                   k.tierra * 2 * ASIN(SQRT(LEAST(1.0,
                       POWER(SIN(RADIANS(i.siguiente_lat-k.cliente_lat)/2),2)
                       + COS(RADIANS(k.cliente_lat))*COS(RADIANS(i.siguiente_lat))
                         * POWER(SIN(RADIANS(i.siguiente_lon-k.cliente_lon)/2),2)))) AS d2
            FROM pendientes k
            JOIN intervalos i ON i.vendedor_id=k.vendedor_id AND i.fecha=k.fecha
             AND i.latitud BETWEEN k.cliente_lat-k.radio/k.metros_grado
                               AND k.cliente_lat+k.radio/k.metros_grado
             AND i.longitud BETWEEN k.cliente_lon-k.radio/(k.metros_grado*GREATEST(0.01,ABS(COS(RADIANS(k.cliente_lat)))))
                                AND k.cliente_lon+k.radio/(k.metros_grado*GREATEST(0.01,ABS(COS(RADIANS(k.cliente_lat)))))
             AND i.siguiente_lat BETWEEN k.cliente_lat-k.radio/k.metros_grado
                                     AND k.cliente_lat+k.radio/k.metros_grado
             AND i.siguiente_lon BETWEEN k.cliente_lon-k.radio/(k.metros_grado*GREATEST(0.01,ABS(COS(RADIANS(k.cliente_lat)))))
                                      AND k.cliente_lon+k.radio/(k.metros_grado*GREATEST(0.01,ABS(COS(RADIANS(k.cliente_lat)))))
        ), acumulados AS (
            SELECT vendedor_id,cliente_id,fecha,
                   COALESCE(SUM(CASE WHEN d1<=radio AND d2<=radio THEN segundos ELSE 0 END),0)::integer AS permanencia_segundos
            FROM asignados
            GROUP BY vendedor_id,cliente_id,fecha
        ), calculados AS (
            SELECT p.vendedor_id,p.cliente_id,p.fecha,
                   COALESCE(a.permanencia_segundos, 0) AS permanencia_segundos,
                   CASE WHEN COALESCE(a.permanencia_segundos, 0) >= p.segundos_min
                        THEN 'VERIFICADA' ELSE 'SIN_EVIDENCIA' END AS verificacion
            FROM pendientes p
            LEFT JOIN acumulados a ON a.vendedor_id=p.vendedor_id
                                  AND a.cliente_id=p.cliente_id
                                  AND a.fecha=p.fecha
        )
        UPDATE visitas v
        SET permanencia_segundos = c.permanencia_segundos,
            verificacion_gps = c.verificacion,
            verificada_en = %s
        FROM calculados c
        WHERE v.vendedor_id=c.vendedor_id
          AND v.cliente_id=c.cliente_id
          AND v.fecha=c.fecha
          AND v.verificacion_gps='PENDIENTE'
        """,
        (fecha, ahora),
    )
    return cursor.rowcount
