# Lar onboarding

Ten-minute onboarding for a running stack. `./lifeforge.sh lar-onboard` is resumable. Every step checks, explains, and waits for the owner before it fixes anything. Host firewall and Tailscale changes are printed. The wizard does not apply them, does not write `.env`, does not copy secrets, and does not start or stop Compose.

A fresh stack with real keys is the live gate L-S7.1. That run is not part of the static check.

Item 26 owns this wizard and the ten-minute timer. The connect-a-source step calls item 51 at `POST /lar/v1/onboard/source` and does not store credentials. Item 72, the cold-start interview, is wave 12 and is not a step here.

## Command

```bash
./lifeforge.sh lar-onboard
./lifeforge.sh lar-onboard models
```

State is `personal-assistant/lar/onboard.state.json` (gitignored). A completed step is skipped on the next run. Set `LAR_ONBOARD_STATE` to keep that file somewhere else.

`LAR_ONBOARD_DRY_RUN=1` runs every step against `scripts/fixtures/lar-onboard.json`. It does not read `.env`, does not call the running stack, and does not rewrite `budgets.yaml` or `litellm/config.yaml`. Assent comes from each step's `confirm` field. Provider answers come from the fixture's `provider` object, keyed by method and path.

```bash
LAR_ONBOARD_DRY_RUN=1 ./lifeforge.sh lar-onboard
LAR_ONBOARD_CHECK=1 ./scripts/smoke-test.sh
```

`scripts/lar-onboard-check.sh` is the non-interactive check. Smoke-test calls it only when `LAR_ONBOARD_CHECK=1`.

## Steps

Each step posts `lar.onboard.step.completed` after the owner assents and the check passes. The frozen data schema for that event is empty, so `data` is `{}`. The step id is the envelope `subject`. The status enum is the suffix of `idempotency_key` (`onboard.<step>.completed`). The namespace is the envelope `namespace`. Events carry no person text, no model names as prose, and no secret material.

1. **preflight.** Config, security, and `scripts/lar-hw-profile.sh --check`. The DOCKER-USER audit is print-only:

   ```bash
   ./lifeforge.sh firewall-docker
   ```

   `firewall-docker` prints the LF-EDGE rules and refuses `--apply`. The owner reviews that dry-run and applies it on the host.

2. **identity.** Tailnet login and Pocket ID subject are reported as `set` or `not_set`. The values are never printed. When both are set, the wizard calls `POST /lar/v1/identity/link`.

3. **models.** Provider keys are `set` or `not_set`. Ollama must fit the 2 GB cap in `personal-assistant/lar/hardware.json`. The recorded route is `lar-local`. `litellm/config.yaml` is not edited.

4. **tailnet.** Stops when `TS_LAR_AUTHKEY` or `TS_LAR_APP_AUTHKEY` is not set. The wizard never creates a key and never runs `tailscale`. The owner mints the tagged keys in the admin console, writes them into `.env`, and then runs:

   ```bash
   ./lifeforge.sh start-service ts_lar
   ./lifeforge.sh start-service ts_lar_app
   ```

5. **connectors.** Vikunja and ntfy are already bundled in `docs/connectors/catalog.v1.yaml`. The wizard prints their registry decision and these owner commands, and does not start them:

   ```bash
   ./lifeforge.sh start-service vikunja
   ./lifeforge.sh start-service ntfy
   ```

   Connect-a-source then calls the existing item 51 API: `POST /lar/v1/onboard/source`, `POST /lar/v1/onboard/source/<id>/propose` with tier `read` or `propose`, and `GET /lar/v1/onboard/source/<id>`. It does not call the credential store.

6. **budgets.** Asks for the monthly API cap. Subscription limits stay unset until the owner enters them. Dry-run records the answer in the state file and leaves `personal-assistant/lar/budgets.yaml` unchanged.

7. **character.** Three choices: verbosity (`short`, `normal`, `long`), directness (`direct`, `gentle`), and language (`en`, `de`). Each one is proposed as a `standing_decision` through `POST /lar/v1/memory/propose`. The owner still confirms those proposals.

8. **first value.** Asks lar_core for a morning-brief card (`POST /lar/v1/turns`) and for a proposal to create Vikunja task `Try Lar` due tomorrow (`POST /invoke` on `tasks_create`). The wizard polls `GET /proposals/<id>` until the owner confirms it. The timeout is 10 minutes (`LAR_ONBOARD_CONFIRM_TIMEOUT_S`, default 600). The wizard does not confirm the proposal itself. On confirmation it emits `lar.onboard.first_value.reached` as well as the step event. That event's `data` is also `{}`; the status enum is `reached`.

## Live gate

Without `LAR_ONBOARD_DRY_RUN=1`, calls go to `LAR_ONBOARD_CORE_URL`. If that URL is unset, the step parks with `L-S7.1` and the wizard exits 0. A non-interactive shell with no fixture assent also parks on the human gate. Re-run the same command to resume.
