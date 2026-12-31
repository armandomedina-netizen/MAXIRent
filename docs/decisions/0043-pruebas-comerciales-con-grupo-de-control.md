# ADR 0043: Pruebas comerciales con grupo de control

Fecha: 2026-12-23

## Contexto

La compuerta (ADR 0042) deja probar dos jugadas: recuperar clientes frecuentes y segunda renta. Una parte de esos clientes vuelve por su cuenta, así que contar cuántos rentaron después de un mensaje atribuiría a la campaña rentas que iban a ocurrir de todos modos.

## Decisión

1. **Sorteo mitad y mitad dentro de cada estrato**, con semilla fija. La misma lista de clientes da siempre los mismos grupos.
2. **La lista se fija el día de inicio** con una huella. Antes es un borrador; después no se rehace, y si alguien la altera no se puede medir.
3. **Exclusiones antes del sorteo**: unidad en renta, reserva próxima, encuesta negativa, lead reciente, contacto inválido o compartido, lista de no contactar y participación en otra prueba.
4. **Se mide a todos los sorteados**, contactados o no, con una sola lectura al cerrar la ventana. El programa se niega a leer antes.
5. **El veredicto exige una mejora útil**, no sólo distinta de cero. Una mejora real pero menor a la mínima útil sale como "no alcanza".
6. **La referencia histórica usa los mismos criterios** en un corte pasado, sin datos posteriores. No puede descontar a quien tenía una unidad ese día, porque la flota no guarda historia.
7. **Las oleadas** suman clientes nuevos sin tocar a los ya sorteados; cada quien se mide desde su propia fecha.
8. **Sin datos de contacto.** La lista sólo lleva número de cliente y vive en `private/`. El módulo no envía mensajes.

## Verificación

El intervalo se comprobó contra un ejemplo publicado (Newcombe, 1998). Aplicado al pasado, donde no hubo campaña, da una falsa alarma en 5 a 6 de cada 100 sorteos, cerca del 5 % esperado.

## Pendiente

- Lista de no contactar de Crédito, SAC y Legal, y confirmación del aviso de privacidad.
- Margen por renta, para fijar la mejora mínima útil con dinero y no por criterio.
