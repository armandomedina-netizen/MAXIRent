# ADR 0038: Clientes en abandono desde 2016, con la última renta del año en curso

Fecha: 2026-12-07

## Contexto

La pestaña `Clientes en abandono` del Tablero CP (ADR 0032) se alimentaba con el mes corriente por **Fecha registro**. El tablero de Prospección de clientes (Potenciales y Abandono) trabaja con otra base: el reporte completo de clientes y número de rentas, donde Potenciales exige `Fecha registro >= corte` con 2 rentas y Abandono exige más de 6 rentas y `Fecha ult.renta < corte` (el corte es la última renta más reciente menos 60 días). Con sólo el mes corriente de registro, esas reglas no tienen de dónde salir: un cliente de abandono se registró años atrás.

Medido el 2026-12-07 contra Maxinet: de 2016-01-01 a hoy el reporte trae 42,706 clientes (~8 MB, ~65 s). Maxinet filtra por Fecha registro, no por Fecha ult.renta. Quedándose con la última renta de 2026 son 7,307 clientes; con sólo diciembre serían unos 400, y el Abandono quedaría vacío (por eso no se filtra por mes).

## Decisión

1. **Consulta de 2016-01-01 al día de hoy** (hora de Ciudad de México), una sola petición. `FECHA_DESDE` y `FECHA_HASTA` siguen permitiendo corridas manuales.
2. **Segundo filtro antes de escribir:** sólo se conservan los clientes con `Fecha ult.renta` del año en curso (`ANIO_ULTIMA_RENTA` lo fija a mano). Un cliente sin ult.renta o de otro año no se escribe. La forma de la fecha se valida antes de filtrar.
3. **Reemplazo completo en cada corrida**, no por bloques: los días sin rentar cambian a diario y la última renta puede mover a un cliente de año. Se escribe A2:R ordenado por (Fecha registro, No. Cliente) en tandas de 800 filas y se limpia el sobrante.
4. **Salvaguarda del 80%** sólo cuando la hoja ya tiene el mismo año de ult.renta; el primer día del año nuevo la hoja se reinicia sin esa revisión. `FORZAR=1` la omite.
5. **El filtro de la hoja se amplía** a todas las filas con datos conservando sus criterios (estaba fijado a la fila 1000), y la hoja crece con `add_rows` cuando no caben.
6. **Sin cambios** en pestaña (gid), horario (8:35), secrets, encabezados de 18 columnas ni formato de columnas. La Guardia y el Vigilante no se tocan.
7. Las reglas del tablero (corte de 60 días, Potenciales, Abandono) **no** se aplican en la automatización: la pestaña entrega la base y el tablero calcula, como hoy.

## Consecuencias

- La pestaña pasa de ~350 a ~7,300 filas (~130 mil celdas) y la corrida de ~1 min a ~3 min. Sigue dentro del límite de 30 min del workflow.
- Los clientes con ult.renta de años anteriores dejan de estar en la hoja. Quien necesite otro año debe usar `ANIO_ULTIMA_RENTA`.
- Mover esta automatización al repositorio de Corto Plazo queda como paso aparte (secrets, ventana del Vigilante y minutos de Actions de un repositorio privado).
