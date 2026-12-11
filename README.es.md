# aws-incident-agent (resumen en español)

[Read in English](README.md)

Agente de IA dirigido por eventos que diagnostica incidencias en AWS Lambda y envía
la causa probable a Telegram unos 80 segundos después de que salte una alarma.

![Mensaje de Telegram con el diagnóstico de un timeout](docs/img/telegram-timeout.png)

## Cómo funciona

1. Una app de demostración (API Gateway + Lambda + DynamoDB) se puede romper a propósito
   con `scripts/break.ps1`. Hoy inyecta un timeout.
2. Las alarmas de CloudWatch (`Errors`, `Duration`, `Throttles`) pasan a `ALARM`.
3. EventBridge envía el cambio de estado a la Lambda `diagnoser`.
4. El agente coge un candado de 5 minutos por función en DynamoDB: las dos alarmas
   que dispara un mismo timeout se convierten en una sola incidencia.
5. Recoge evidencias de los últimos 15 minutos: logs filtrados y deduplicados,
   métricas por minuto y la configuración de la función.
6. Pide a Amazon Nova 2 Lite (API Converse de Bedrock) un diagnóstico en JSON, lo
   valida, lo guarda con latencia, tokens y coste, y lo envía a Telegram.

## Resultados

En la primera prueba de punta a punta: diagnóstico en 1,8 s, 635 + 287 tokens,
unos 0,001 $ por diagnóstico y un solo mensaje para las dos alarmas.

## Decisiones clave

- Todo serverless y de pago por uso, con un presupuesto de 3 $/mes y cuatro alertas.
- Reintento propio de Lambda y cola de mensajes fallidos (SQS) para los errores.
- IAM de mínimo privilegio: un permiso por cada llamada que hace el agente.
- Despliegue desde GitHub Actions con OIDC, sin claves de larga duración.

Los detalles de arquitectura, cómo desplegarlo y los siguientes pasos están en el
[README en inglés](README.md).
