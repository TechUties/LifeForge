# Telegram or mail → task

## Webhook stub (works without Telegram tokens)

1. Import `n8n-workflows/personal-os/ingress-webhook-to-task.json` into n8n.
2. Activate the workflow.
3. Simulate:

```bash
curl -sk -X POST "https://n8n.tu.lan/webhook/personal-os-ingress" \
  -H "Content-Type: application/json" \
  -d '{"title":"Buy milk","body":"From webhook stub"}'
```

The flow creates a Vikunja task when `VIKUNJA_*` credentials are available to n8n (HTTP Request node / env), or records the payload for dry-run.

## Telegram (manual)

1. Create a Telegram bot token; store it only in n8n credentials (not in git).
2. Replace the Webhook trigger with Telegram Trigger in a copy of the seed workflow.
3. Map message text → task title; call Vikunja `PUT /api/v1/projects/{id}/tasks`.

## Mail (manual)

1. Add IMAP credentials in n8n.
2. On new mail, extract subject → Vikunja task title; optional ntfy notify on create.
