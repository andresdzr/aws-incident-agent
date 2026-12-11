# aws-incident-agent (resumen en español)

[Read in English](README.md)

Agente de IA dirigido por eventos que diagnostica incidencias en AWS Lambda y envía
la causa probable a Telegram unos 80 segundos después de que salte una alarma.

![Mensaje de Telegram con el diagnóstico de un timeout](docs/img/telegram-timeout.png)

## Cómo funciona

1. Una app de demostración (API Gateway + Lambda + DynamoDB) se puede romper a propósito
   con `scripts/break.ps1`. Tres fallos: `timeout`, `iam` (falta un permiso) y
   `throttle` (concurrencia reservada a 0).
2. Las alarmas de CloudWatch (`Errors`, `Duration`, `Throttles`) pasan a `ALARM`.
3. EventBridge envía el cambio de estado a la Lambda `diagnoser`.
4. El agente coge un candado de 5 minutos por función en DynamoDB: las alarmas
   que dispara un mismo fallo se convierten en una sola incidencia.
5. Amazon Nova 2 Lite investiga con cuatro herramientas de solo lectura (logs,
   métricas, configuración y política IAM del rol, con simulación de permisos),
   con un máximo de 5 llamadas y 45 s.
6. Valida el diagnóstico en JSON, lo guarda con las herramientas usadas, latencia,
   tokens y coste, y lo envía a Telegram.

## Resultados

Acierta la categoría en los tres fallos por unos 0,003 $ por diagnóstico, y en el
de permisos confirma la causa simulando la política IAM. La versión sin
herramientas (v1) cuesta 0,001 $ y acierta las mismas categorías, pero aprovecha
menos pistas. Siempre llega un solo mensaje por incidencia.

## Decisiones clave

- Todo serverless y de pago por uso, con un presupuesto de 3 $/mes y cuatro alertas.
- Reintento propio de Lambda y cola de mensajes fallidos (SQS) para los errores.
- IAM de mínimo privilegio: un permiso por cada llamada que hace el agente, que es
  de solo lectura y solo consulta recursos `incident-agent-*`.
- Despliegue desde GitHub Actions con OIDC, sin claves de larga duración.

Los detalles de arquitectura, cómo desplegarlo y los siguientes pasos están en el
[README en inglés](README.md).
