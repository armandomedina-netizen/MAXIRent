# ADR 0040: Fichas preliminares en monday, tablero DEV aislado y permisos por rol

Fecha: 2026-12-17

## Contexto

La ficha preliminar de renta vive fuera de monday (formulario en Cloudflare Pages, receptor en Apps Script, hoja de control y Drive de cada ejecutivo). monday no se entera de cuándo se genera, se firma o se completa una ficha. El flujo es exclusivo del área comercial y de nuevos negocios, y se quiere que ese equipo participe en cada paso desde monday y que desde ahí se comunique con otras áreas (validación, logística, KAM, facturación).

El CRM productivo ya relaciona las oportunidades con solicitudes legales, de entrega y de cobro, y refleja los documentos del expediente. Eso permite enlazar la ficha por folio más adelante, pero no se debe tocar mientras el desarrollo no esté completo.

## Decisión

1. **El formulario del cliente no cambia de lugar.** El cliente no tiene cuenta y monday no ofrece firma ni enlace de un solo uso. monday pasa a ser el registro y el orquestador del flujo.
2. **Todo el desarrollo vive en el workspace `Desarrollo de Software`**, aislado del CRM productivo. El tablero se llama `FICHA_Fichas_DEV`, es privado y su descripción declara que no es productivo. No se conecta con tableros ni automatizaciones operativas.
3. **Un elemento por ficha.** Columnas: Estado (Pendiente de firma, Firmada, Documentos recibidos, En validación, Aprobada, Observada, Vencida, Eliminada), Tipo (Nueva, Renovación), Persona (Física, Moral), Cliente, Ejecutivo, fechas de generación, vencimiento del enlace, firma y documentos, enlaces a la carpeta y al PDF firmado en Drive, y marca de cliente en catálogo. Grupos: Activas, Cerradas y Eliminadas.
4. **Los documentos del cliente se quedan en Drive.** monday guarda enlaces y estados, no los archivos, porque son datos personales.
5. **Puente:** el receptor de Apps Script llamará a la API de monday con el token de un usuario de servicio guardado en las propiedades del script, nunca en el repositorio. Los identificadores del tablero y de las columnas también van en propiedades del script, para poder repuntarlos al promover. n8n y monday code quedan como alternativa si crece la lógica.
6. **Permisos por rol** sobre un equipo de acceso «Comercial y Nuevos Negocios»:
   - Ejecutivo y KAM: ven y editan solo sus fichas (filtro por la columna Ejecutivo).
   - Coordinación comercial: ve todo el equipo y puede reasignar.
   - Validaciones y Riesgos: edita el estado de los documentos, no la información comercial.
   - Administración: estructura y automatizaciones.
7. **Promoción a producción:** se duplica el tablero sin elementos hacia el workspace productivo y el DEV queda como banco de pruebas. No se mueve el tablero con datos de prueba. Es una decisión aparte que requiere autorización explícita.

## Fases

1. Tablero DEV y espejo de eventos desde Apps Script.
2. Automatizaciones y avisos (firma, documentos observados, recordatorios). Los plazos y la frecuencia son configurables, sin tiempos fijos en el código.
3. Relación con Oportunidades y Cuentas del CRM por folio, con autorización explícita.
4. Dashboard y agentes por MCP.

## Consecuencias

- Hay usuarios del equipo comercial sin cuenta en monday. Darlos de alta se hace en la administración de la cuenta y depende de los asientos disponibles; no se hace con la Platform MCP.
- La renovación de la cuenta (25 de diciembre) y el estado del producto Work Management condicionan las automatizaciones. El diseño no usa columnas de IA.
- Las subtareas por documento y las automatizaciones quedan para la siguiente fase, tras validar el tablero.
