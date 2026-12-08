# Decisiones

1. **El conteo se recalcula desde el tablero de leads.** La API pública de monday no entrega los datos de las gráficas de un tablero de control (solo permite crearlos), así que no se puede leer el gráfico directamente. Se leen los leads y se cuenta por mes.
2. **Tipo de lead configurable.** El gráfico de origen no cuenta todos los leads del tablero, solo los de un tipo. Ese tipo se declara en la configuración (`tipos_incluidos`) y se validó contra los meses que ya estaban en la hoja. Si el equipo de ventas cambia el criterio del gráfico, se cambia la configuración sin tocar el código.
3. **Mes de creación en hora de Ciudad de México.** monday entrega la fecha en UTC; se convierte antes de asignarla al mes para que un lead creado la noche del último día no cuente en el mes siguiente.
4. **Mes en curso y, los primeros 3 días del mes, también el anterior.** Los meses anteriores son un registro histórico: solo se refresca el que acaba de cerrar, para incluir los leads de sus últimos días y los que se calificaron después; `--mes` existe para correcciones puntuales.
5. **La fila se identifica por la fecha de la columna de periodos**, no por una posición fija, de modo que insertar o mover filas en la hoja no rompe la automatización.
6. **Solo se escriben recibidos y calificados.** La columna de cierres y las fórmulas se dejan intactas; si una de las dos celdas tiene fórmula, el script se detiene.
7. **Configuración real fuera de git.** El repositorio es público: los IDs y nombres de monday van en `private/` (local) o en un secret (Actions), y los mensajes de error y el registro no los repiten.
8. **Registro sin cifras en Actions.** El registro de las corridas de GitHub es público; las cifras solo se imprimen en ejecuciones locales.
9. **Detalle copiado a pestañas, no consultado desde el tablero LP.** La vista por ejecutivo necesita cada lead y oportunidad, no solo el total del mes. El Apps Script del tablero no guarda el token de monday: lee dos pestañas que esta automatización reemplaza completas en cada corrida. Así el token sigue solo en los secrets y el tablero no depende de que monday responda al abrirlo.
10. **Las relaciones se copian como ids.** Las columnas que ligan un lead con su oportunidad se escriben como los ids ligados separados por coma, para que el tablero cruce las dos pestañas sin depender del nombre, que puede repetirse.
