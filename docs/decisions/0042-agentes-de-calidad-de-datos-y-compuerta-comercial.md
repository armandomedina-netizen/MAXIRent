# ADR 0042: Agentes de calidad de datos y compuerta comercial

Fecha: 2026-12-23

## Contexto

Las automatizaciones ya traen a diario leads, clientes, entregas, encuestas, flota, mantenimiento y rentas. La Guardia (ADR 0015) comprueba que lleguen, pero nadie comprueba si sirven para decidir. Un tablero puede estar al día y sugerir una conclusión falsa.

## Decisión

1. **Módulo nuevo y de sólo lectura**, `automations/calidad-datos`. Pide a Google únicamente permiso de lectura y escribe sólo en `private/calidad/`.
2. **Seis agentes deterministas** (auditor, identidad, atribución, escéptico, comercial y compuerta), sin modelo de lenguaje: el resultado se puede repetir, probar y auditar. Es consistente con AGENTS.md, que deja la API de Claude para cuando la empresa la apruebe.
3. **La compuerta decide por jugada, no por promedio.** Cada jugada declara las reglas que exige. Una fuente con calificación alta puede bloquear una jugada si falla justo el dato que ésta necesita.
4. **Las reglas de captura miran los últimos meses.** Varios campos se empezaron a llenar a mitad de 2026; medir toda la historia castigaría un proceso que ya se corrigió.
5. **La atribución busca la renta real** (entrega dentro de la ventana, mismo teléfono o correo) y la compara con el cierre capturado. Sólo entran leads con la ventana completa.
6. **Los modelos interpretan, no califican.** Dos agentes de Claude Code leen el informe y Codex lo contradice con `contrastar.py`, en una carpeta temporal, sin escritura y sólo con agregados. Ninguno cambia el estado de una jugada.
7. **Sin datos personales.** El informe y el encargo a Codex pasan por un control que rechaza teléfonos, correos y RFC. Las cifras de negocio no se versionan.

## Errores que se evitaron al construirlo

La primera versión reprobaba cuatro reglas por culpa de la regla y no del dato: importes guardados como texto, costos exigidos antes de que Maxinet los registrara, ROA exigido a contratos demasiado nuevos y campos recientes medidos contra toda la historia. Cada uno tiene su prueba o su ventana.

## Pendiente (decisiones que no son del módulo)

- Confirmar los mínimos de cada regla con los dueños de cada dato.
- Confirmar si la fecha de retorno de Largo Plazo es fin de contrato o tope de cargo.
- Programarlo a diario. Los logs de GitHub Actions son públicos: hay que decidir antes dónde queda el informe.
- Gasto por campaña: sin él se mide conversión, no retorno de inversión.
