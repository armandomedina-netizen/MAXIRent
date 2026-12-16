# ADR 0040: El Query Sync espera un máximo a Maxinet y reintenta

- Estado: aceptada
- Fecha: 2026-12-16

## Contexto

El 2026-12-16 la corrida de las 13:39 (hora CDMX) del Query Sync inició sesión en Maxinet y después quedó 15 minutos sin avance hasta que GitHub la canceló por el límite del job. Las corridas normales duran unos 25 segundos. Las llamadas HTTP del script no tenían tiempo límite, así que una consulta que Maxinet no contesta bloqueaba la corrida y no dejaba ningún error útil en el log. La corrida horaria siguiente salió bien y no se perdieron datos (el Sheet se reemplaza completo cada hora).

## Decisión

- El inicio de sesión y la descarga de Cargo de Reservas usan un límite de 120 s y hasta 3 intentos (esperas de 5 y 10 s) ante `ConnectionError` o `Timeout`. Son consultas de lectura, por lo que repetirlas no duplica nada.
- Es el mismo patrón que ya usa el Sync de flota (ADR 0039).
- Se agregan pruebas al script y el proyecto entra en la matriz del workflow `Pruebas`.

## Consecuencias

- Un corte breve de Maxinet se recupera solo; uno largo falla en unos 6 minutos con un error claro en vez de colgarse 15.
- No cambia la lógica de datos ni lo que se escribe en el Sheet.
