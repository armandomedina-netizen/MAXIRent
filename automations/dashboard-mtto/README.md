# Dashboard de Mantenimiento

Tablero para talleres y mantenimiento, análogo al Dashboard Ejecutivo de oficina pero con diseño propio y 100 % responsivo. Decisión y alcance: `docs/decisions/0041-dashboard-de-mantenimiento-para-talleres.md`.

Genera `dist/index.html`, una página autocontenida con dos modos:

- **Panel** (por defecto): rejilla que se adapta de pantalla grande a teléfono, barra de secciones, modo claro/oscuro (sigue al dispositivo y se puede cambiar), botón "Ver tabla" en cada gráfica y tooltips al pasar o tocar.
- **Pantalla**: `index.html?modo=pantalla` (o el botón "Modo pantalla"). Una sección por diapositiva, avance automático (50 s por defecto), puntos de avance, flechas del teclado, `F` para pantalla completa y recarga automática cuando hay una versión nueva publicada. Todo escala con la pantalla, de 1080p a 4K.
  - `?seg=30` cambia la duración de cada diapositiva (de 5 a 600 segundos) sin tocar la configuración.
  - El botón **Pausar** (o la barra Espaciadora) detiene la rotación y **Reanudar** la sigue.
  - Para que la liga sin parámetros abra ya rotando, poner `"modo_inicial": "pantalla"` en `DASH_MTTO_CONFIG_JSON`. `?modo=panel` siempre abre el panel.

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

## Publicación y actualización automática

Workflow `.github/workflows/dashboard-mtto.yml`: corre las pruebas, construye con los datos de Maxinet y de la hoja, compara el sello de versión con el que está en línea y publica en Cloudflare sólo si cambió. Se dispara desde el Vigilante cada hora al :20 (08:50-19:00; el sync de órdenes corre al :07), con el cron de GitHub como respaldo, y a mano desde la pestaña Actions.

Una sola vez:
1. Cloudflare: token de **cuenta** con el único permiso *Workers Scripts · Edit*.
2. GitHub, Settings → Secrets and variables → Actions → **Secrets**: `CLOUDFLARE_API_TOKEN_MTTO` y `CLOUDFLARE_ACCOUNT_ID` (más los de Maxinet y Google que ya usan las demás automatizaciones).
3. Primer despliegue: lanzar el workflow a mano. La liga queda en `https://maxirent-dashboard-mtto.lp-claude.workers.dev/`.
4. GitHub → **Variables**: `DASH_MTTO_URL` con esa liga (sirve para saber si hay versión nueva) y, opcional, `DASH_MTTO_CONFIG_JSON` (ver `config.example.json`).
5. Vigilante (Apps Script): pegar la sección `DASH_MTTO` y ejecutar `crearDisparadores`. El código vive fuera del repo porque lleva el correo del equipo.

## Reglas que conviene recordar

- **Actualizar datos no cambia el diseño.** Si cambias `template/index.html` es un cambio de diseño y va en su propio PR; `construir.py` falla si el HTML difiere de la plantilla fuera del bloque de datos.
- **Sin datos personales:** no se usan nombre de cliente, contacto, teléfono ni correo.
- **Días en taller** son los de la columna `Dias Taller` de Maxinet (`0.5` = menos de un día, cuenta como "mismo día"); sólo si falta se calculan con las fechas.
- **Costos** sólo desde octubre de 2026; antes de eso están vacíos, no son cero.
- **Reingresos** no se muestran: la columna de Maxinet viene vacía y falta confirmar la definición con mantenimiento.
