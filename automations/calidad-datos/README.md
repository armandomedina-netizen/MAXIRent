# Agentes de calidad de datos

Califican las fuentes comerciales y dicen qué decisiones de mercadotecnia y ventas ya se pueden tomar con ellas. Sólo leen: el permiso que piden a Google no alcanza para escribir.

| Agente | Pregunta | Dónde |
|---|---|---|
| Auditor | ¿El dato está completo, es válido, único, consistente y reciente? | `calidad/reglas.py` |
| Identidad | ¿Es el mismo cliente en todos los sistemas? | `agentes.identidad` |
| Atribución | ¿Qué leads terminaron en una renta, aunque nadie los haya ligado? | `agentes.atribucion` |
| Escéptico | ¿La conclusión que sugiere el tablero aguanta una revisión? | `agentes.esceptico` |
| Comercial | ¿Dónde está la oportunidad? | `agentes.comercial` |
| Compuerta | ¿Esta jugada está LISTA, CON RESERVAS o BLOQUEADA? | `agentes.compuerta` |

Los seis son reglas deterministas: con los mismos datos y la misma fecha dan el mismo resultado y no gastan créditos de IA. La interpretación la hacen dos agentes de Claude Code (`.claude/agents/auditor-datos.md` y `estratega-comercial.md`), y Codex revisa el resultado con `contrastar.py`.

## Uso

```bash
cd automations/calidad-datos
pip install -r requirements-dev.txt
python auditar.py
python contrastar.py --ver
python contrastar.py --modelo gpt-6.2-sol
```

El informe queda en `private/calidad/` (Markdown y JSON). Las variables están en `.env.example`. `contrastar.py --ver` enseña exactamente lo que se enviaría a Codex, sin enviarlo.

## Pruebas con grupo de control

```bash
python experimento.py preparar recuperar_clientes --inicio 2027-01-12 --vetados no_contactar.csv
python experimento.py oleada recuperar_clientes --inicio 2027-02-09 --vetados no_contactar.csv
python experimento.py medir recuperar_clientes
```

También acepta `segunda_renta`. Elige a los clientes, los sortea y guarda en `private/pruebas/` una lista sin nombres ni teléfonos. No envía mensajes. Preparada antes del día de inicio es un borrador; ese día se vuelve a correr y queda fija. Se niega a preparar una jugada bloqueada, a medir antes de tiempo y a leer una lista alterada. Las razones están en el ADR 0043.

`contrastar.py` necesita Codex 0.180.0 o posterior: las versiones anteriores no ofrecen los modelos 6.2.

## Cómo se decide

- La **calificación** de una fuente es el promedio ponderado de sus reglas. Es un termómetro y no autoriza nada.
- Una **jugada** declara en `calidad/config.py` las reglas que `exige` (si una falla, queda bloqueada) y las que le `conviene` cumplir (si una falla, queda con reservas). Una regla que no se pudo evaluar cuenta como incumplida.
- Los mínimos y ventanas son valores iniciales. Se cambian con un JSON en `CALIDAD_CONFIG_JSON` o `--config`, por ejemplo `{"minimos": {"leads_cp.telefono": 0.98}}`.

## Límites

- La atribución une por teléfono o correo. Si un teléfono pertenece a varios clientes se descarta, así que el resultado es un mínimo. Una renta posterior al lead no prueba que el anuncio la causó.
- El informe se niega a escribirse si contiene algo con forma de teléfono, correo o RFC.
- Una pestaña renombrada detiene la corrida en vez de calificar a medias.
