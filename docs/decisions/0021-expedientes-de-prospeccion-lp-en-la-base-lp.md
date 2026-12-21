# ADR 0021: Expedientes de prospección LP en la Base LP copia (copia fiel de la tabla)

Fecha: 2026-10-30

## Contexto

La página `lp-prospeccion-expedientes.php` de Maxinet lista los expedientes de prospección de largo plazo con la validación de cada área (CXC, mantenimiento, postventa, comercial y gerencia) y los datos del cliente. Se pidió llevar esa tabla completa a la Base LP copia ("BASE LP_AUTOMATIZADO", antes "Copia de BASE LP_AUTOMATIZADO") y mantenerla al día, sin filtros: la tabla tal como viene en Maxinet.

## Decisión

Una pestaña nueva, `EXPEDIENTES LP`, con su propia automatización (`automations/maxinet-expedientes-lp`) y su propio workflow, sin tocar `maxinet-sync`.

**Qué se copia.** La tabla con los valores por defecto del filtro de la página, que es lo que Maxinet muestra al abrirla: `Criterio=ESTATUS`, `Estatus=1` ("Pendientes") y sin fechas (348 expedientes al 2026-10-30). Se pide a `POST includes/prospeccion/expedientesData.php`; con parámetros vacíos el servidor responde `{"data": ""}`, así que los cinco campos del filtro deben ir siempre. Cada fila trae 32 celdas HTML: el botón "Ver Expediente" (se descarta) y las 31 columnas pedidas, con los nombres del reporte y en su orden, incluidos los datos de contacto.

Los expedientes "Cerrados" (`Estatus=0`) sólo salen con un rango de fechas y no están en esa vista (243 entre 2020 y hoy); no se incluyen. Un expediente que deja de estar pendiente sale de la hoja en la corrida siguiente.

**Cómo se escribe.** La pestaña se reescribe completa en cada corrida, en el orden en que Maxinet entrega las filas: no hay `append`, así que no hay duplicados ni datos viejos. Se escribe primero y se limpia lo que sobra después. `Folio` va como número y las fechas con hora (validaciones de cada área y fecha de la presentación) como número de serie con su formato, de modo que se ven igual que en Maxinet y se pueden filtrar y restar; todo lo demás se copia como texto, sin interpretarlo, con `value_input_option=RAW` (los folios de Prohire, los teléfonos y los plazos mezclan números y texto). Una fecha inválida como `0000-00-00` se conserva como texto. **`Fecha Facturación` no es una fecha** en Maxinet (trae el número de día de facturación) y se deja tal cual.

**Salvaguardas** (`FORZAR=1` las omite): la corrida se detiene sin escribir si la tabla cambia de ancho o sus columnas no cuadran (Folio, Fecha Registro), si un Folio viene repetido, si la hoja tiene otro encabezado (alguien movió columnas), si Maxinet no trae ningún expediente, o si trae menos del 80% de los que ya estaban en la hoja (con 30 o más). `DRY_RUN=1` descarga y compara sin crear ni escribir nada. La columna `AG` (fuera de los datos) muestra la hora de la última actualización. Las llamadas a Google Sheets reintentan ante la cuota (429), porque el sync del tablero escribe mucho en la misma Base alrededor de las 8:00.

**Datos personales.** La tabla trae nombres, correos y teléfonos de prospectos y de contactos de compras; se copian porque se pidieron como columnas de la hoja. Los logs sólo llevan conteos y las pruebas usan datos ficticios.

**Horario.** Cada hora. La primera corrida del día es la ventana de las 8:30 del Vigilante (hasta 3 reintentos, y entra en el resumen de las 8:45); después el Vigilante dispara el workflow cada hora al :17, de lunes a sábado hasta las 19:00, y avisa si pasan más de 3 horas sin una corrida exitosa. El reloj de GitHub queda de respaldo, cada hora al :45 (a veces llega con horas de retraso, por eso no es el disparo principal). La consulta tarda unos 3 segundos y la corrida completa unos 20; cada corrida reescribe la pestaña completa, así que más corridas no acumulan nada. En el día son unas once corridas del Vigilante (la de las 8:30 y de las 9:17 a las 18:17); el sync del tablero escribe mucho en la misma Base a las 8:00 y 8:10, y la primera corrida horaria ya cae fuera de ese pico.

*Historia del horario:* la hoja nació con corridas a las 8:30, 9:30 y 10:30 en el reloj de GitHub (de las 8:30 a las 10:30 como máximo, por decisión de quien la pidió); el 2-nov-2026 se agregó la ventana de 8:30 del Vigilante, porque el reloj de GitHub llegaba entre las 12:40 y las 16:50, muy fuera de la franja pedida; el 6-nov-2026 se pidió que se actualizara una vez por hora.

## Consecuencias

- La pestaña se crea sola en la primera corrida (por eso el secret `WORKSHEET_EXPEDIENTES_LP` es opcional y sólo acepta el nombre).
- La ventana de 8:30 y el disparo cada hora están en el Vigilante; la guardia de actualización no cubre esta pestaña (cambio aparte).
- Para conservar también los cerrados habría que pedir `Estatus=0` con un rango de fechas y unirlos a la tabla; no se hizo porque la vista pedida es la activa.

## Actualización 2026-12-09: Maxinet agregó "Último Acuerdo - Comentarios"

El 2026-12-08, después de la corrida de las 15:16 (hora CDMX), Maxinet agregó una columna al final de la tabla: **Último Acuerdo - Comentarios** (texto libre; 222 de 354 expedientes la traen). La tabla pasó a 33 celdas (el botón y 32 columnas) y la salvaguarda de ancho detuvo las corridas desde las 16:16 sin escribir nada, como está previsto; la pestaña se quedó con los datos del 2026-12-08 15:17.

Decisión:

1. **Se incorpora la columna** como la 32.ª y última (AF); el rango de datos pasa de `A:AE` a `A:AF`. Se copia como texto, igual que el resto.
2. **El sello `ACTUALIZADO (hora CDMX)` se recorre de AG a AH**, para conservar la columna libre que lo separa de los datos. En la primera corrida con la columna nueva se detecta la pestaña de 31 columnas (encabezado anterior con AF vacía), se acepta como migración, se limpia el sello viejo de `AG1:AG2` y se escribe el nuevo en `AH1:AH2`. Cualquier otro cambio de encabezado sigue deteniendo la corrida.
3. Se revisaron las demás pestañas de la Base LP (primeras 80 filas, columnas A:AZ): ninguna fórmula cita `EXPEDIENTES LP`. Quien lea el sello fuera de la Base debe apuntar a AH1:AH2.
