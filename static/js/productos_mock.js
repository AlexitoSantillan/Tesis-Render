"use strict";

/* Datos temporales: reemplazar PRODUCTOS_MOCK por fetchConToken('/api/productos')
   cuando existan los endpoints de catálogo, unidades y lotes. */
const PRODUCTOS_MOCK = [
    {
        id: 1, codigo: "000001", nombre: "Caramelo Spray Soda", categoria: "Caramelos", activo: true,
        unidad_base: "UND", stock_base: 258, stock_minimo: 120,
        presentaciones: [
            {unidad: "CJA", equivalencia: 20, precio: 45.00, venta: true, bonificacion: false, sunat_unidad: "BX", igv: "10"},
            {unidad: "UND", equivalencia: 1, precio: 2.50, venta: true, bonificacion: false, sunat_unidad: "NIU", igv: "10"}
        ],
        lotes: [{ingreso: "2026-08-18", restante: 238, vencimiento: "2026-11-02"}, {ingreso: "2026-09-05", restante: 20, vencimiento: "2027-02-15"}], codigo_sunat: ""
    },
    {
        id: 2, codigo: "000053", nombre: "Papi Chips Picante", categoria: "Snacks", activo: true,
        unidad_base: "UND", stock_base: 86, stock_minimo: 108,
        presentaciones: [
            {unidad: "CJA", equivalencia: 108, precio: 82.00, venta: true, bonificacion: false, sunat_unidad: "BX", igv: "10"},
            {unidad: "TIRA", equivalencia: 12, precio: 10.00, venta: true, bonificacion: false, sunat_unidad: "PK", igv: "10"},
            {unidad: "UND", equivalencia: 1, precio: 1.00, venta: true, bonificacion: true, sunat_unidad: "NIU", igv: "10"}
        ],
        lotes: [{ingreso: "2026-07-15", restante: 86, vencimiento: "2026-10-23"}], codigo_sunat: ""
    },
    {
        id: 3, codigo: "000047", nombre: "Galleta Black Out", categoria: "Galletas", activo: true,
        unidad_base: "PQT", stock_base: 3210, stock_minimo: 160,
        presentaciones: [{unidad: "CJA", equivalencia: 8, precio: 54.00, venta: true, bonificacion: false, sunat_unidad: "BX", igv: "10"}, {unidad: "PQT", equivalencia: 1, precio: 7.00, venta: true, bonificacion: false, sunat_unidad: "PK", igv: "10"}],
        lotes: [{ingreso: "2026-08-20", restante: 1210, vencimiento: "2026-12-30"}, {ingreso: "2026-09-18", restante: 2000, vencimiento: "2027-04-10"}], codigo_sunat: ""
    },
    {
        id: 4, codigo: "000060", nombre: "Pomo de Manjar Blanco", categoria: "Dulces", activo: true,
        unidad_base: "POMO", stock_base: 0, stock_minimo: 12,
        presentaciones: [{unidad: "POMO", equivalencia: 1, precio: 6.50, venta: true, bonificacion: false, sunat_unidad: "NIU", igv: "10"}],
        lotes: [], codigo_sunat: ""
    },
    {
        id: 5, codigo: "000005", nombre: "Galleta Casino Turrón", categoria: "Galletas", activo: true,
        unidad_base: "PQT", stock_base: 76, stock_minimo: 48,
        presentaciones: [{unidad: "CJA", equivalencia: 6, precio: 40.00, venta: true, bonificacion: false, sunat_unidad: "BX", igv: "10"}, {unidad: "PQT", equivalencia: 1, precio: 7.00, venta: true, bonificacion: false, sunat_unidad: "PK", igv: "10"}],
        lotes: [{ingreso: "2026-08-12", restante: 76, vencimiento: "2026-10-28"}], codigo_sunat: ""
    },
    {
        id: 6, codigo: "000099", nombre: "Bolsa Sorpresa Escolar", categoria: "Bolsas", activo: false,
        unidad_base: "BLS", stock_base: 42, stock_minimo: 10,
        presentaciones: [{unidad: "BLS", equivalencia: 1, precio: 4.00, venta: true, bonificacion: false, sunat_unidad: "NIU", igv: "20"}],
        lotes: [{ingreso: "2026-08-01", restante: 42, vencimiento: "2027-01-25"}], codigo_sunat: ""
    }
];
