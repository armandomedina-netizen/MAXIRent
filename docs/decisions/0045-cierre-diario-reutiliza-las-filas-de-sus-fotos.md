# ADR 0045: El cierre diario reutiliza las filas de sus fotos

- Estado: propuesta
- Fecha: 2026-12-31

## Contexto

El cierre diario del Tablero CP guarda una foto por pestaña y por día en la pestaña oculta `_CIERRE_DIARIO`. Las fotos con más de 14 días se vacían, pero cada foto nueva se escribía siempre después de la última fila. A tres filas por día, el 2026-12-31 se llegó a la fila 201 de una hoja de 200 y el cierre falló con `exceeds grid limits`, con 156 filas vacías disponibles.

Las columnas del día sí se crearon. Lo que no se guardó fue la foto, y sin ella la columna no se puede congelar al día siguiente y se queda en ceros.

## Decisión

- Una foto o un identificador nuevo ocupa la primera fila vacía después del encabezado; si no hay, la siguiente al final.
- Si aun así no queda lugar, la pestaña se agranda 100 filas en vez de fallar.

## Consecuencias

- Con 14 días de fotos y tres pestañas, el uso se mantiene cerca de 50 filas.
- El orden de las filas deja de ser cronológico. No afecta: las fotos se buscan por fecha y pestaña.
