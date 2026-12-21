# ADR 0041: Dashboard de Mantenimiento para talleres

Fecha: 2026-12-21

## Contexto

Las pantallas de oficina muestran el Dashboard Ejecutivo, una página HTML que genera cada mañana una tarea de Claude Cowork a partir de una hoja que Nuvia captura a mano y publica en Cloudflare Workers. Las diapositivas de mantenimiento de ese dashboard (reingresos a taller y % de vencimiento) salen de esa hoja manual, no de las automatizaciones que ya bajan los datos de Maxinet. Los talleres no tienen una pantalla propia.

Ya existen tres fuentes automatizadas de taller: las órdenes de mantenimiento por ingreso a taller (ADR 0025, año completo, se actualiza cada hora), el proyector de mantenimientos (ADR 0030) y la serie histórica de % de vencimiento que publica Maxinet.

## Decisión

1. **Un dashboard nuevo e independiente, hecho desde cero**, en `automations/dashboard-mtto`: `construir.py` lee, calcula y genera un `index.html` autocontenido (Chart.js 4.5.1 y la tipografía Montserrat incluidos, sin CDN ni fuentes externas). No toca el Dashboard Ejecutivo de oficina, que sigue pendiente de que Nuvia actualice su hoja o su diseño.
2. **Sólo lectura.** El generador no escribe en Sheets, Maxinet, monday ni Cloudflare. Publicar es un paso aparte que requiere autorización.
3. **Una sola versión de la verdad.** Las órdenes se leen del archivo que ya mantiene `maxinet-mtto-taller`; el proyector y la serie de vencimiento, directo de los mismos endpoints de Maxinet que ya usan las otras automatizaciones.
4. **El diseño y los datos están separados y se comprueba.** Los datos entran únicamente entre las marcas `// ---------- DATA ----------` y `// ---------- HELPERS ----------`. En cada construcción `verificar_solo_datos` falla si algo fuera de ese bloque (y del sello de versión) difiere de la plantilla. Esto resuelve el riesgo del Dashboard Ejecutivo, cuya plantilla de respaldo quedó atrás del diseño publicado.
5. **Sin datos personales.** Del reporte de órdenes sólo se usan placa, grupo, taller, ciudad, estatus, tipo, fechas y costo. Nombre de cliente, contacto, teléfono y correo no se leen en la lógica ni salen en el HTML (hay una prueba que lo verifica).
6. **Los días en taller se calculan con fechas**, no con la columna `Dias Taller`, que viene vacía en más de la mitad de las órdenes cerradas. Fechas fuera de 2025-2027 o anteriores al ingreso se ignoran (Maxinet trae fechas como 2060).
7. **Umbrales configurables, ninguno es un SLA:** antigüedad de alerta (30 días), meta de % de vencimiento (4 %), mes desde el que hay costos (octubre de 2026), ventana de las vistas recientes y duración de cada diapositiva. Se cambian con `DASH_MTTO_CONFIG_JSON` sin tocar el código.
8. **Un solo diseño, dos modos.** La misma página sirve como **panel** (por defecto: rejilla responsiva con barra de secciones, modo claro u oscuro según el dispositivo, tablas que se vuelven tarjetas en el teléfono) y como **pantalla** (`?modo=pantalla` o el botón: una sección por diapositiva, avance automático, 4K incluido porque todo escala con la pantalla, recarga sola al publicarse una versión nueva).
9. **Siete secciones:** Hoy (seis indicadores con minigráficas, lecturas automáticas y semáforo de mantenimiento); Flujo de órdenes (ingresos por tipo de servicio, tipo de ticket contra el mismo tramo del mes anterior, % correctivo, mapa de calor por día de la semana); Tiempo en taller (distribución, promedio y mediana, % resueltas el mismo día); Órdenes abiertas (estatus, antigüedad, las más antiguas); Talleres y lugares; Mantenimiento preventivo (% de vencimiento contra la meta, demanda de las próximas semanas, vencidas por grupo, unidades más vencidas); Costos.
10. **Las "lecturas automáticas" son reglas deterministas**, no un modelo: cada una cita el número, la comparación y el umbral configurado que usó (`mtto_dash/insights.py`, con pruebas). Sólo señalan; no recomiendan acciones sobre unidades o personas.
11. **Accesibilidad como regla del diseño:** paleta categórica validada con el script de la skill `dataviz` en claro y oscuro (los pares con contraste bajo llevan etiqueta directa o tabla), cada gráfica tiene su botón "Ver tabla", el color nunca es el único canal (los estados llevan ícono y texto), se respeta `prefers-reduced-motion` y el semáforo usa colores de estado reservados.

## Pendiente (decisiones que no son mías)

- **Reingresos a taller.** La columna `Fecha Reingreso` de Maxinet viene vacía y la definición del dashboard de oficina (unas 50 al mes) no se pudo reproducir con las reglas probadas (misma placa dentro de 7, 15 o 30 días, no planeado, correctivo). No se muestra hasta que el área de mantenimiento confirme la definición.
- **Publicación.** Dónde se aloja y con qué ritmo se actualiza (Cloudflare Workers como el de oficina, o la opción que se decida) y quién puede ver el enlace.

## Verificación

- 44 pruebas con órdenes sintéticas, incluidas las de integridad del diseño, las de los indicadores nuevos (histograma, mapa de calor, demanda, lecturas) y la de que un texto con `</script>` no rompe la página.
- Corrida con datos reales del 2026-12-21 (7,950 órdenes y 777 placas del proyector) revisada en pantalla en 3840x2160 y 1920x1080 (modo pantalla), 1440x900 (panel), 768x1024 y 390x844, en oscuro y claro, sin errores de consola ni desbordes horizontales. El % de vencimiento calculado con la foto en vivo (47 de 777 = 6.05 %) coincide con el último corte que publica Maxinet.
- Al revisar el modo pantalla apareció un error de Chart.js (`this._fn is not a function`) al recrear gráficas con degradado; se corrigió desactivando la animación de colores. No se ha probado en una pantalla física de la oficina ni en un teléfono real (sólo con el visor de emulación).
- Una prueba encontró que "Hojalatería y Pintura Local" caía en "Otros" por una raíz mal escrita; se corrigió antes de integrar.

## Consecuencias

- Los costos sólo existen desde octubre de 2026: antes de esa fecha la diapositiva de costos no tiene datos y no se inventan.
- El % de vencimiento de los últimos días puede cambiar: Maxinet a veces publica un valor provisional y lo corrige después (lo documenta el código de `maxinet-sync`, que contrasta los últimos 10 días).
- Si Maxinet cambia el reporte de órdenes y falta una columna que el dashboard usa, la construcción se detiene con el nombre de la columna en vez de mostrar números inventados.
