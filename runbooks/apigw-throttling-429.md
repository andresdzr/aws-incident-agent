# API Gateway throttling (HTTP 429)

Category: throttling. Service: Amazon API Gateway.

## Symptoms
- Clients receive HTTP 429 `Too Many Requests` (`{"message":"Too Many Requests"}`).
- API Gateway `4xx` metric rises, but Lambda `Throttles` stays at 0 and the function logs show no errors.
- Different from Lambda throttling behind an HTTP API, which returns 503.

## How to confirm
- `aws apigatewayv2 get-stage --api-id <id> --stage-name '$default'`: check `DefaultRouteSettings.ThrottlingBurstLimit` and `ThrottlingRateLimit`, and per-route `RouteSettings`.
- Compare the request rate (`Count` metric) with those limits.
- Account-level API Gateway limit is 10,000 requests per second per region by default.

## Common causes
- Stage or route throttling limits set too low.
- A client or bot sending a burst of requests.

## Fix
- Raise the stage or route throttling limits in Terraform if the traffic is legitimate.
- Make clients retry with exponential backoff and jitter.
- Block or rate-limit abusive clients (WAF on REST APIs, or a CDN in front).

## How to verify
- `4xx` returns to normal and clients get HTTP 200.