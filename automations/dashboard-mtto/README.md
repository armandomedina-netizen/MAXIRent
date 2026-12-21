# Dashboard de Mantenimiento

Tablero para talleres y mantenimiento, análogo al Dashboard Ejecutivo de oficina pero con diseño propio y 100 % responsivo. Decisión y alcance: `docs/decisions/0041-dashboard-de-mantenimiento-para-talleres.md`.

Genera `dist/index.html`, una página autocontenida con dos modos:

- **Panel** (por defecto): rejilla que se adapta de pantalla grande a teléfono, barra de secciones, modo claro/oscuro (sigue al dispositivo y se puede cambiar), botón "Ver tabla" en cada gráfica y tooltips al pasar o tocar.
- **Pantalla**: `index.html?modo=pantalla` (o el botón "Modo pantalla"). Una sección por diapositiva, avance automático (50 s, configurable), puntos de avance, flechas del teclado, `F` para pantalla completa y recarga automática cuando hay una versión nueva publicada. Todo escala con la pantalla, de 1080p a 4K.

**Sólo lectura**: no escribe en Sheets, Maxinet ni Cloudflare, y `dist/` no se versiona.

## Estructura

| Archivo | Qué hace |
|---|---|
| `construir.py` | Lee, calcula, inserta los datos en la plantilla y verifica que sólo cambió el bloque de datos |
| `mtto_dash/metricas.py` | Indicadores (funciones puras, con pruebas) |
| `mtto_dash/insights.py` | Lecturas automáticas ("lo que hay que atender"): reglas simples con los umbrales de la configuración |
| `mtto_dash/fuentes.py` | Lectura de la hoja de órdenes y de Maxinet |
| `mtto_dash/config.py` | Umbrales configurables |
| `template/index.html` | El diseño. Los datos entran entre `// ---------- DATA ----------` y `// ---------- HELPERS ----------` |
| `vendor/` | Chart.js 4.5.1 (MIT) y Montserrat (OFL), incrustados en el HTML para que no dependa de internet |

## Uso

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q
python construir.py            # lee la hoja y Maxinet con las variables de entorno de abajo
python construir.py --ordenes o.json --proyector p.json --serie s.json --hoy 2026-12-21   # sin red
```

Variables: `MAXINET_BASE_URL`, `MAXINET_USER`, `MAXINET_PASS`, `GOOGLE_CREDS_JSON` o `GOOGLE_CREDS_PATH`, `SPREADSHEET_ID_MTTO_TALLER`, `WORKSHEET_MTTO_TALLER` (las mismas de `maxinet-mtto-taller`) y, opcional, `DASH_MTTO_CONFIG_JSON` (ver `config.example.json`). Se necesita sólo permiso de lectura de la hoja.

## Reglas que conviene recordar

- **Actualizar datos no cambia el diseño.** Si cambias `template/index.html` es un cambio de diseño y va en su propio PR; `construir.py` falla si el HTML difiere de la plantilla fuera del bloque de datos.
- **Sin datos personales:** no se usan nombre de cliente, contacto, teléfono ni correo.
- **Días en taller** se calculan con las fechas (la columna `Dias Taller` viene vacía en muchas órdenes cerradas).
- **Costos** sólo desde octubre de 2026; antes de eso están vacíos, no son cero.
- **Reingresos** no se muestran: la columna de Maxinet viene vacía y falta confirmar la definición con mantenimiento.
