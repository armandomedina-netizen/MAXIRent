# ADR 0037: Unidades vendidas acumuladas por mes

Fecha: 2026-12-03

## Contexto

Además de las unidades en proceso de venta (estatus Abierto, ADR 0036), se pidió llevar la relación de las unidades ya vendidas: el mismo reporte `Unidades-Venta.php` con estatus **Cerrado**, filtrado por **Fecha Venta** del mes corriente, guardado en un archivo de Sheets propio con las mismas columnas de Maxinet y actualizado cada mañana, **agregando** a lo que ya está en la hoja.

El archivo ya traía el histórico cargado a mano: 826 ventas (enero 2025 a octubre 2026), que son exactamente las 826 cerradas que Maxinet regresa para 2025 y 2026 (mismo conteo, misma suma de Id y de sus cuadrados, 3-dic-2026). Las fechas y el Id están como fecha y número; los precios, el MOI y la depreciación como texto (`$ 967,000.00`), tal como salen del Excel de la página.

Con estatus Cerrado la página manda `Desde` y `Hasta` (`yyyy-mm-dd`, por Fecha Venta, ambos inclusive): se probó el 3-dic contra la página con 2026-10-27..2026-10-27 (1 venta), octubre (2), noviembre (0) y diciembre al día 3 (0).

## Decisión

1. **Rango:** del día 1 del mes corriente a hoy (hora de Ciudad de México). Los días 1 a 3 del mes también se pide el mes anterior, por ventas que se cierran con unos días de atraso (la misma regla que MKT Monday, ADR 0023). `DESDE` y `HASTA` permiten otro rango para una carga manual (entradas del `workflow_dispatch`).
2. **Acumular por Id, nunca borrar.** Un Id nuevo se agrega al final (ordenados por Fecha Venta y luego Id); uno que ya está se reescribe en su misma fila sólo si Maxinet cambió algún valor; uno que ya no aparece en Maxinet se deja como está y el log lo cuenta como aviso. La llave es el Id del reporte, no la placa.
3. **Mismo código que ADR 0036** (login, 45 columnas, limpieza y tipos): `maxinet_unidades_vendidas.py` vive en la misma carpeta e importa `maxinet_unidades_venta.py`, así un cambio de columnas en Maxinet se ajusta en un solo `ENCABEZADO`.
4. **Comparación por valor, no por tipo:** una fila pegada a mano con el precio como texto y la misma fila de Maxinet con el precio como número no cuentan como cambio. Las filas que se agregan o actualizan llevan los tipos de ADR 0036 (precios como número con formato de moneda). `RETIPAR_TODO=1` es una corrida única, sólo con OK del dueño del archivo, para reescribir con tipos las filas cargadas a mano (mismos valores).
5. **Salvaguardas** (se detiene sin escribir): encabezado distinto, Id repetido en la hoja, una unidad que no viene Cerrada o con Fecha Venta fuera del rango pedido (Maxinet ignoró el filtro), más las de `normalizar_filas`. Que no haya ventas en el rango es normal y sólo actualiza la hora en `AU1:AU2`.
6. **Pestaña por gid** (`WORKSHEET_UNIDADES_VENDIDAS`, variable opcional; por omisión gid 0), para que renombrar "Hoja 1" no rompa la corrida. El archivo va en el secret `SPREADSHEET_ID_UNIDADES_VENDIDAS`; la cuenta de servicio ya es editora.
7. **Horario:** una vez al día a las 8:25 desde el Vigilante (minuto libre entre las ventanas de 8:20 y 8:30); el reloj de GitHub de respaldo a las 9:25 y 11:25. Las repeticiones no duplican.

## Verificación

- 26 pruebas nuevas (99 en la carpeta). Cuatro mutantes (comparar sin tipar, sin el mes anterior, sin validar el rango, sin ordenar) fallan las pruebas.
- Corrida en seco contra el archivo real con una venta real de octubre: 826 en la hoja, 0 nuevas, 0 cambios, 1 sin cambio (la fila pegada a mano cuadra con Maxinet).

## Consecuencias

- El secret `SPREADSHEET_ID_UNIDADES_VENDIDAS` ya está en Actions. La ventana de 8:25 es una entrada más de `MATUTINO.reportes` en el Apps Script `Vigilante_Maxinet` (reintentos, aviso a las 8:45 y resumen diario incluidos); se pega después de integrar a `main`, porque el Vigilante dispara sobre `main` y antes de eso GitHub responde 404.
- Una venta que Maxinet reabre o cancela después de cerrarla se queda en la hoja; el log lo avisa sólo mientras su Fecha Venta esté dentro del rango consultado.
