# 0039. La Guardia no falla antes del sync matutino y el Sync reintenta sus consultas a Maxinet

Fecha: 2026-12-15

## Contexto

El 11-dic, Maxinet publicó tarde la foto de flota del día. Cuando ya estaba disponible, el Sync la descargó pero
`descargar_vor_cliente` perdió la conexión (`RemoteDisconnected`) y la corrida completa terminó en error; el Vigilante
la relanzó y quedó bien. Esa consulta y el inicio de sesión eran las únicas del Sync que no usaban
`_post_con_reintentos`.

Además, la corrida programada de la Guardia (cron de respaldo 10:45 CDMX) la lanzó GitHub con ~14 h de retraso el 13 y el
14-dic, de madrugada. A esa hora `FLOTA CP` aún no tiene los datos del día (el sync corre ~8:00), de modo que la Guardia
reportó "SIN DATOS" y terminó en rojo aunque nada estaba atrasado.

## Decisión

- `login_maxinet` y `descargar_vor_cliente` usan `_post_con_reintentos` (3 intentos, espera creciente, timeout de 120 s).
  Son consultas de lectura, así que repetirlas no duplica datos. Un error de credenciales no se reintenta.
- La Guardia distingue un nuevo estado `aún no`, que no cuenta como falla: si `FLOTA CP` no trae la fecha esperada y todavía
  no es la hora configurable `GUARDIA_HORA_DATOS_TABLERO` (CDMX, por defecto 08:30), se informa y se deja la comprobación al
  disparo de las 10:30. Pasada esa hora, la ausencia de datos sigue siendo falla.

## Consecuencias

- Una desconexión breve de Maxinet ya no tira el Sync; si Maxinet sigue caído tras tres intentos, falla igual que antes.
- Un cron retrasado de madrugada ya no genera falsos avisos. El riesgo es que un sync matutino realmente fallido se detecte
  hasta la guardia de las 10:30, que es la que siempre ha vigilado eso.
- Pendiente: `maxinet_mtto_ordenes` y el Query Sync (de Nuvia, no se toca) siguen sin reintentos propios.
