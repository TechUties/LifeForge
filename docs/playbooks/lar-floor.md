# Lar floor (S9.1)

The repo now contains the floor units, `freeze.sh`, and the digest-lock tooling. Nothing in this change installed them. No unit was enabled, no file was written under `/etc`, auditd was not loaded, signing keys were not generated, and the running Qdrant was not moved.

`compose/lar/s9.yml` is the Qdrant-outside-compose override. It is inactive for `./lifeforge.sh` until you set `LAR_QDRANT_OUTSIDE=1` after the snapshot move below. Until then, `lifeforge.sh` keeps profile `legacy-qdrant` enabled and appends `compose/lar/s9-holdback.yml` so a CLI `--profile` cannot drop Qdrant. `QDRANT_URI` stays `http://qdrant:6333`. `scripts/lar-compose-env.sh` is contract-locked and does not apply this holdback.

A `docker compose` that only sources `scripts/lar-compose-env.sh` does not see that holdback. Source the helper first, then export. The holdback file is what keeps Qdrant present when the command also passes `--profile`, because Compose 2.40 drops `COMPOSE_PROFILES` in that case:

```bash
source scripts/lar-compose-env.sh
export COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}legacy-qdrant"
export LAR_QDRANT_URI=http://qdrant:6333
export COMPOSE_FILE="${COMPOSE_FILE}:${PWD}/compose/lar/s9-holdback.yml"
```

## Human install (do this at the console; the merge does not)

1. Install the static `qdrant` binary whose build matches the pinned image digest on service `qdrant` in `docker-compose.yml` (`sha256:9bfc89f9914fc14876a88c05270685921a55b8877b254a98bcc1cc2f0a424cd2`). Place it at `/usr/local/bin/qdrant`.
2. Create users and directories:

```bash
sudo useradd --system --home /var/lib/qdrant --shell /usr/sbin/nologin qdrant
sudo useradd --system --home /var/lib/lar-qdrant --shell /usr/sbin/nologin lar-qdrant
sudo mkdir -p /var/log/lar-floor /var/lib/lar-floor /usr/local/libexec/lar-floor /etc/qdrant /etc/lar-qdrant /etc/lar
sudo touch /var/log/lar-floor/alerts.jsonl
sudo chattr +a /var/log/lar-floor/alerts.jsonl
```

3. Copy the repo files into place (still does not enable them). The unit files call `/usr/local/libexec/lar-floor/*` and `/usr/local/bin/qdrant` through `/bin/bash` or `/bin/sh -c exec`, so `systemd-analyze verify` can pass before those files exist on the host:

```bash
sudo cp host/floor/libexec/digest-check.sh host/floor/libexec/freeze.sh host/floor/libexec/lar0-up.sh host/floor/libexec/alert_append.py /usr/local/libexec/lar-floor/
sudo cp host/floor/systemd/*.service host/floor/systemd/*.timer /etc/systemd/system/
sudo mkdir -p /etc/systemd/system/auditd.service.d
sudo cp host/floor/systemd/auditd.service.d/50-lar-floor.conf /etc/systemd/system/auditd.service.d/
sudo chmod 755 /usr/local/libexec/lar-floor/*.sh /usr/local/libexec/lar-floor/lar0-up.sh
```

4. Put API keys only in `/etc/qdrant/env` and `/etc/lar-qdrant/env` (`QDRANT__SERVICE__API_KEY=...`, mode `0600`). Open WebUI's key must not be the Lar key. Do not commit either file.
5. Install `minisign`. Generate the floor key offline. Copy only the public key to `/etc/lar/recovery.pub`. The secret key stays offline.
6. Generate and sign the lock, then copy it to the recovery path you mount read-only later:

```bash
scripts/lar-digests-lock.sh --discover --out /tmp/digests.lock
scripts/lar-floor-sign.sh --key /path/to/offline.key /tmp/digests.lock
sudo cp /tmp/digests.lock /tmp/digests.lock.minisig /srv/lar-recovery/
```

7. Allow the containers to reach host Qdrant only from the compose bridge, on `lar0`:

```bash
sudo ufw allow in on lar0 from 172.20.0.0/16 to 10.255.0.1 port 6333,6343 proto tcp
```

8. Reload and enable, after you have read the units:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now lar-floor-lar0.service qdrant.service lar-qdrant.service
sudo systemctl enable --now lar-floor-digest.timer
```

`lar-floor-freeze.service` stays disabled. Start it only from the console when you intend to freeze. Un-freeze is not this slice: `freeze.sh unfreeze` refuses. The full state machine is S9.2, and leaving `FROZEN` stays a human at the local console.

## Weekly update

Cron already calls `scripts/weekly-stack-update.sh`. With no arguments that script stages (`# lar-stage-flow: v1`). `./lifeforge.sh update` does the same thing: it pulls and builds into `lifeforge-staged/<service>:<date>`, writes `/var/lib/lifeforge/staged/digests.lock.candidate` and `READY.json`, and does not recreate containers.

At the local console (`/dev/tty1`–`/dev/tty6` or a serial console, not SSH):

```bash
./lifeforge.sh update promote --key /path/to/offline.key
```

Promote signs the union of the current lock and the candidate, applies pulled pins, retags, and runs `docker compose up -d --no-deps` for each staged service after a preflight and a health check. It does not stop the project as a group. The next promote of the same candidate drops the retired lines.

`./lifeforge.sh update --apply-now` is the same console path and also refuses SSH. `./lifeforge.sh update-rollback` promotes the previous signed lock. It does not restore a compose-file backup and it does not rebuild.

`./lifeforge.sh start` and `start-service` run `digest-check.sh --preflight` first. An image id missing from the signed lock is not started. Until you have signed a lock, start refuses. That is the hold until step 6 above.

## Move Qdrant off compose

Do this only after the host units are running and you have a snapshot you can restore.

1. Snapshot each collection from the compose Qdrant (`POST /collections/<name>/snapshots`).
2. Restore those snapshots onto `10.255.0.1:6333` (Open WebUI) or `10.255.0.1:6343` (Lar collections `lar_memory__<ns>`).
3. Export `LAR_QDRANT_OUTSIDE=1` for `lifeforge.sh`, and set `LAR_QDRANT_URI=http://lar-qdrant-host:6333` plus `QDRANT_API_KEY` for Open WebUI. `lar_core`, when it exists, uses `http://lar-qdrant-host:6343` with the other key.
4. Recreate Open WebUI only after preflight: `docker compose up -d --no-deps open-webui`.

`./lifeforge.sh start` still names `qdrant` because that list is outside the S9 region. After the flag is on, `./lifeforge.sh start-service qdrant` is refused. If a full start brings the compose container back, stop that container at the console. The host units keep running.

Rollback: unset `LAR_QDRANT_OUTSIDE`, export the holdback variables above, restore the volume snapshot into `qdrant_data`, and start the compose service with `--profile legacy-qdrant`.

While the floor is `FROZEN`, host Qdrant keeps running and the deny-all rules leave it reachable on loopback only.

## Supply chain

`scripts/lar-supply-chain.sh` writes SPDX JSON under `docs/lar/sbom/` and fails a critical finding that has a fix unless `host/floor/supply-chain/waivers.txt` lists it with a future expiry. `scripts/lar-digest-bump.sh` prints a draft bump and does not edit the signed lock. Re-sign at the console after you accept a bump.

`mcp_fetch`, `mcp_playwright`, and the other `mcp-tools` images are locked by image id when they are built (local lines). Their Dockerfiles still say `@latest`. Editing those Dockerfiles is outside this slice (S8 owns `mcp-tools/fetch` and `mcp-tools/playwright`).

## Deferred verification (L-S9)

These are post-run human checks. They are not merge failures.

- `systemd-analyze verify` was run on the unit files in the repo. Enabling them, `daemon-reload`, and a boot before `docker.service` are still to do.
- `auditd` was not installed and the rules file is not this slice (S9.2). The drop-in `auditd.service.d/50-lar-floor.conf` is only copied by the steps above.
- The minisign secret was not generated here. Confirm `minisign -Vm /srv/lar-recovery/digests.lock -p /etc/lar/recovery.pub` on the host after step 6.
- Qdrant data is still in the compose volume. Confirm `ss -ltnp` shows `10.255.0.1:6333` and `:6343` only after you start the host units, then run the snapshot move.
- UFW on `lar0` is not applied. After the allow rule, a container should reach `10.255.0.1:6333` and a host process off `lar0` should not.
- First live `./lifeforge.sh update` should leave containers up and write `READY.json`. Promote once from the console and confirm the floor does not freeze on the new image ids.
