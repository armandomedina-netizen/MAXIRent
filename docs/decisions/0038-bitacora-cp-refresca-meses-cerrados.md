# ADR 0038: La Bitácora CP refresca también los meses cerrados

Fecha: 2026-12-07

## Contexto

El ADR 0029 dejó la Bitácora CP con sólo el mes en curso: cada corrida reemplaza el mes (día 1 a hoy) y elimina los meses anteriores. Los meses cerrados se guardan en pestañas aparte (`BITACORA CP NOVIEMBRE 2026`, creada el 1-dic-2026 duplicando la del mes corriente), que nadie volvía a actualizar.

El 7-dic-2026 esa pestaña no coincidía con Maxinet para el mismo rango (1 a 30 de noviembre):

| | Pestaña (carga del 1-dic) | Maxinet (7-dic) |
|---|---|---|
| Servicios | 955 | 961 |
| Justificaciones (columna AI) | 21 | 54 |
| Semáforo verde / rojo / amarillo | 572 / 367 / 16 | 610 / 346 / 5 |

Comparados servicio por servicio, 6 servicios de noviembre (fechas 14, 23, 26, 27, 29 y 30) no existían el 1-dic y 3 servicios cambiaron de Fecha Prom. un día. Octubre muestra lo mismo contra la copia que quedó en `BITACORA CP OBSOLETA`: 39 justificaciones en Maxinet contra 17. Es decir, Maxinet sigue modificando un mes semanas después de cerrado. Cada justificación tardía cambia el semáforo y el estatus del servicio, así que una pestaña congelada deja cifras de cumplimiento distintas de las del sistema.

Además, la corrida del 5-dic falló por un `Connection reset by peer` del servidor de Maxinet: la sesión reintenta conexiones al conectar, pero no cuando el servidor corta durante la respuesta del reporte (`read=0` en `Retry`, a propósito, para no repetir POST de escritura), y el módulo no tenía otro reintento.

## Decisión

1. Cada corrida, después del mes corriente, vuelve a descargar los últimos `MESES_CERRADOS` meses (2 por defecto; 0 los desactiva) y reemplaza el contenido de su pestaña `BITACORA CP <MES> <AÑO>` con la misma rutina del mes corriente (mismas columnas, fórmulas AM:AP, formato, validación de orden y salvaguarda del 80 %).
2. Si la pestaña de un mes no existe, sólo se avisa en el log: no se crean pestañas en el libro de Nuvia. Hay que crear la pestaña de cada mes al cerrarlo, duplicando la del mes corriente.
3. Un fallo en un mes cerrado no impide que el mes corriente se escriba, pero la corrida termina con código 1 para que no pase inadvertido.
4. Con `FECHA_DESDE` o `FECHA_HASTA` (corridas manuales y recuperaciones) no se toca ningún mes cerrado.
5. La descarga del reporte se reintenta hasta 3 veces, con sesión nueva y esperas de 30 y 60 s, sólo ante `ConnectionError`. Es una lectura, repetirla no duplica nada. Un timeout de lectura no se reintenta: ya esperó 15 minutos.

## Consecuencias

- Dos descargas más por corrida (~1 minuto cada una); el workflow tiene 30 minutos.
- Una pestaña de mes cerrado deja de ser una foto: refleja a Maxinet mientras el mes esté dentro de la ventana. Si Maxinet corrigiera un mes más allá de ella, se sube `MESES_CERRADOS`.
- Queda pendiente decidir si la creación de la pestaña del mes cerrado debe automatizarse y si la Guardia debe comparar el conteo de cada pestaña contra Maxinet.
