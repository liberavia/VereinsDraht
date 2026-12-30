# Mock-Push-Gateway (Zero-Payload-Inspector)

Lokaler Sygnal-kompatibler Push-Simulator für die Entwicklung ohne echte FCM-/APNs-Schlüssel.

## Datenschutz-Vertrag (Strict Mode)

Im standardmäßig aktiven `STRICT_ZERO_PAYLOAD=true`-Modus lehnt `POST /_matrix/push/v1/notify`
jeden Request mit **HTTP 422** ab, der Klartext-Inhalte oder personenbezogene Daten enthält
(`content`, `body`, `sender_display_name`, `room_name`, `title`, `email`, `facility` usw.).

Akzeptiert werden ausschließlich anonyme Wake-Up-Signale mit:
- `notification.event_id` (opake ID)
- `notification.type` (abstrakter Typ, z. B. `training_reminder`)
- `notification.devices[].app_id` und `notification.devices[].pushkey`
- optional `notification.counts` und opake `notification.room_id`

## Lokaler Start

Via Compose-Stack (`docker-compose.dev.yml`):
```bash
podman compose -f docker-compose.dev.yml up -d mock-push-gateway
```

Web-Inspector: `http://127.0.0.1:5005/`  
JSON-API: `GET http://127.0.0.1:5005/api/events`, `DELETE http://127.0.0.1:5005/api/events`
