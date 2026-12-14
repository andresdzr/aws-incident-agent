# aws-incident-agent (resumen en español)

[Read in English](README.md)

Agente de IA dirigido por eventos que diagnostica incidencias en AWS Lambda y envía
la causa probable a Telegram unos 80 segundos después de que salte una alarma.

**Demo en directo:** rómpelo tú mismo en
[andres-diaz.com/projects/incident-agent](https://andres-diaz.com/projects/incident-agent).

![Mensaje de Telegram con el diagnóstico de un timeout](docs/img/telegram-timeout.png)

## Cómo funciona

1. Una app de demostración (API Gateway + Lambda + DynamoDB) se puede romper a propósito
   con `scripts/break.ps1`. Tres fallos: `timeout`, `iam` (falta un permiso) y
   `throttle` (concurrencia reservada a 0).
2. Las alarmas de CloudWatch (`Errors`, `Duration`, `Throttles`) pasan a `ALARM`.
3. EventBridge envía el cambio de estado a la Lambda `diagnoser`.
4. El agente coge un candado de 5 minutos por función en DynamoDB: las alarmas
   que dispara un mismo fallo se convierten en una sola incidencia.
5. Amazon Nova 2 Lite investiga con cinco herramientas de solo lectura (logs,
   métricas, configuración, política IAM del rol con simulación de permisos y una
   búsqueda semántica en los runbooks del equipo, en S3 Vectors), con un máximo de
   6 llamadas y 45 s. El diagnóstico cita el runbook en el que se basa.
6. Valida el diagnóstico en JSON, lo guarda con las herramientas usadas, latencia,
   tokens y coste, y lo envía a Telegram.

## Demo pública

La web llama a un API público aparte que rompe la app de demostración de verdad y
consulta el estado hasta que hay diagnóstico. Una sola demo a la vez (candado de 13
minutos en DynamoDB; un segundo visitante sigue la demo en curso), 10 demos al día,
CORS solo para el dominio del portfolio y límite de peticiones en el API. Antes de
romper nada, programa con EventBridge Scheduler el arreglo a los 4 minutos, así que
la demo se cura sola aunque se cierre la página.

## Resultados

Con los runbooks (RAG en S3 Vectors) acierta la categoría y cita el runbook correcto
en los tres fallos, por 0,003-0,005 $ por diagnóstico. En throttle pasó de
recomendar "subir la concurrencia" a la solución correcta
(`delete-function-concurrency`). En timeout aún no confirma la causa en los logs.
Siempre llega un solo mensaje por incidencia. Desde la fase 7 los diagnósticos se
escriben en inglés, y el agente solo mira los últimos 10 minutos para que una demo
anterior no contamine la siguiente.

## Decisiones clave

- Todo serverless y de pago por uso, con un presupuesto de 3 $/mes y cuatro alertas.
- Reintento propio de Lambda y cola de mensajes fallidos (SQS) para los errores.
- IAM de mínimo privilegio: un permiso por cada llamada que hace el agente, que es
  de solo lectura y solo consulta recursos `incident-agent-*`.
- Despliegue desde GitHub Actions con OIDC, sin claves de larga duración.

Los detalles de arquitectura, cómo desplegarlo y los siguientes pasos están en el
[README en inglés](README.md).
