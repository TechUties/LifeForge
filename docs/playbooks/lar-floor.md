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

`lar-floor-freeze.service` stays disabled. Start it only from the console when you intend to freeze. `freeze.sh unfreeze` still refuses. `lar-floor unfreeze` refuses SSH and a non-console session. On a local TTY it only records `RECOVERING` after the 6-word code and a reason. It does not open UFW, delete the `DOCKER-USER` drop, or start a container.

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

## Air-gapped recovery (S9.4)

The repo now contains `host/floor/recovery/lar-recover.sh`, the button unit, the offline volume builder, and `host/libexec/lar-keybundle`. Nothing in this change created the recovery volume, installed a unit, loaded a udev rule, generated a signing key, installed `age`, or wrote `/etc/lar/keybundle-recipient.pub`. No stack was restarted. Un-freeze was not run. Data was not restored.

`lar-recover.sh` is the console tool for a second disk labelled `LARRECOVERY`, mounted read-only at `/srv/lar-recovery` (`ro,nodev,nosuid`). It has exactly three actions, and each one is a human at the machine:

| Action | What the human gets | What it does not do |
|---|---|---|
| `freeze` | The same freeze as `host/floor/libexec/freeze.sh` | It does not leave `FROZEN` |
| `rotate` | Decrypts `secrets/next.env.age` with an offline age identity typed at the console, replaces `.env` as a whole file, logs the set number from `secrets/SET` | It does not parse `.env` |
| `restore-images` | Checks the signed lock, `docker load`s each `images/<service>.tar`, checks the image id, retags | It does not start a container |

There is no fourth action. A hardware button, once you wire it, starts `lar-recover-freeze.service`, which runs freeze only.

### Paper runbook

Do this at the local console (`/dev/tty1`–`/dev/tty6` or the hypervisor serial console `/dev/ttyS*`). The script refuses SSH. Compare the public key on the machine with the copy you wrote down before you trust the volume:

```bash
sed -n '1,2p' /etc/lar/recovery.pub
```

Write the key id from the first line onto paper. This change did not generate that key. Until the public file is the one you generated offline, do not treat a signature as yours.

Refresh the disk only by attaching it read-write to a trusted machine, never from this VM:

```bash
scripts/lar-recovery-volume-build.sh \
  --dest /path/on/the/trusted/machine/LARRECOVERY \
  --lock /path/to/signed/digests.lock \
  --age /path/to/secrets/next.env.age \
  --set 1 \
  --images /path/to/docker-save-tars \
  --key /path/to/offline.minisign.key
```

`--set` is a single integer written to `secrets/SET`. `rotate` logs that integer. It is not read from `.env`. Name each archive `images/<service>.tar` to match the service name on its lock line. If you omit `--key`, the tree is staged and signatures are not created.

On this VM, after the disk is mounted read-only:

```bash
/srv/lar-recovery/lar-recover.sh freeze
/srv/lar-recovery/lar-recover.sh rotate
/srv/lar-recovery/lar-recover.sh restore-images
```

`rotate` asks for one line, the `AGE-SECRET-KEY-1…` identity, and does not echo it. The identity is shredded afterwards. The new `.env` is the decrypted file unchanged.

`restore-images` does not bring services up. After it, a data restore is a separate human step with S8's `host/libexec/lar-restore`. That program is not floor code, it is not in this slice, and it was not run. The floor does not restore Postgres, Qdrant, or MinIO.

Leaving `FROZEN` is not an action of `lar-recover.sh`. `freeze.sh unfreeze` still refuses. The 6-word code and a written reason belong to the S9.2 state machine, which is not this slice. Nothing here clears a freeze.

The script appends `/var/log/lar-floor/recovery.log` and keeps no other recovery state. After you create the log, `sudo chattr +a` on it is a human step. This change did not do that.

### Button, serial console, and passthrough

Without a USB device, use the hypervisor serial console and run `lar-recover.sh` there. That fallback needs no extra hardware.

A USB HID button is optional. `host/floor/udev/99-lar-recovery-button.rules` starts the freeze unit only when the device has `LAR_RECOVERY_BUTTON=1`. The rule does not match a real button until you add an hwdb entry and rebuild the hwdb. This change did not install the rule and did not set that variable. Example, for you to edit and apply later, not applied here:

```
evdev:input:b0003v<vendor>p<product>*
 LAR_RECOVERY_BUTTON=1
```

Pass the button through from the hypervisor if you want it inside the VM. The LED path is the S9.2 section below. Without a USB device, the serial console is the signal.

`lar-recover-freeze.service` is `Before=docker.service` and does not depend on Docker. It was not enabled and not started.

### Key bundle (not a floor action)

`host/libexec/lar-keybundle` runs as root at the local console after a key change (human step L-KEYS). It refuses SSH, a non-root user, and a container. It reads the fixed inputs (`/etc/lar/keys/` including `confirm.key`, `/etc/lar/secrets.kek`, `/etc/lar/keys/restic.pass` when present, `/var/lib/lar-witness/keys` when S13.3's parked key directory exists, `secrets/` identity, supervisor, and egress files, and the VAPID and Qdrant lines of `.env`). `confirm.key` and the KEK are required. Other missing inputs are listed as absent. It pipes `tar` into `age -R /etc/lar/keybundle-recipient.pub` and writes `/var/lib/lar/keybundle/bundle-<UTC date>.age` (mode 0644), `bundle-<date>.json` (date, public fingerprints, ciphertext sha256, recipient; no key material), and a `latest` symlink. Lar's backup, when S8.2 exists, only copies that ciphertext.

This change did not install `age`, did not create a recipient key, and did not run the tool against real keys. The VM does not write the bundle onto `LARRECOVERY`. You may copy the ciphertext onto that disk only while rebuilding it offline.

Check, after you have run it yourself, that `bundle-<date>.age` is newer than every file in `/etc/lar/keys/`. The weekly staged update and the refusal of an unsigned promote are unchanged.

## Pi-hole detection choke point (S9.3)

Every container already resolves through Pi-hole (`172.20.0.16`), so a connector or Lar container asking for a domain it has never used is visible in the FTL database. `host/floor/libexec/dnswatch` reads that database read-only, maps client addresses to services from the static addresses in `docker-compose.yml` and `compose/lar/`, and appends one floor alert per new domain. Lar and connector clients are `severity: alert`. Every other mapped client is known-noisy and is `severity: info`. The program does not freeze, does not call an LLM, and does not publish on the Lar bus. Un-freeze stays refused in `lar-recover.sh` and in `dnswatch` itself.

Nothing in this change enabled Pi-hole query logging, restarted Pi-hole, changed upstream `86.54.11.13`, installed a unit, wrote `/etc`, or applied a firewall rule.

The first successful read starts a 7-day baseline. Domains seen in that window are recorded under `/var/lib/lar-floor/baseline/dns.json` and do not alert. When the window ends, the baseline freezes. A domain that was not in it produces one alert. Further copies of the same domain do not. Additions after that are only the console command below.

### Human steps (deferred; a dark query log is not a failure)

1. On the running Pi-hole, confirm the v6 names before you change anything. The compose file already sets `FTLCONF_dns_queryLogging` (v6; `QUERY_LOGGING` is the v5 name and is ignored). Retention in the same scheme is `database.maxDBdays`, environment `FTLCONF_database_maxDBdays`. Check both:

```bash
sudo docker compose exec pihole pihole-FTL --config dns.queryLogging
sudo docker compose exec pihole pihole-FTL --config database.maxDBdays
```

2. Set `FTLCONF_dns_queryLogging: "true"` and `FTLCONF_database_maxDBdays: "7"`, then recreate Pi-hole yourself. Leave `FTLCONF_dns_upstreams` at `86.54.11.13`. This change did not edit `docker-compose.yml`. S8.1 measures the CPU and IO cost for one week. If the cost is too high, leave logging on and shorten the retention. Do not turn logging off to save CPU.
3. Copy the watcher and the unit. The unit is `Before=docker.service`. It does not use `After=` or `Requires=` `docker.service`. Enabling it is still your step:

```bash
sudo cp host/floor/libexec/dnswatch host/floor/libexec/alert_append.py /usr/local/libexec/lar-floor/
sudo cp host/floor/systemd/lar-floor-dnswatch.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lar-floor-dnswatch.service
```

The database path in the unit is the legacy volume `/var/lib/docker/volumes/tu-vm_pihole_data/_data/pihole-FTL.db`. Until that file exists, dnswatch appends one `dns_db_unavailable` alert and keeps watching. That alert is the parked logging step, not a broken install.

4. Allow a domain only at the local console (`/dev/tty1`–`/dev/tty6` or `/dev/ttyS*`). SSH is refused:

```bash
/usr/local/libexec/lar-floor/dnswatch dns-allow example.com --client mcp_gateway
```

`lar-floor dns-allow <domain> --client <service>` is the console command. It runs this `dnswatch dns-allow` entry. It does not leave `FROZEN`.

5. Optional DOCKER-USER rules are in `host/floor/firewall/dns-egress.rules.example`. The file exits before any rule. They allow DNS from `172.20.0.0/16` only to `172.20.0.16`, drop port 853, and drop the dated addresses in `host/floor/dnswatch/doh.txt`. Pi-hole's upstream `86.54.11.13` is accepted first. Gluetun is host-networked with `DNS_KEEP_NAMESERVER=on`, so the upstream leaves by the host route (the tunnel, when the profile is up). Do not apply the example from the floor.
6. A connect with no Pi-hole answer for that client inside the TTL is `dnswatch backstop`. It writes one `source: auditd` alert (`dns_seen: false`, rule `lar_net`) and does not freeze. `auditwatch` execs that command for a Lar container cgroup. Audit rules are not installed here.

## Session leak watch (S9.5)

More than three principal switches on one device in ten minutes, or two open sessions of different principals on one device, is the item 58 leak signal. NS.1 already emits `lar.ns.session.suspicious` and writes one JSON file under `/var/spool/lar-floor/inbox/`. `host/floor/libexec/sessionwatch` is the floor watcher for that file. It also re-derives the same rule from the nginx `lar_ident` access log, so a compromised Lar cannot suppress the signal by skipping the spool. It appends `/var/log/lar-floor/alerts.jsonl`. It does not write a bus event, it does not freeze, and it does not call a model. Un-freeze stays refused.

The frozen alert record has no `sessionwatch` source. Each line uses `source: auditd` so it validates, and `evidence.rule_key` `sessionwatch` with `evidence.code` `session_switch` or `session_overlap`. Severity is `alert`, never `freeze`. While the floor state is `FROZEN`, `state_after` stays `FROZEN` and the action is `none`.

Nothing in this change installed the unit, wrote `/etc`, created the spool directory on the host, restarted Pi-hole, or enabled query logging. Upstream stays `86.54.11.13`. Live access-log shipping is deferred.

### Human steps (deferred)

1. Leave Pi-hole query logging off until the S9.3 step. Do not change `FTLCONF_dns_upstreams` from `86.54.11.13`.
2. Create `/var/spool/lar-floor/inbox/` root-owned. The `lar` user may create files there and must not delete them. This change did not create that directory.
3. Copy the watcher and enable the path unit. Both units are `Before=docker.service`. They do not use `After=` or `Requires=` `docker.service`:

```bash
sudo cp host/floor/libexec/sessionwatch host/floor/libexec/alert_append.py /usr/local/libexec/lar-floor/
sudo cp host/floor/systemd/lar-floor-sessionwatch.service host/floor/systemd/lar-floor-sessionwatch.path /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lar-floor-sessionwatch.path
```

4. S10 adds `log_format lar_ident` with `$http_x_lar_identity`. The floor reads lines of this shape, and `ident` is `-` when the header is absent:

```
$remote_addr [$time_iso8601] "$request" $status ident=$http_x_lar_identity
```

Shipping that nginx file to `/var/log/nginx/lar-ident.log` on the host is deferred. Until the file is present, sessionwatch only reads the spool. Do not turn query logging on to fill this gap.

## Compromise detection (S9.2)

`auditwatch`, `canaryd`, and `lar-floor` observe, alert, and freeze. They do not call a model and they do not publish on the Lar bus. `freeze.sh unfreeze` still refuses. A canary trip can freeze. It cannot un-freeze.

The connect rule is `-F success=1` only. There is no `success=0` rule. `auditwatch` applies `lar_net` and `lar_exec` only when the pid's cgroup is a Lar container (`lar_core`, `lar_egress`, `agent_runner`, `mcp_gateway`, and the other Lar cgroups for execve tokens). A connect from one of `mcp_gateway`, `lar_core`, `agent_runner`, or `lar_egress` execs `dnswatch backstop`. A read of `/srv/lar/canary/DO_NOT_READ` freezes. Installing the rules is a human step: `-e 2` means a later edit needs a reboot.

The canary token is `base32(HMAC_SHA256(k_floor, run_id|nonce))` truncated to 26 characters. `k_floor` stays on the host. `lar-core/canary.py` asks for it at run start, can place the inert marker, and echoes it at run end. If `canaryd` is down, route check continues with no token. No echo while `lar_core` stayed up freezes. A restart or OOM in the window alerts `canary_unconfirmed` and does not freeze.

`lar-floor-witness-anchor.timer` runs at 03:15 Europe/Zurich. It signs `ns|seq|head_hash|ts` and appends `/var/lib/lar-floor/witness/anchors.jsonl`. No head files is a clean exit. A seq regression alerts `witness_head_regressed` and does not freeze. The alert source stays `auditd` with `evidence.rule_key` set to that code, because the frozen alert record has no witness source. A head more than 26 hours newer than its last anchor, or a failed signature, alerts `witness_anchor_stale`. The service `OnFailure=` unit writes that same alert.

The heartbeat timer is present and does nothing until `/etc/lar-floor/heartbeat.url` exists. It curls only while the state file says `NORMAL`. `FROZEN` is silence, plus the console banner and the LED.

### LED and serial console

LifeForge is a VM. A GPIO LED or USB HID lamp works only if the hypervisor passes the USB device through. Point `LAR_FLOOR_LED_PATH`, or one absolute path in `/etc/lar-floor/led.path`, at that udev node. The driver writes one byte: `G` green, `A` amber, `B` blink, `R` red. If the node is absent, the same line is appended to the serial console (`/dev/ttyS0`, or `LAR_FLOOR_SERIAL`). The console banner is `/etc/issue.d/lar-floor.issue`, copied from `host/floor/issue.d/lar-floor.issue`. No passthrough is required for the banner or the serial line.

### Human steps (deferred)

Nothing in this change installed auditd, loaded rules, generated a canary key or an anchor key, wrote `/etc`, enabled a unit, or changed Pi-hole. Upstream stays `86.54.11.13`.

1. Install `auditd` and `minisign` yourself. Copy `host/floor/audit/50-lar-floor.rules` to `/etc/audit/rules.d/50-lar-floor.rules` and load it. `-e 2` is immutable until reboot. Do not add a `success=0` connect rule.
2. Create the `lar` group if it is missing. The socket `/run/lar-floor/canary.sock` is `root:lar` mode `0660` when that group exists. Members may `issue` and `echo` only.
3. Generate the canary key at the console, mode `0400`, path `/etc/lar-floor/canary.key` (32 bytes or more). Generate the anchor key with `lar-floor anchor-keygen` on `/dev/tty1`–`/dev/tty6` or `/dev/ttyS*`. It writes `/etc/lar-floor/anchor.key` mode `0400` and `anchor.pub` mode `0644`. Copying those files into place is still your step if you generated them elsewhere.
4. Copy the programs and units. They are `Before=docker.service` and do not `After=` or `Require=` `docker.service`:

```bash
sudo cp host/floor/libexec/auditwatch host/floor/libexec/canaryd host/floor/libexec/lar-floor \
  host/floor/libexec/witness-anchor.sh host/floor/libexec/led host/floor/libexec/alert_append.py \
  /usr/local/libexec/lar-floor/
sudo cp host/floor/systemd/lar-floor-auditwatch.service host/floor/systemd/lar-floor-canaryd.service \
  host/floor/systemd/lar-floor-heartbeat.service host/floor/systemd/lar-floor-heartbeat.timer \
  host/floor/systemd/lar-floor-witness-anchor.service host/floor/systemd/lar-floor-witness-anchor.timer \
  host/floor/systemd/lar-floor-witness-anchor-failed.service /etc/systemd/system/
sudo mkdir -p /etc/issue.d
sudo cp host/floor/issue.d/lar-floor.issue /etc/issue.d/lar-floor.issue
```

5. Mount `/run/lar-floor` into `lar_core` read-write for the socket only when you enable canaryd. This change did not edit `compose/lar/s9.yml`.
6. Enable auditwatch, canaryd, and the witness timer only after the keys exist. Leave the heartbeat timer disabled until `/etc/lar-floor/heartbeat.url` contains one `http` or `https` URL. The floor curls that URL itself. It does not use Lar's proxy.
7. `lar-floor allow` extends a baseline and is console-only. `lar-floor drill-record --note ...` appends `/var/log/lar-floor/drills.jsonl` and does not emit a Lar event.
8. After a freeze, the 6-word code was printed once. At the local console, `lar-floor unfreeze --reason "..."` with that code on stdin records `RECOVERING`. `lar-floor verify` then runs the digest check, asks that the audit log be quiet for 10 minutes, and runs `canaryd --self-test`. Failure returns the state file to `FROZEN`. Success sets `NORMAL`. Neither command removes the firewall rules. You delete the `DOCKER-USER` drop and relax UFW yourself, after you mean to.

