# Sygnal Push Gateway (Produktion)

Für den Produktivbetrieb stellt VereinsDraht eine vorkonfigurierte [Sygnal](https://github.com/element-hq/sygnal)-Vorlage in [`sygnal.yaml.example`](./sygnal.yaml.example) bereit.

## Zero-Payload-Prinzip

1. Das **Companion-Backend** (oder **Continuwuity**) sendet bei neuen Ereignissen ausschließlich `{pushkey, event_id, type}` an `POST /_matrix/push/v1/notify` des Sygnal-Gateways.
2. **Sygnal** leitet das inhaltsleere Wake-Up-Signal an FCM (Android) bzw. APNs (iOS) weiter.
3. Die **VereinsDraht-App** wacht auf, ruft das eigentliche Event per TLS-gesicherter Bearer-Session direkt vom Vereinsserver ab (`GET /api/v1/push/events/{event_id}`) und zeigt erst **lokal** eine Benachrichtigung (inkl. `[Ja]` / `[Nein]`-Aktionen) an.

## Einrichtung

1. Vorlage kopieren:
   ```bash
   cp infra/sygnal/sygnal.yaml.example infra/sygnal/sygnal.yaml
   ```
2. Eigene FCM-Service-Account-JSON bzw. APNs-`.p8`-Schlüssel außerhalb des Git-Repositories ablegen und read-only nach `/secrets/` in den Sygnal-Container mounten.
3. In `.env` setzen:
   ```dotenv
   PUSH_GATEWAY_URL=http://sygnal:5000/_matrix/push/v1/notify
   ```
4. Für lokale Entwicklung ohne FCM/APNs nutzt `docker-compose.dev.yml` automatisch das eingebaute `sim/mock-push-gateway/` (`http://127.0.0.1:5005/`).
