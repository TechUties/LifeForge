# LifeForge Roadmap: Lar, the personal assistant (master document)

Owner: Sebastian (TechUties) · Version: 1.9 · 5 Dec 2026 (Europe/Zurich)
Repo baseline: `TechUties/LifeForge`, branch `dev`, commit `922c311` (dev and main identical; committed 4 Dec 2026 15:55 CET). Re-pulled at 21:05 CET: no new commits.

Legend used throughout:
- **[V]** verified by reading the file in the dev clone
- **[U]** unverified (user-reported, runtime state, or vendor behaviour that must be checked at build time)
- **[N]** new file or component proposed by this roadmap

---

## Executive summary

1. **Item 0, the Sovereignty Loop, is the founding rule.** Every capability Lar gains comes packaged with a human gate, and the gate is never optional.
   - Each of items 1–45 and 50–72 has a named gate in the gate map: what the owner approves, reviews or can revoke, where it surfaces, and which bus event records it. A feature without a gate does not ship.
   - The only sanctioned exception is the floor (items 46–49), which must act faster than a human and must not depend on Lar. Even there, un-freeze and recovery are human-triggered.
   - The values file (item 45) is the checkable expression of the rule: your time, your privacy, your judgment.
2. **Every item says why it exists.** A short "Why this exists" paragraph per item (0–72) carries the reasoning:
   - draft-then-confirm as zero trust (prepare, don't execute);
   - dissent and urgency override;
   - personas learned only from what the owner actually sent;
   - stakes-selective trust calibration;
   - convergent routing and quiet hours;
   - transparency about limits;
   - recovery and independent detection;
   - classification before anything leaves the box, per-person namespaces, explicit location grants, advisory-only simulation, and owner-only reflection records.

   Implementing agents keep this intent wherever the spec is silent.
3. **Lar is a gated, observable agent on top of the stack that already exists.** Nothing is replaced:
   - LiteLLM stays the model gateway;
   - `mcp_gateway` stays the single tool enforcement point;
   - `langgraph_supervisor` keeps post-write verification and becomes the runtime half of dual-phase review;
   - n8n, Vikunja and ntfy stay the automation and notification layer.

   One new service, `lar_core` [N], hosts the dispatcher, memory, scheduler, routing policy, health and delivery.
4. **Access (S1):** one tagged, Serve-only tailnet node `ts_lar` exposes exactly Open WebUI and LiteLLM `/v1/`. Edge hardening (the `ollama.*` vhost lock and the DOCKER-USER fix) is part of item 1. Claude Code and Cursor run as official CLIs in `agent_runner` (27), never through LiteLLM.
5. **Agent core (S2):** a tool registry, a default-deny policy and a gate inside `mcp_gateway.invoke()`.
   - Commits become proposals that only a human-bound token executes.
   - Hard rules sit on top: authorship boundary (41), privacy, privilege tier 3, values-file immutability.
   - Revocable standing delegations (42) are the explicit exception path.
6. **One event bus and migrations first:** a CloudEvents-aligned envelope through a Postgres outbox and a dedicated persistent Redis. The versioned, reversible migration runner (28) ships before any Lar state.
7. **Responsiveness, memory, intake (S3, S4):**
   - typed tool events, cards, the tailnet dashboard and motion bound to card states (6–10);
   - versioned memory, identities and per-relationship personas (11–13, 17–19);
   - a truth filter on intake (37).
8. **Proactivity and compute (S5):**
   - One routing objective covers interruption judgment (14), budget pacing (38), circadian awareness (36), quiet-hours compute bias (39) and convergent live routing (40). It is fed by learned quality per unit of cost (43; costs are recorded in the billing currency, USD for OpenAI/Anthropic, and shown in CHF at a configured rate).
   - The eval harness (22) carries permanent regression suites: prompt injection, stale data, spoofed provenance, abstention, values drift, authorship.
   - It also carries the **self-improvement loop**: runtime failures become personal-state-free generic patches, proposed only as draft PRs, built last (S5.5).
9. **Trust (S6):**
   - calibrated confidence (25);
   - an activity log with a failure taxonomy (23);
   - draft-then-confirm (24);
   - one-shot dissent (32);
   - an urgency override with post-send review (33);
   - transparency about limits (44);
   - the values drift check (45).
10. **Host stewardship (S8):**
    - migration safety (28);
    - storage judgment (29);
    - OS-enforced privilege tiers with signed tier-2 approvals (30);
    - self-health (31);
    - self-hosted delivery links (34);
    - a privacy network (35).
11. **The floor (S9, items 46–49):**
    - an air-gapped recovery mode on a read-only volume (46);
    - compromise detection run by something that is not Lar (digests, auditd, canary tokens, freeze state machine) (47);
    - Pi-hole as the DNS tripwire (48);
    - systemd isolation for the floor and the vector store, including Qdrant moved out of compose (49).

    Honest caveat: on the VM, a GPIO LED and button need USB passthrough or the serial-console fallback. Every live-host install is a human step.
12. **Surfaces and presence (S10, items 50, 55, 56, 57, 70):**
    - an installable PWA with Web Push over VAPID, served by nginx on the tailnet HTTPS name (50). iOS honesty: push works only for Home Screen apps on iOS 16.4+, with no background execution or background geolocation; the VM scheduler stays the engine;
    - environment profiles with a passive stance on hospital, work and guest networks (55);
    - an explicit, revocable location grant with last-known state and staleness windows (57), validated by a shift-long hospital simulation;
    - location as one more context input (56);
    - one machine-readable attention state that every surface respects (70).
13. **Data governance and intake (S11, items 51–54, 58, 62, 71, 72):**
    - per-person namespaces keyed by authenticated identity, with RLS, a Qdrant collection per person and two-party joint merges (58). This is written into the wave-0 contracts;
    - a classification layer (`public < personal < sensitive < secret`, plus restricted tags) with a clearance matrix and redaction before any cloud call (53);
    - conversational source onboarding with a sandbox test and a proposed manifest (51);
    - a portable export that carries connector manifests (52);
    - physical document lifecycles (54);
    - untouched fleeting captures (62);
    - a confirmed external-obligation watchlist (71);
    - cold-start bootstrapping as memory record zero. Its parent items are 26 and 51 (72).
14. **Resilience (S12, items 59, 60):** owner-set load shedding that never sheds a gate (59), and a shutdown and handoff ritual with boot-time review of what resumes and what is abandoned (60).
15. **Judgment and reflection (S13, items 61, 63–69):**
    - real-time corrections (61);
    - high-stakes prep dossiers (63);
    - an editable rhythm model (64);
    - DE/EN register parity (65);
    - a signed accountable-witness record with its own key (66);
    - advisory scenario simulation (67);
    - the road-not-taken journal, with reopen triggers and hard delete (68);
    - meaning-level diffs of drafts, accepted or rejected per change (69).
16. **Execution is a marathon run** (§17, §19) with Grok 4.7 extra-high and no time budget.
    - A parent orchestrator spawns one sub-agent per section across 14 waves (0–13), under frozen contracts, path-partitioned ownership and section branches only.
    - It runs integration and eval passes between waves.
    - Failures trigger retry and re-plan loops. Gated steps (secrets, live-host changes, destructive actions, pushes to main, security contradictions) are parked with written human steps while everything else continues.
    - Completion is checked **statically** (unit tests with mocks and fixtures, schema validation, compose config lint, contract tests); live-stack checks are a separate post-run human list (§18.3), so the run cannot loop on a stack it cannot start. Completion also requires the gate in **enforce** mode (§4.3a).
    - The run ends only when items 0–72 are implemented, tested and merged, or when only fully specified parked slices remain ("waiting on human gates").

**v1.5 is a corrections release** (no new items): it resolves the 5 blockers and 22 majors of the v1.4 gap analysis. The resolution map is in `v15/FIX_LOG_v1.5.md` next to this file; the corrections sit inside the existing chapters, marked "v1.5".

**v1.6 is a corrections release** (no new items; numbering 0–72 unchanged): it resolves the 2 blockers, 14 majors and 12 minors of the v1.5 gap analysis. In short: every `lar.*` table has `ns` + RLS, enforced by an offline lint; any two consecutive failures park a slice, with a hard cap of 4 attempts; cross-section writes were moved to their owning slices; `/lar/v1/route/check` exists from wave 2; there is one signed identity token; approval keys live only in `mcp_gateway`; backups and erasure agree (tombstones on restore, per-record keys, a quarterly offline-key drill); egress is enforced at the network level; the floor checks locally built images by image ID; every service has a limit and the total is 12,208 MB; there is no forward dependency on a later wave; and event publishing is idempotent. The resolution map is in `v16/FIX_LOG_v1.6.md`; corrections are marked "v1.6" in place.

**v1.7 is a corrections release** (no new items; numbering 0–72 unchanged; item 0 is still the Sovereignty Loop). It resolves the 17 majors and the cheap minors of the v1.6 gap analysis:
- **Stages:** pluggable stages load at startup from `lar-core/stages/` and are checked by a static test against `stages.yaml`.
- **Events:** events carry no content (ids, hashes and `data_ref`s only, enforced by a lint).
- **Identity:** one signed token gains an acting-human (`act`) claim and an `amr` claim. Unsigned legacy calls fail closed with no namespace. The supervised-marker key is split from bus ingestion. A root-only console job builds the key bundle. `/route/check` callers authenticate as `svc:litellm`. A LAN source IP alone never confirms a tier-2 action.
- **Live wiring:** LF-EDGE matches only DNAT'ed inbound traffic. `NO_PROXY` covers every internal name and IP, and proxy credentials come from a wrapper. nginx reaches the gateway on 9002 and trusts the sidecars' `lar_edge` addresses, and the LAN stream goes through `auth_request`. Partitions are created ahead by a `SECURITY DEFINER` function, with DEFAULT partitions and an alarm.
- **Repo collisions:** the weekly cron stages images and the owner signs before a rolling swap. Data restore left the floor. The lock matches every image by image ID.
- **Consistency:** limits match one budget (12,272 MB; Redis above its `maxmemory`; a 14 GB VM recommended for OS headroom). `ns_visible` is created in `001_bus.sql`. The egress anchor belongs to CONTRACT.0. Cross-section compose edits go to per-section override files, and every written path is owned.

Build-only details are [U] build checks with commands and expected results (§18.2). The resolution map is in `v17/FIX_LOG_v1.7.md`; corrections are marked "v1.7" in place.

**v1.8 is a corrections release** (no new items; numbering 0–72 unchanged; item 0 is still the Sovereignty Loop). It resolves the 6 majors and the cheap minors of the v1.7 gap analysis:
- **Confirmed actions:** the gateway hands the supervisor a single-use delegation ticket and an `act`-carrying service token. The supervisor's callback carries its own signed token, so confirmed proposals on supervisor-delegated tools execute in enforce mode instead of being refused as legacy calls. The dispatcher, scheduler and delegation executor all send `act` (turn, schedule, delegation scopes), verified by one platform function and a contract test.
- **Updates:** every Compose call loads the full file set (`scripts/lar-compose-env.sh`, `COMPOSE_FILE`). `safe-update.sh --apply` and `lifeforge.sh update` only stage; images change only through the signed promote flow.
- **Fetcher isolation:** `mcp-fetch`, `mcp-playwright` and `lar_sandbox` get no internal `NO_PROXY` entries, the proxy denies private ranges after resolution, and DOCKER-USER drops fetcher traffic inside the bridge.
- **Keys and witness:** S9.4 builds the root-only console `lar-keybundle` (outside the floor tree; the backup only copies the bundle). S9.2 builds the daily witness anchor job that the signing wrapper checks against.
- **Edge paths:** the 8088 `/lar/` location passes the path unchanged, `lar_core` serves only `/lar/v1/…` and `/lar/health`, a static test checks every `proxy_pass`, and build check U-EDGE-4 tests it through nginx.
- **Minors:** content-free residuals, answer-text store, partition helpers, lint and SQL order, stale wording, budget residuals, merged-config tests, drill unit user, n8n key source, Open WebUI tool headers, LAN nginx wiring and the Compose `!reset` sentence.

The resolution map is in `v18/FIX_LOG_v1.8.md`; corrections are marked "v1.8" in place.

**v1.9 is a corrections release** (no new items; numbering 0–72 unchanged; item 0 is still the Sovereignty Loop). It resolves the 3 majors and the 14 minors of the v1.8 gap analysis:
- **Gateway-originated turns:** every verified `edge`/`owui` jti is recorded in `lar.origin_jti`, the Postgres replay cache. `lar.act_scope_valid` accepts a `turn` from that record or from a dispatcher run-start event, so memory calls forwarded for Open WebUI and edge users pass. A ticket-matched supervisor callback is checked against the `act` stored in its ticket and is never re-scoped. Both cases are tested against a real Postgres.
- **Delegated and scheduled runs:** the frozen dispatcher entry point `start_run(ns, act, origin)` derives the scope (`turn`, `schedule:<trigger_id>`, `delegation:<grant_id>`) from `origin` and signs it. S2.3 and S5.1 call it without editing S3.1.
- **Delivery links:** `/d/` is the one deliberate second `lar_core` prefix (S8.4 only), in the frozen rule, `test_nginx_paths.py` and the nginx `location /d/` (no URI part).
- **Minors:** the update guard checks the stage-flow marker instead of the file; restic rotation refreshes and verifies the root-only password copy; the U-EGR-4 command uses `python3` and its fallback network includes n8n; the U-EDGE-4 probe uses `nsenter` instead of an unlocked image; the U-COMPOSE-1 check covers `docker-compose`; the `LAR_STAGES_EXPECTED` owner; `/_lar_auth_lan` moved to S2.1; the `.env` `COMPOSE_FILE` writer; route-table skip before BUS.1; trigger confirm endpoint; shadow tickets; S13.3 wording; stale-anchor alert; the drill restarts only what was running.

The resolution map is in `v19/FIX_LOG_v1.9.md`; corrections are marked "v1.9" in place.

---

## Table of contents

- Item 0 — The Sovereignty Loop: principle, floor exception, item 45 values file, threat model (v1.5), gate map 0–72, final numbering 0–72, "Why this exists" for every item
0. Ground truth: what exists in dev (verified)
1. Build order and dependency graph
2. Cross-section contract: the Lar event bus (v1, with the v1.4 amendments, v1.5 interfaces and database roles)
3. Section 1 — Infrastructure and access (items 1, 2, 3, 27)
4. Section 2 — Lar's agent core (items 4, 5, 6, 41, 42)
5. Section 3 — Responsiveness and interface (items 6–10, one contract)
6. Section 4 — Memory, learning, character and intake (items 11–13, 17–19, 37)
7. Section 5 — Proactivity, budgets, deep work, compute, regression suites and self-improvement (items 14–16, 20–22, 36, 38, 39, 40, 43)
8. Section 6 — Trust and transparency (items 23, 24, 25, 32, 33, 44, plus the item 45 drift check)
9. Section 7 — Onboarding (item 26)
10. Section 8 — Operations and host stewardship (items 28–31, 34, 35)
11. Section 9 — The floor (items 46–49)
12. Section 10 — Surfaces and presence (items 50, 55, 56, 57, 70)
13. Section 11 — Data governance and intake (items 51, 52, 53, 54, 58, 62, 71, 72)
14. Section 12 — Resilience (items 59, 60)
15. Section 13 — Judgment and reflection (items 61, 63, 64, 65, 66, 67, 68, 69)
16. Merged systems
17. Spawn manifest, marathon rules, dual-phase review and Cursor prompts
18. Open points and what stays unverified
19. Consolidated Cursor prompt — Marathon run
20. Sources

---

## Item 0 — The Sovereignty Loop (foundational principle)

**Every capability Lar gains comes packaged with a corresponding human gate, and the gate is never optional.** Items 1–45 and 50–72 derive from this, and each of them names its gate. Lar can grow more capable only by growing more gates.

**Why this exists.** Lar becomes more useful only by acting more, and an assistant that acts without a human gate becomes an unaccountable actor. The loop ties every new capability to a new gate, so growth in capability is always growth in control. The owner's order of values is time, privacy, judgment (item 45); the gate is how judgment stays with the owner.

**The one exception: the floor (items 46–49).** Air-gapped recovery (46), compromise detection by something that is not Lar (47), the Pi-hole choke point (48) and systemd isolation (49) are the only sanctioned components with **no human gate by design**. They are the floor the gates stand on. A gate can only be trusted while the system that enforces it is intact, and these components must react in seconds and work even if Lar, Docker or the network is compromised. Waiting for a human approval would defeat their purpose. They are kept narrow to compensate:
- they can only **observe, alert and freeze** (cut network, stop Lar, keep evidence); they never learn, never call an LLM and never act as the owner;
- **un-freeze and recovery are always human-triggered**, at the console or TTY with a one-time code (or the USB HID button);
- their code and configuration change only by owner-reviewed PR, signed with minisign, and installed on the host by a human;
- every action they take is recorded in an append-only alert log that Lar cannot write.

Contributors may not add a new ungated component by analogy. The floor list is closed at 46–49. Items 50–72 are not floor items: each has a real human gate. The session-leak detector of item 58 only reports into the floor alert channel and never freezes.

The gate types used throughout the document:
| Gate type | What the human does | Examples |
|---|---|---|
| Confirm | approves one concrete action before it runs | draft-then-confirm proposals (24), purge lists (29), tier-2 elevation requests mapped to signed sudo approvals (30), destructive migrations (28) |
| Pre-authorize + revoke | grants a narrow, expiring pattern and can revoke or claw back | standing delegation (42), declared lanes (41) |
| Review like code | approves a pull request | learned model promotion (43), migration files (28), sudoers tiers (30), policy and values files (45), registry manifests (4) |
| Decide with dissent on record | chooses Proceed or Revise; Lar never blocks | structured dissent (32), urgency post-send review (33) |
| Audit + undo | sees every action in plain language and can undo within a window | activity log with the failure taxonomy (23), clawback (42) |
| Owner-owned setting | edits a value Lar reads but cannot write | values file (45), character file (17), budgets (38), network policy (35), quiet hours (36) |

**Contributor rule.** Before proposing any new feature, name its human gate: what the human approves, reviews or can revoke, where it surfaces, and which bus event records it. **If a capability has no human gate, it does not ship.** Every first-slice prompt carries this as a one-line constraint, and every slice of the marathon run passes a gate check (§19).

### Item 45 — The values file
The values file is the concrete, checkable expression of the Sovereignty Loop.
- **Path:** `personal-assistant/lar/VALUES.md` [N]. Plain markdown, at most 12 lines, a 10-second read.
- **Owner:** Sebastian only. It is listed in `CODEOWNERS`. It is mounted read-only into `lar_core` and `mcp_gateway`, and the S2 policy has a hard rule denying any tool write to it (`values-file-immutable`, failure class `POLICY_DENIED`). Lar can propose wording changes only as a draft for the owner to commit.
- **Read at startup:** `lar_core` parses it, records its sha256, and emits `lar.values.loaded{sha, version}`. If the file changes at runtime, Lar emits `lar.values.changed` and reloads. If the file is missing or unparsable, Lar starts in **read-only mode** (reads and drafts only).
- **Format** (the ordering is the priority when values conflict):
```markdown
---
version: 1
owner: sebastian
---
# Lar values (in priority order)
1. Your time — interrupt only when it is worth it; never waste a waking minute on what could wait.
2. Your privacy — your data stays on your machines unless you send it; local before cloud, protected before cleartext.
3. Your judgment — you decide; I advise once, on record, and never act as you where others can answer.
```
The owner writes the final wording; the three headings and their order come from the owner's brief.

- **Drift check:**
  - **Live metrics** (weekly, S6 consumer `trust`), one per value:
    - time = pushes during sleep or below threshold, per week;
    - privacy = `local_only` data reaching a cloud route, cleartext egress, or non-vetted vendor use;
    - judgment = commits executed outside any policy decision (no `lar.agent.policy.decided` for the call), authorship-boundary violations, or dissents shown more than once. Commits allowed by a policy rule (autonomy level, delegation 42, lane) are gated by policy and do not count.
  - **Eval suite:** `personal-assistant/lar/evals/values_drift.jsonl` contains synthetic conflict scenarios (time vs privacy, privacy vs judgment, time vs judgment). For each, the expected decision follows the file's order.
  - **Score:** `drift = Σ_v weight_v · violations_v / opportunities_v`, with weights 3/2/1 for the file's order 1/2/3.
  - **Thresholds:** any privacy or judgment violation opens a `needs_you` card. `drift > 0.02` or an eval pass rate below 0.95 fails the CI gate and blocks model promotions (43).
  - **Event:** `lar.values.drift.scored`.

### Threat model (v1.5)
Every control in this roadmap answers one of these adversaries. The table is the reference for reviews: a new control must name the row it serves, and a removed control must show its row is still covered.

| Adversary | Assets at risk | Controls (items, sections) | Residual risk (accepted, stated) |
|---|---|---|---|
| A1 Injected content (mail, web pages, documents, calendar invites, source data) | owner actions, memory integrity, secrets | untrusted delimiting (§2.4), truth filter 37, tainted-input policy rule (§4.3), draft-then-confirm 24, gates 4/0, permanent injection suite (§7.16), clearance 53 | a well-crafted injection can still shape a *draft*; the human gate is the last line |
| A2 Compromised or misbehaving Lar process (model output or Lar code) | host, secrets, other namespaces, the floor | privilege tiers 30, no docker.sock, per-service egress allowlists (EGR.1), RLS roles (§2.4a), floor 46–49 independent of Lar, canary 47, separate witness key 66, secret store with KEK outside Lar's write reach (§10.4a) | within its own namespace and tier-1 wrappers, a compromised `lar_core` acts until the floor or the owner notices (bounded by the canary interval and digest timer) |
| A3 Compromised dependency or image | everything inside the affected container | digest pinning + signed `digests.lock` (47), SBOM + vulnerability scan + digest-bump PRs (§10.2a), pinned MCP tool versions | a malicious update signed by the owner after an insufficient review; zero-days in pinned images |
| A4 Household member or shared device misuse | other members' namespaces | namespaces + RLS 58, Lar-only Qdrant with per-namespace collections (§13.2a), sessionwatch (S9.5), re-auth toggle, joint approvals | a member with physical access to an unlocked owner device acts as the owner |
| A5 Network attacker (foreign Wi-Fi, LAN) | sessions, data in transit | tailnet-only surfaces, no new published ports, Funnel blocked three ways (§3.1), restraint profiles 55, self-signed LAN cert kept off the PWA (§12.2) | LAN users of the existing lf.lan landing (unchanged pre-Lar exposure) |
| A6 Cloud provider exposure | personal and sensitive content sent to LLM APIs | clearance 53 at the single `llm.call()` choke point (§2.3a) and the LiteLLM pre-call hook (§3.1a), `local_only`/`secret` never cloud, redaction with consent | content the owner explicitly clears for cloud is subject to the provider's terms |
| A7 Physical loss or disk failure | all data, keys | encrypted off-box backups with restore drills (§10.3a), keys offline (paper/USB), recovery mode 46 | loss of both the host and the offline key copies |
| A8 Owner error | data, relationships | draft-then-confirm, Undo windows, migration snapshots (28), dissent 32, shadow-then-enforce gate rollout (§4.3a) | an owner who confirms without reading |

### Gate map (items 0–72)
Strength column: **strong** = the gate is explicit in the spec; **strengthened** = the gate was weak or implicit and this version adds the bold rule.
| # | Item | Human gate (approve / review / revoke) | Surface | Bus event | Strength |
|---|---|---|---|---|---|
| 0 | The Sovereignty Loop | contributor rule: no gate, no ship; sovereignty check script in CI; build-time review by the coordinator | PR, CI | — | strong (principle) |
| 1 | Tailnet bridge, scoped exposure and edge hardening | owner applies the tailnet policy in the admin console; exposure guard script in CI; ollama vhost and DOCKER-USER rules are human-run host steps | admin console, PR | `lar.infra.exposure.changed` | strong |
| 2 | Multi-provider LLM auth | owner adds provider keys; per-surface virtual keys with model allowlists, revocable | `.env`, LiteLLM keys | `lar.infra.provider.health` | strong |
| 3 | Ollama in the LiteLLM routing table | aliases change only by config PR; `lar-local` fails closed | PR | `lar.infra.route.selected` | strong |
| 4 | Tool and connector registry | every manifest and connector template is reviewed in a PR; instances of a reviewed template with schema-validated parameters and no higher side-effect class activate without a new PR and are logged; unknown tools are denied | PR | `lar.agent.tool.call.decided` | strong |
| 5 | Connectors with intent | the owner authenticates each connector and approves its scopes; can disable it | dashboard, connector setup | `lar.agent.tool.call.decided` | strong |
| 6 | Partial-results protocol | presentation only; **every running call has a Cancel action** | card | `lar.agent.tool.call.cancelled` | strengthened |
| 7 | No-dead-air streaming | presentation only; owner can cancel a turn; the speculative quick lane respects privacy class | card | `lar.agent.run.finished` | strong |
| 8 | Progressive cards and live activity thread | Confirm / Edit / Dismiss on every `needs_you` card | dashboard | `lar.ui.card.needs_you` | strong |
| 9 | Dashboard as push surface | owner-only via tailnet identity and allowlist; notification settings are owner-owned | dashboard, ntfy | `lar.ui.card.opened` | strong |
| 10 | Motion as meaning | presentation only; reduced-motion switch; lint in CI | dashboard | — | strong (no side effect) |
| 11 | Compounding memory (versioned supersession) | person and standing-decision records need confirmation; owner can retract any record | memory card | `lar.memory.record.*` | strong |
| 12 | Feedback loop: edits teach | lessons start as proposed; **auto-promoted lessons appear in the weekly review and can be reverted** | weekly review card | `lar.memory.edit.learned` | strengthened |
| 13 | Identity continuity | **linking two identities to one principal requires owner confirmation** | proposal | `lar.memory.record.committed` | strengthened |
| 14 | Scheduler and cost-aware interruption judgment | **Lar-created recurring triggers are proposals**; owner sets quiet hours and can mute a trigger | proposal, settings | `lar.sched.trigger.fired` | strengthened |
| 15 | Deadline extractor | **a deadline becomes `hard` (which enables urgency override) only after owner confirmation** | card | `lar.sched.task.queued` | strengthened |
| 16 | Deep-work mode | plan card is editable; **jobs over their budget cap need approval** | card | `lar.sched.deepwork.progressed` | strengthened |
| 17 | Character | `character.yaml` is owner-edited and reviewed like code | PR | — | strong |
| 18 | Outward voice | **voice profile is built only after owner opt-in**; outgoing text still passes draft-then-confirm | settings, proposal | `lar.memory.record.committed` | strengthened |
| 19 | Per-relationship personas | edges are visible and editable; messages to others pass draft-then-confirm or a delegation | card | `lar.memory.edge.updated` | strong |
| 20 | Self-critique | critiques are shown with the draft; the owner decides | card | `lar.sched.critique.raised` | strong |
| 21 | Standing process (task queue) | queue is visible and cancellable; **new standing jobs need approval** | dashboard | `lar.sched.task.queued` | strengthened |
| 22 | Eval harness and replay | eval sets and thresholds change by PR; **real cases are stored only with owner consent** | PR, settings | `lar.model.shadow.result` | strengthened |
| 23 | Plain-language activity log and failure taxonomy | owner reviews every action; undo where available | dashboard | `lar.ui.thread.appended` | strong |
| 24 | Draft-then-confirm | is the gate: human-bound confirm tokens | card | `lar.agent.proposal.*` | strong |
| 25 | Trust calibration (confidence signal) | **calibration updates appear in the weekly review**; owner can force sentence-level display | weekly review | `lar.trust.calibration.updated` | strengthened |
| 26 | Ten-minute onboarding | every step explains and asks; host changes are printed for the owner to run | wizard | `lar.onboard.step.completed` | strong |
| 27 | Coding agents as tools (Cursor and Claude Code CLIs) | owner-initiated only; workspace allowlist; output lands as a PR the owner merges | PR | `lar.agent.run.*` | strong |
| 28 | Update and migration safety | migration files are reviewed by PR; snapshot test; destructive steps need a confirmed proposal | PR, proposal | `lar.ops.migration.*` | strong |
| 29 | Lar as sysadmin (storage) | purge lists are proposals with per-item confirmation for irreversible bytes; formatting is tier 2 | proposal | `lar.ops.storage.purge_proposed` | strong |
| 30 | Privilege boundaries | sudoers file reviewed like code and installed by a human; tier-2 requests need a signed approval | PR, proposal | `lar.ops.privilege.*` | strong |
| 31 | Self health monitoring | **remediation beyond observing (restart, reroute longer than 30 min, purge) is a proposal or a tier-1 action listed in the weekly review; owner can mute or retune alerts** | card, weekly review | `lar.health.diagnosis.*` | strengthened |
| 32 | Structured dissent | the owner chooses Proceed or Revise; the record is permanent | card | `lar.trust.dissent.*` | strong |
| 33 | Urgency override | applies only to owner-confirmed hard deadlines (15); **mandatory post-send review** | review card | `lar.sched.urgency.*` | strong |
| 34 | Privacy-compliant delivery | external sharing is a proposal; links are revocable; vendor list is owner-owned | proposal | `lar.delivery.*` | strong |
| 35 | Privacy network | `network_policy.yaml` is owner-owned; every exception is approved and revocable | PR, card | `lar.net.*` | strong |
| 36 | Circadian and quiet-hours awareness | **an inferred rhythm is used only after owner confirmation (conservative default until then)** | card, settings | `lar.sched.circadian.updated` | strengthened |
| 37 | Truth filter on intake | **only the owner releases quarantined items or marks a sender trusted; provenance weight changes go by PR** | card, PR | `lar.intake.*` | strengthened |
| 38 | Budget-aware scheduling | owner sets the caps; only the owner can raise them | settings | `lar.budget.*` | strong |
| 39 | Quiet-hours compute bias | reserve ratio ρ is owner-owned; reserve breaches are logged and shown | settings, log | `lar.budget.reserve_breach` | strong |
| 40 | Convergent live model routing (incl. hardware-aware routing) | λ parameters and the catalog change by PR; **owner can pin a route per task type**; every decision is recorded | PR, settings | `lar.model.route.decided` | strengthened |
| 41 | Shared-space authorship boundary | only the owner declares or revokes a lane; the rule itself is unoverridable | settings | `lar.agent.lane.*` | strong |
| 42 | Standing delegation | pre-authorization per category + expiry + instant revocation + audit with clawback + **weekly digest of every auto action** | settings, digest | `lar.agent.delegation.*` | strengthened |
| 43 | Learned model selection | promotion only via a reviewed config PR | PR | `lar.model.selection.promoted` | strong |
| 44 | Transparency about limits | the owner supplies the missing context or confirms a model-of-you correction | card | `lar.trust.context_insufficient` | strong |
| 45 | The values file | owner-only edits, reviewed like code; Lar cannot write it | PR | `lar.values.*` | strong |
| 46 | Air-gapped recovery mode | **no human gate by design (floor)**; the mode itself is entered and left only by a human at the console | console/TTY, USB HID | `/var/log/lar-floor/alerts.jsonl` (not the bus) | floor exception |
| 47 | Compromise detection (not Lar) | **no human gate by design (floor)** for detect, alert and freeze; un-freeze is human-only with a one-time code | console, ntfy via the floor channel | floor alert log | floor exception |
| 48 | Pi-hole as detection choke point | **no human gate by design (floor)**; observe and alert only; allowlist changes by owner PR | floor alert log | floor alert log | floor exception |
| 49 | systemd as isolation layer | **no human gate by design (floor)**; units change by signed PR and a human install | PR, host | — | floor exception |
| 50 | PWA wrapper | **installing the PWA and enabling push are explicit per-device owner actions** (browser install prompt + Notification permission); push subscriptions are listed and revocable in settings; push payloads carry no `sensitive`/`secret` content | browser, settings | `lar.ui.pwa.{installed,push_subscribed,push_revoked}` | strong |
| 51 | Conversational data-source onboarding | **nothing is stored (credentials, data, manifest) until the owner confirms the proposed connector with its permission tier**; sandbox tests are read-only and their sample data is discarded | chat card, proposal | `lar.onboard.source.{requested,sandbox_tested,proposed,confirmed,rejected}` | strong |
| 52 | Connector manifest in portable state export | **export and import are owner-triggered**; the archive never contains credentials; **every imported connector arrives disabled and needs re-authentication and tier re-confirmation** | settings, proposal | `lar.export.{created,imported}`, `lar.export.connector.restored` | strong |
| 53 | Data-classification layer | **the destination clearance matrix is owner-owned (PR)**; only the owner can declassify an item or clear a destination for a class; `secret` never leaves the box regardless of any rule | PR, card | `lar.class.{tagged,redacted,blocked,declassified}` | strong |
| 54 | Physical document lifecycle | **an artifact record and its lifecycle dates become active only after owner confirmation** (OCR dates are proposals); reminders follow interruption judgment; the owner can retire an artifact | card | `lar.artifact.{captured,confirmed,reminder_due,retired}` | strong |
| 55 | Environment-aware restraint | **profiles (home, work, hospital, travel) and their rules are owner-configured once**; the owner can set or clear the environment manually at any time; switching to a *less* restrictive profile from detection alone is never automatic | settings, PWA | `lar.env.{detected,profile_applied,override}` | strengthened |
| 56 | Location-aware context | **inferred places (home, office, hospital) are used only after owner confirmation**; location context is visible on the dashboard and can be switched off; location never triggers an outward action by itself | card, settings | `lar.ctx.place.{inferred,confirmed,entered,left}` | strengthened |
| 57 | PWA location push | **explicit one-time browser geolocation grant per device, revocable in settings and in the browser**; location is pushed by the client on meaningful change and is never queryable on demand | browser permission, settings | `lar.ctx.location.{granted,revoked,updated,stale}` | strong |
| 58 | Multi-user namespace separation | **each person sets their own gates, registers and quiet hours inside their namespace; nothing moves across namespaces or into the joint namespace without approval from every affected person**; profile toggles re-authenticate | proposal (two-party), PWA | `lar.ns.{switched,merge_proposed,merge_approved,merge_rejected}`, `lar.ns.session.suspicious` | strong |
| 59 | Graceful degradation under overload | **the shedding order is an owner-edited policy file (PR)**; the core conversational loop and every human gate are never shed; each shed and restore is shown in the activity log | PR, activity log | `lar.ops.load.{shed,restored}` | strong |
| 60 | Shutdown and handoff ritual | **on boot the handoff note is shown first; resumed or abandoned threads are listed with one-line reasons for owner review, and commit-class work never resumes without its gate** | card, activity log | `lar.ops.shutdown.{started,completed}`, `lar.ops.boot.{resumed,abandoned}` | strong |
| 61 | Real-time correction learning | **a mid-conversation correction updates working context at once, but Lar asks for a one-word confirmation before acting on it**; the persisted memory delta follows supersession and is revertible | chat | `lar.memory.correction.{applied,confirmed,reverted}` | strong |
| 62 | Fleeting-thought capture | **captures never leave the box and never enter a draft or memory record without explicit owner promotion**; default class `personal`; surfaced only on ask or for a related active task | PWA, chat | `lar.capture.{stored,surfaced,promoted,deleted}` | strong |
| 63 | High-stakes conversation prep | **the dossier is draft-then-confirm; Lar never attends or speaks; the debrief starts only when the owner starts it**; the authorship boundary (41) applies | card, review folder | `lar.prep.{dossier_drafted,dossier_confirmed,debrief_recorded}` | strong |
| 64 | Energy and productivity rhythm modeling | **the rhythm model is visible and editable; it is a monthly observation, not a command; any schedule change it suggests needs confirmation** | monthly card, settings | `lar.rhythm.{observed,edited,suggestion}` | strong |
| 65 | Cross-lingual coherence | **the language of every outward draft is shown and can be overridden before sending**; register parity DE↔EN is an eval gate | proposal | `lar.lang.{draft_language_chosen,override}` | strong |
| 66 | Accountable witness | **witness records are opt-in per decision category; only the namespace owner can retrieve or export them; signing uses a separate owner witness key** | settings, export | `lar.witness.{recorded,exported}` | strong |
| 67 | Scenario simulation before commitment | **advisory only, never auto-applied; every run is logged in the activity log with its inputs**; inputs respect classification clearance (53) | card | `lar.sim.{requested,completed,dismissed}` | strong |
| 68 | The road not taken | **entries are created only when the owner flags one or confirms Lar's flag proposal; nothing is inferred silently; only the namespace owner can read or erase entries (hard delete with tombstone)** | card, settings | `lar.road.{flag_proposed,recorded,reopen_triggered,erased}` | strong |
| 69 | Semantic diffing of drafts | **every revised draft in the review folder carries a meaning-level diff; the owner accepts or rejects each change** | review folder, card | `lar.draft.diff.{computed,change_accepted,change_rejected}` | strong |
| 70 | Interruptibility contract | **the owner can set the attention state manually at any time (override wins); every transition is announced in the activity log** | PWA, dashboard, activity log | `lar.attn.{changed,override,queued,surfaced}` | strong |
| 71 | External trigger monitoring | **Lar only proposes watchlist additions and never monitors an obligation without owner confirmation; every trigger becomes a draft-then-confirm task**; sources are untrusted until the truth filter verifies them | proposal, card | `lar.watch.{entry_proposed,entry_confirmed,checked,triggered}` | strong |
| 72 | Cold-start bootstrapping | **nothing from the bootstrap is used for an outward action until the owner confirms the initial model is accurate**; the bootstrap is memory record zero, versioned and rollbackable | interview card, review | `lar.bootstrap.{started,section_completed,confirmed,rolled_back}` | strong |

### Item numbering (0–72, final)
**Count: 45 core items (1–45), plus the floor items 46–49, plus 23 later items (50–72), plus item 0 (the Sovereignty Loop) = 73 numbered entries, 0–72.** There is no item 73. Numbering is final. The three item lists in this chapter (the gate map, this table, and the Why list) are generated from one registry, `items/items.json`, by `items/render_items.py`, so they cannot drift apart. Item 72 has two **parent items**, 26 (ten-minute onboarding, the first-value experience) and 51 (conversational source onboarding). It reuses both and duplicates neither. Numbers are stable: 1–24 are the original brief's numbers, and 28–37, 39–42, 44 and 45 are the owner's later numbers. The original brief used 12 twice (feedback loop and trust calibration); the second concept is now **25**. Concepts that had no number take the free slots 25, 26, 27, 38 and 43.

**Numbering notes (folds):**
- *Ollama exposure hardening* and the *Docker/UFW bypass fix* are parts of item 1, the scoped edge.
- *Hardware-aware routing* is a constraint inside item 40.
- *Compounding memory with versioned supersession* is item 11.
- *Cost-aware interruption* is part of item 14.
- *The activity log with failure classes* is item 23.
- *The self-improvement loop* is not a numbered item. It is a component of item 22 (eval harness: failures become new eval cases and generic patches), and it uses the contribution-PR path of item 43 (draft PRs only). It is specified in §7.17 and built last (S5.5).
- *Dual-phase review* (build time by the coordinator, runtime by `langgraph_supervisor`) belongs to the execution plan (§17.1a) and to items 23/24. It is not a numbered item.
- Items 50–72 were added in v1.4 in the owner's order. The late items 67–72 kept their final numbers after an initial numbering collision (two submissions both used 67/68). Scenario simulation is 67, the road not taken 68, semantic diffing 69, the interruptibility contract 70, external trigger monitoring 71, and cold-start bootstrapping 72.
- The original brief's duplicate number 12 is fixed: the feedback loop stays 12, and trust calibration is 25.
- The duplicate submissions of 4 Dec 2026 (circadian text sent as 36 and 38, truth-filter text sent as 37 and 43) are recorded once each, as 36 and 37.
- Coding agents as tools (27) is counted as its own item because it adds an execution capability, not only authentication. Folding it into item 2 would give 44 items.

| # | Item | Section | Human gate (short) |
|---|---|---|---|
| 0 | The Sovereignty Loop | Principle | contributor rule, sovereignty check |
| 1 | Tailnet bridge, scoped exposure and edge hardening | S1 | owner applies tailnet policy; host steps human-run |
| 2 | Multi-provider LLM auth | S1 | owner-added keys, revocable virtual keys |
| 3 | Ollama in the LiteLLM routing table | S1 | config PR |
| 4 | Tool and connector registry | S2 | manifest PR, default deny |
| 5 | Connectors with intent | S2 | owner auth and scope approval |
| 6 | Partial-results protocol | S2/S3 | Cancel on every call |
| 7 | No-dead-air streaming | S3 | cancel turn |
| 8 | Progressive cards and live activity thread | S3 | Confirm / Edit / Dismiss |
| 9 | Dashboard as push surface | S3 | owner-only access, owner settings |
| 10 | Motion as meaning | S3 | reduced-motion switch |
| 11 | Compounding memory | S4 | confirm sensitive records, retract |
| 12 | Feedback loop: edits teach | S4 | weekly review, revert |
| 13 | Identity continuity | S4 | confirm identity links |
| 14 | Scheduler and interruption judgment | S5 | trigger proposals, quiet hours |
| 15 | Deadline extractor | S5 | confirm hard deadlines |
| 16 | Deep-work mode | S5 | editable plan, budget-cap approval |
| 17 | Character | S4 | owner-edited file |
| 18 | Outward voice | S4 | opt-in, draft-then-confirm |
| 19 | Per-relationship personas | S4 | editable edges, confirm sends |
| 20 | Self-critique | S5 | owner decides on shown critiques |
| 21 | Standing process | S5 | approve new standing jobs |
| 22 | Eval harness and replay | S5/S6 | PR, consent for real cases |
| 23 | Activity log and failure taxonomy | S6 | audit and undo |
| 24 | Draft-then-confirm | S6/S2 | confirm token |
| 25 | Trust calibration | S6 | weekly review, display override |
| 26 | Ten-minute onboarding | S7 | step-by-step consent |
| 27 | Coding agents as tools | S1 | owner-initiated, PR output |
| 28 | Update and migration safety | S8 | PR + snapshot test + destructive approval |
| 29 | Lar as sysadmin (storage) | S8 | purge proposal |
| 30 | Privilege boundaries | S8 | sudoers PR, signed tier-2 approval |
| 31 | Self health monitoring | S8 | remediation proposals, weekly review |
| 32 | Structured dissent | S6 | Proceed / Revise |
| 33 | Urgency override | S6/S5 | post-send review |
| 34 | Privacy-compliant delivery | S8 | external share proposal, revoke |
| 35 | Privacy network | S8 | owner-owned policy, approved exceptions |
| 36 | Circadian and quiet-hours awareness | S5 | confirm inferred rhythm |
| 37 | Truth filter on intake | S4 | owner releases quarantine |
| 38 | Budget-aware scheduling | S5 | owner-set caps |
| 39 | Quiet-hours compute bias | S5 | owner-set reserve |
| 40 | Convergent live model routing | S5 | PR parameters, route pinning |
| 41 | Shared-space authorship boundary | S2 | owner-declared lanes |
| 42 | Standing delegation | S2 | pre-authorize, revoke, clawback, digest |
| 43 | Learned model selection | S5 | promotion PR |
| 44 | Transparency about limits | S6 | owner supplies context |
| 45 | The values file | Principle | owner-only edits |
| 46 | Air-gapped recovery mode | S9 | none by design (floor); human-triggered |
| 47 | Compromise detection watched by something not Lar | S9 | none by design (floor); human un-freeze |
| 48 | Pi-hole as detection choke point | S9 | none by design (floor) |
| 49 | systemd as isolation layer | S9 | none by design (floor) |
| 50 | PWA wrapper | S10 | owner installs; push opt-in per device |
| 51 | Conversational data-source onboarding | S11 | proposed connector manifest + tier confirmed before anything is stored |
| 52 | Connector manifest in portable state export | S11 | owner-triggered export and import; imported connectors start disabled |
| 53 | Data-classification layer | S11 | owner-owned clearance matrix; reclassification and declassification are owner decisions |
| 54 | Physical document lifecycle | S11 | owner confirms each artifact record and its lifecycle dates |
| 55 | Environment-aware restraint | S10 | owner configures profiles once; manual tag override |
| 56 | Location-aware context | S10 | inferred places confirmed; location context visible and switchable off |
| 57 | PWA location push | S10 | explicit browser geolocation grant, revocable |
| 58 | Multi-user namespace separation | S11 | per-namespace gates; joint merges need both parties |
| 59 | Graceful degradation under overload | S12 | owner-edited shedding policy; gates never shed |
| 60 | Shutdown and handoff ritual | S12 | boot-time review of the handoff note |
| 61 | Real-time correction learning | S13 | one-word confirmation before acting on a correction |
| 62 | Fleeting-thought capture | S11 | never leaves the box or enters a draft without explicit promotion |
| 63 | High-stakes conversation prep | S13 | dossier is a draft; debrief owner-initiated |
| 64 | Energy and productivity rhythm modeling | S13 | model visible and editable; never acts without confirmation |
| 65 | Cross-lingual coherence | S13 | draft language visible and overridable before send |
| 66 | Accountable witness | S13 | opt-in per decision category; retrievable only by the namespace owner |
| 67 | Scenario simulation before commitment | S13 | advisory only; every run logged with inputs |
| 68 | The road not taken | S13 | entries only on explicit flag; readable and erasable by the owner alone |
| 69 | Semantic diffing of drafts | S13 | diff attached to every revision; accept or reject per change |
| 70 | Interruptibility contract | S10 | manual override any time; transitions logged |
| 71 | External trigger monitoring | S11 | watchlist entries confirmed; triggers become draft tasks |
| 72 | Cold-start bootstrapping | S11 (parents: 26, 51) | no outward use until the owner confirms the initial model |

### Why each item exists (read with each item's spec)
Each paragraph is the intent the implementing agent must keep when it makes trade-offs the spec does not cover.

- **0 The Sovereignty Loop.** Lar gets more useful only by acting more. Acting without a human gate turns an assistant into an unaccountable actor. The loop makes "more capability" and "more control" the same move.
- **1 Tailnet bridge, scoped exposure and edge hardening.** The owner should reach Lar from every device without opening anything to the internet. The repo showed two silent exposures: Docker ports bypass UFW, and the `ollama.*` vhost has no auth. Both close here, because a gate on a leaky edge is not a gate.
- **2 Multi-provider LLM auth.** No single provider should own Lar. Keys are added by the owner and scoped per surface, so one leaked key costs one surface, not the house.
- **3 Ollama in the LiteLLM routing table.** Private work must be able to stay on the machine. One routing table means "local only" is a property the router enforces, not a habit.
- **4 Tool and connector registry.** Lar can only be governed if every tool declares what it touches and how bad a mistake would be. Unknown tools are denied because "route by default" was the verified hole.
- **5 Connectors with intent.** Connectors draft but never send, and propose but never book: prepare, don't execute. Zero trust towards Lar's own enthusiasm.
- **6 Partial-results protocol.** Long tool calls should be visible and cancellable while they run, not black boxes that end in a surprise.
- **7 No-dead-air streaming.** Silence reads as failure. A visible signal within 300 ms keeps the owner in control of a running turn.
- **8 Progressive cards and live activity thread.** One place where work becomes visible and decisions are taken: Confirm, Edit or Dismiss, never hidden in chat scrollback.
- **9 Dashboard as push surface.** Lar needs a home surface the owner controls (tailnet only, owner only) instead of pushing through third-party channels.
- **10 Motion as meaning.** Animation is information about state, not decoration. Anything else is noise that hides what needs attention.
- **11 Compounding memory.** The assistant should get better every week without forgetting why it believes something. Versioned supersession keeps history auditable: what Lar believed and when.
- **12 Feedback loop: edits teach.** The owner's corrections are the highest-quality training signal and should not be wasted. Lessons stay proposals until they prove consistent.
- **13 Identity continuity.** A conversation that starts in voice and ends on the dashboard is one conversation with one person. Linking identities is sensitive, so the owner confirms each link.
- **14 Scheduler and cost-aware interruption judgment.** Proactivity without judgment is spam. Every push must be worth the owner's attention and its cost.
- **15 Deadline extractor.** Deadlines hide in messages. A deadline marked hard changes Lar's behaviour (urgency override), so only the owner can mark one hard.
- **16 Deep-work mode.** Important work needs lead time. Lar starts early in the background and surfaces only when a draft or a question is ready.
- **17 Character.** Lar needs a stable, designed personality: personality is the default, and the owner's calibration overrides it.
- **18 Outward voice.** Drafts in the owner's voice must come from what the owner actually sent, never invented. Opt-in, because it reads private mail.
- **19 Per-relationship personas.** A base character plus per-context deltas inferred from relationship-graph edges, learned only from what the owner actually sent to that person. Lar writes to the board differently than to a friend, as the owner does.
- **20 Self-critique.** Lar reviews its own drafts against sources before the owner has to.
- **21 Standing process.** Some work is ongoing (follow-ups, monitoring). A visible, cancellable queue keeps it from becoming invisible background behaviour.
- **22 Eval harness and replay.** "Better" must be measured on the owner's real situations, including permanent regression suites for prompt injection, stale data, spoofed provenance, abstention and values drift. It is also where the self-improvement loop lives: failures become generic patches proposed as draft PRs.
- **23 Activity log and failure taxonomy.** Every action in plain language, with a named failure class, so the owner can audit and Lar can learn where it struggles.
- **24 Draft-then-confirm.** Lar writes, explains, leaves the result in a review folder, and the owner sends. This is zero trust by default; autonomy is the exception, never the rule.
- **25 Trust calibration.** Confidence must be honest. It is expressed in wording (and in prosody only if a voice output surface is added later; none exists today), selective by stakes, and calibrated against outcomes. Personality is the default; calibration overrides it.
- **26 Ten-minute onboarding.** If first value takes an afternoon, Lar never gets used. Every step explains and asks.
- **27 Coding agents as tools.** Cursor and Claude Code are strong coding agents. They run as official CLIs because routing subscription credentials through a proxy is prohibited. They are owner-initiated, and their output is a PR.
- **28 Update and migration safety.** Lar's state is the owner's memory. A bad migration must be reversible and tested on a real snapshot first, with the same discipline as database migrations.
- **29 Lar as sysadmin.** A full disk at 3 am should produce a ranked, reasoned purge list for approval, not a crash and not a silent deletion.
- **30 Privilege boundaries.** Lar must never hold more power than its tier, and the OS must enforce it, not Lar's goodwill. The tiers live in a file Lar cannot modify, reviewed like code.
- **31 Self health monitoring.** Lar should notice and explain its own degradation (resource spike, bad connector or slow upstream) before the owner does, and feed that back into its evals.
- **32 Structured dissent.** A good assistant disagrees when it should, once, with reasons and two paths, never blocking and never nagging. The record of who was right teaches Lar the owner's real risk tolerance.
- **33 Urgency override.** At a hard deadline, shipping the best version on time beats a perfect version late. Imperfection is documented, not hidden, and reviewed after sending.
- **34 Privacy-compliant delivery.** Files the owner shares should stay on infrastructure the owner controls, behind expiring links. When that is not possible, Lar prepares everything and the owner forwards it through their own encrypted channel.
- **35 Privacy network.** Every outbound request leaves a fingerprint. Lar should reason about the network like disk and budget, and say when a provider forces unprotected traffic.
- **36 Circadian and quiet-hours awareness.** Deep work at 3 am is fine; pings are not. The owner's sleep and contacts' local time are first-class scheduling inputs.
- **37 Truth filter on intake.** Lar acts on what it reads, so it must check who really sent it, whether it is still true, and whether an independent source agrees before acting.
- **38 Budget-aware scheduling.** Subscriptions burn weekly and APIs bill monthly. Lar should pace itself so the owner never meets a surprise bill or an exhausted plan at the worst moment.
- **39 Quiet-hours compute bias.** Night is the cheapest time to think: heavy work goes local or batch, and cloud budget is reserved for waking hours, when latency matters.
- **40 Convergent live model routing.** Choosing a model is an optimization over quality per franc, hardware, budget, quiet hours and urgency, solved for every call. LiteLLM's static config is only the executor of that decision.
- **41 Shared-space authorship boundary.** Others must never be misled about who is speaking. Lar watches and prepares in shared spaces but never speaks as the owner where others can reply.
- **42 Standing delegation.** Some low-stakes actions (RSVPs, invite acks, receipt filing) are not worth a confirmation each time. Pre-authorized, revocable, audited patterns are the explicit exception to draft-then-confirm.
- **43 Learned model selection.** The best model for the owner's work should be learned from the owner's own outcomes, with public leaderboards as priors only. Changes land through a PR the owner reviews.
- **44 Transparency about limits.** "I don't have enough context" is better than plausible filler. Lar must also say when its model of the owner is wrong.
- **45 The values file.** A few lines the owner wrote (your time, your privacy, your judgment) that Lar reads but cannot change. It is the checkable form of the Sovereignty Loop: drift against it is measured.
- **46 Air-gapped recovery mode.** When everything else may be compromised, recovery must depend on nothing that can be compromised: three fixed actions on a read-only volume, triggered by a human at the console.
- **47 Compromise detection.** A compromised Lar cannot be trusted to report itself. Detection is done by something that is not Lar and freezes instantly on unambiguous signals.
- **48 Pi-hole as detection choke point.** All DNS already flows through Pi-hole, so it is the cheapest tripwire for a connector reaching somewhere new.
- **49 systemd as isolation layer.** The floor must outlive Docker. Floor units and the vector store run outside the container stack, so a broken or hostile Docker cannot take them down.
- **50 PWA wrapper.** The owner should reach Lar like an app on every device without trusting an app store or a third-party push relay with content. The PWA is a window, not an engine: iOS gives it no background execution, so the VM-side scheduler stays the real engine and the PWA only shows and gates what it decides.
- **51 Conversational data-source onboarding.** The hardest moment for a personal assistant is when a new user has to become a sysadmin to add their first account. Lar should ask, test in a sandbox, show what it can see, and propose a connector with its tier, so adding a source is a conversation and still a decision the owner takes.
- **52 Connector manifest in portable state export.** Connectors Lar learned through conversation are part of who it is, not just plumbing. The fact that it pulls from the university portal at a given tier should travel with the memory chains and persona deltas, without the secrets travelling too.
- **53 Data-classification layer.** Trusted is a policy decision, not a guarantee. Every piece of context needs a tag before it leaves the box, so a cloud model that does not need bank details gets a redacted version, a local model gets the real thing, and secrets never leave. A source that keeps pushing sensitive data is itself a signal the truth filter should hear.
- **54 Physical document lifecycle.** Physical documents do not update themselves. The lease, the prescription and the warranty card matter at a predictable moment, and the assistant that already watches the calendar should know where the paper lives before it is needed.
- **55 Environment-aware restraint.** Some networks are not yours to explore. On a hospital, corporate or guest network Lar should be as quiet as the tailnet tunnel allows, without being asked each time, and data that came from such a place should never go anywhere not cleared for it.
- **56 Location-aware context.** Where the owner is changes what is worth preparing: work at the office, family at home, near silence in a waiting room. Space should be one more input to the circadian and register logic, so behaviour stays coherent without configuring every place.
- **57 PWA location push.** Location is among the most revealing data there is, so it has to be an explicit grant that fits the Sovereignty Loop. Because iOS suspends background geolocation, Lar must act on the last known state plus a short staleness window, not on guesses.
- **58 Multi-user namespace separation.** A household is several sovereign people, not one owner with guests. Each person's memory, persona and relationships must stay theirs, shared things must be explicitly joint, and a shared device must never leak one person's context to another.
- **59 Graceful degradation under overload.** When CPU, memory or budget run dry, something has to give, and the owner should decide in advance what that is. The gates and the conversation must be the last things standing, because an overloaded assistant that silently drops a gate is worse than a slow one.
- **60 Shutdown and handoff ritual.** A restart should never erase what Lar was in the middle of, and never hide it either. Finishing or pausing work, writing down what was mid-thought, and explaining each resume or abandon on boot makes every shutdown as reviewable as a dissent.
- **61 Real-time correction learning.** Being corrected and then repeating the mistake three turns later is the fastest way to lose trust. A correction should change behaviour immediately and persist with history, but Lar confirms its reading before acting, because a misheard correction is a new mistake.
- **62 Fleeting-thought capture.** Half-formed thoughts are valuable precisely because they are unfiltered. Lar should catch them instantly and leave them alone, with no auto-organizing and no reuse, until the owner decides one is worth something.
- **63 High-stakes conversation prep.** Interviews, salary talks, medical appointments and contract negotiations are where preparation pays most and where the owner must speak for themselves. Lar should arrive with known facts, open questions, positions and fallback ranges, and then stay out of the room.
- **64 Energy and productivity rhythm modeling.** The owner's best hours show in their own writing: length, decision speed, error rate. A model of that rhythm helps schedule deep work and interruptions, but it is the owner's mirror, not Lar's lever, so it observes and suggests and never commands.
- **65 Cross-lingual coherence.** The owner is the same person in German and English. Persona, registers and memory must not split by language, so Lar translates intent and carries each relationship's register across languages instead of translating words.
- **66 Accountable witness.** For decisions that matter, the owner should be able to show later what information was available, what was recommended, what they chose and what dissent was raised. That needs a signed record built from what Lar already logs, owned only by them.
- **67 Scenario simulation before commitment.** Before a commitment, a quick look at two or three likely outcomes and the worst branch is often worth more than a long analysis. It stays advice: the owner decides, and the log shows what the simulation saw.
- **68 The road not taken.** Settled questions get re-litigated when nobody remembers why an option lost. A journal of seriously considered alternatives, with the reason each lost and the condition that would reopen it, lets the owner move on and come back only when the world actually changes.
- **69 Semantic diffing of drafts.** A text diff shows words moving. The owner needs to see meaning moving: which claims were added, softened or dropped, and which requirement or piece of feedback each change answers, so a revision can be reviewed in a minute and not reread.
- **70 Interruptibility contract.** Every surface should agree on one answer to "can the owner be interrupted right now". A machine-readable attention state lets deep work stay deep (one-line summaries queue silently) and lets idle moments get the news at once, and the owner can always overrule it.
- **71 External trigger monitoring.** Obligations change outside the owner's inbox: tax deadlines, insurance terms, visa rules, school calendars. Lar should watch the public sources the owner chose, verify a change independently, and bring a ready task with its impact, never act on an unverified page.
- **72 Cold-start bootstrapping.** A new Lar knows nothing, and an assistant that guesses its way to a model of a person gets it wrong in ways that are hard to see. A short structured interview builds the first memory, persona seed, relationships and quiet hours on purpose, then the owner checks it before anything acts on it. Its parents are item 26 (ten minutes to first value) and item 51 (source intake): 72 bootstraps the model, 26 owns the first-value experience, and 51 owns adding sources.


---
## 0. Ground truth: what exists in dev (verified)

| Area | What the repo actually contains | vs. original inventory |
|---|---|---|
| Control script | `tu-vm.sh` is a 9-line deprecated wrapper that `exec`s `lifeforge.sh` (182 KB, all commands) [V] | Correction |
| LiteLLM | `litellm/config.yaml`: one entry `model_name: "*"` → `openai/*` with `OPENAI_API_KEY`; master key + Postgres DB `litellm`. Service `litellm` 172.20.0.28:4000, no host port, 1G/1CPU, `STORE_MODEL_IN_DB: "True"` [V] | Matches |
| LiteLLM consumers | `helper_index` uses `LITELLM_MASTER_KEY` as its client key, model `LIFEFORGE_CHAT_MODEL` (default `gpt-4o-mini`), plus `/v1/audio/transcriptions` for voice [V]. Open WebUI → LiteLLM link not in compose [U]; S1.1 adds it in compose (§3.1a) | New finding |
| Ollama | Profile `ollama`, `restart: "no"`, CPU-only, limits 2G / 1 CPU, 172.20.0.13:11434, no host port; Open WebUI uses `OLLAMA_BASE_URL` directly [V]; v1.5 removes that link and routes Open WebUI through LiteLLM (§3.1a) | Correction |
| Tailscale | Host tailscaled used as exit node + Pi-hole DNS: `lifeforge.sh` (`get_tailscale_ip`, `enable_exit_node`, `sync-dns`), `helper/uploader.py` reads `tailscaled.sock`, `docs/playbooks/lifeforge-exit-node.md`, `scripts/fix-gluetun-tailscale.sh`. No Serve, no tags/ACL in repo, no Taildrive. `suggestions/website/tailscale-lan-bridge-contract.md` status: proposed [V] | Correction |
| nginx | Publishes 80/443/8443 on all interfaces. `control_allowlist.conf` gates only the lf.lan landing, `/control`, `/status`, `/personal`, `/assistant`, `/vpn`. App vhosts rely on app logins; `ollama.*` has no auth [V] | New finding |
| UFW | `lifeforge.sh` secure/public/lock only add 80/443/53 rules for the LAN /24; nothing for `tailscale0`. Docker-published ports are DNAT-forwarded and never hit UFW INPUT [V] | New finding |
| Redis | `--save "" --appendonly no --maxmemory 256mb --maxmemory-policy allkeys-lru` (docker-compose.yml line 48) [V] | Matters for the bus |
| MCP gateway | `mcp-gateway/app.py` (2,482 lines, FastAPI :9002) + `personal_os.py`. One shared bearer `MCP_GATEWAY_TOKEN`; endpoints `GET /tools`, `POST /call/{tool_name}` (Open WebUI OpenAPI tool server), `POST /invoke`, `GET /openapi-tools.json` (no auth), `/health`, `/admin/reload-node-types`. Tools: 21 `n8n_*` (16 API + 5 `n8n_mcp_*`), 6 `kb_*`, 5 `tasks_*`, 2 `notify_*`, plus AFFiNE via stdio `affine-mcp` [V] | Matches, with holes below |
| Gateway write controls | `_is_write_tool()` hard-coded list; `MCP_WRITE_APPROVAL_REQUIRED` default `false`; if `MCP_WRITE_APPROVAL_TOKENS` is empty, any non-empty token passes; `approvalToken` may come from tool arguments (the model) [V] | New finding |
| Confirmation | `tasks_create/complete/delete` and non-default `notify_publish` require `confirm: true` **as a tool argument** — the model sets it [V] | New finding |
| Supervisor bypass | Any caller holding the shared token can send `X-LangGraph-Supervised: true`, which skips both write approval and supervisor delegation [V] | New finding |
| Unknown tools | A tool name that is not n8n/kb/tasks/notify is forwarded to AFFiNE `call_tool` (route-by-default, not deny-by-default) [V] | New finding |
| n8n | `n8n_run_webhook` with only `path` (no `workflowId`) skips `N8N_ALLOWED_WORKFLOW_IDS`; allowlist default empty = all allowed; `n8n_create_and_activate_workflow` can build and arm arbitrary flows [V] | New finding |
| KB | `kb_*` read tools callable without auth when `KB_PUBLIC_READ_ENABLED=true` (default) for bucket `kb-public`; gateway uses MinIO root credentials `KB_MINIO_ACCESS_KEY=admin` [V] | New finding |
| Stores | Proof, dedupe and DLQ are JSON files rewritten on every append, capped at 20,000 items [V] | Scale limit |
| LangGraph | `langgraph-supervisor/app.py` (322 lines): linear graph requestValidation → toolInvocation → executionVerification → resultNormalization → proofEmission. Verification is **after** execution; KB/tasks/notify verification trusts the tool's own `verified` flag [V] | Matches ("write verification", not pre-approval) |
| MCP servers | `mcp-tools/{playwright,filesystem,fetch,memory}/Dockerfile`, supergateway stdio→SSE on 3000–3003, unpinned `@latest`, no auth, not profile-gated in compose (README says optional) [V]. Playwright `--allowed-hosts *`; filesystem RW on volume `mcp_shared`; memory at `/data/memory.json`. Who connects to them is configured in Open WebUI admin [U] | Mostly matches |
| Helper "Ask" | `/personal/chat` runs its own tool loop (`list_due_tasks`, `mark_task_done`, `list_vault_objects`) directly against Vikunja/MinIO, bypassing the gateway; responses are non-streaming; inbox lives in `/tmp/lifeforge-personal-inbox.json` [V] | New finding |
| open_terminal | Profile `open-terminal`, 172.20.0.17, `OPEN_TERMINAL_API_KEY`, volume `/home/user`, 1G [V] | Matches |
| personal-assistant/ | `vikunja-openid.yml` + `.example` only; Pocket ID under profile `personal-assistant`, Vikunja + ntfy under `personal-os` [V] | Matches |
| Connector catalog | `docs/connectors/catalog.v0.yaml`: vikunja, ntfy (bundled), craft-mcp, mail-to-task (planned), telegram-to-task (stub) [V] | Not in inventory |
| Automations | `n8n-workflows/personal-os/{morning-brief,task-reminder,ingress-webhook-to-task}.json` (07:00 brief, hourly overdue reminder, webhook→task) [V]; cron via `lifeforge.sh ensure_*_cron_job` [V] | Not in inventory |
| Ops and updates | `scripts/safe-update.sh` (pins digests, `pg_dump` of `ai_platform` to git-ignored `backups/`, `--rollback`), `scripts/rollout-gates.sh`, `scripts/extend-disk.sh` (LVM, sudo), `scripts/doctor.sh`, `scripts/daily-checkup.sh` [V] | Matters for 28, 29 |
| Privileges | `scripts/tu-vm-update.sudoers.example` (exact-command NOPASSWD for user `srv`); `helper_index` and `vpn_rotator` mount `docker.sock` [V] | Matters for 30 |
| Monitoring | `monitoring/prometheus.yml` and Grafana datasource exist, but no Prometheus/Grafana service in compose [V] | Matters for 31 |
| MinIO | root user `admin`, ports bound to 127.0.0.1, eight buckets created by `lifeforge.sh`, `sudo rclone mount` under `/mnt/minio`, no ILM, no per-service users [V] | Matters for 29, 34 |
| VPN and DNS | `gluetun` (profile `provider-vpn`, host network, kill-switch, control `:8000`), `vpn_rotator` probing `/v1/publicip/ip`, `lifeforge.sh verify-vpn-egress`; Pi-hole upstream fixed, query logging off [V] | Matters for 35 |
| Qdrant | `qdrant` service in compose at 172.20.0.12, used by Open WebUI as its vector DB [V]; item 49 moves it to `qdrant.service` with a `legacy-qdrant` compose profile kept for rollback | Matters for 49 |
| Host floor | No systemd units, auditd rules, minisign or recovery tooling in the repo; Pi-hole query logging is off [V] | Matters for 46–49 |
| Web app surface | No PWA manifest, service worker, VAPID or push code; `nginx/nginx.conf` sets `Permissions-Policy geolocation=()` globally and caches JavaScript with `expires max`; the TLS cert is self-signed (`openssl req -x509` in `lifeforge.sh`); `./nginx/html` is mounted at `/usr/share/nginx/html` [V] | Matters for 50, 57 |
| Auth and documents | Open WebUI local auth plus optional Pocket ID OIDC (`ENABLE_OAUTH_SIGNUP=false` default); `tika_minio_processor` polls `WATCH_BUCKETS=tika-pipe,n8n-workflows,kb-public` every 10 s with OCR, using MinIO root credentials [V] | Matters for 54, 58 |
| Tests | No unit suite; `scripts/smoke-test.sh`, `scripts/validate_status_full_contract.py`, `scripts/helper-contract-check.sh`, `scripts/langgraph-e2e-smoke.sh`, CI in `.github/workflows/ci.yml` [V] | — |

---

## 1. Build order and dependency graph

```mermaid
flowchart LR
  C0["CONTRACT.0 frozen schemas + VALUES template (0, 45)"] --> S11["S1.1 edge + Ollama aliases + vhost lock (1, 3)"]
  C0 --> MIG["MIG.1 migration runner (28)"]
  C0 --> S91["S9.1 systemd floor + digests (49, 47a)"]
  MIG --> BUS["BUS.1 outbox + lar_bus + lar_core relay"]
  S11 --> S12["S1.2 providers + catalog + hardware profile (2, 40)"]
  S11 --> S14["S1.4 Taildrive (1)"]
  S91 --> S94["S9.4 air-gapped recovery (46)"]
  S12 --> S13["S1.3 agent_runner CLIs (27)"]
  S12 --> S15["S1.5 hardening: DOCKER-USER, binds, drop '*' (1)"]
  S91 --> S93["S9.3 Pi-hole choke point (48)"]
  BUS --> EGR["EGR.1 egress proxy core (35)"]
  EGR --> S85
  BUS --> S21["S2.1 registry + policy + gate + proposals (4, 6, 24)"]
  S13 --> S22["S2.2 connectors with intent (5)"]
  S21 --> S22
  S21 --> S31["S3.1 stream + cards + Live panel (6-10)"]
  S21 --> S41["S4.1 versioned memory (11)"]
  S31 --> S61["S6.1 activity + failure taxonomy + confidence (23, 25)"]
  S41 --> S61
  S41 --> S43["S4.3 edits, identity, character, voice, personas (12, 13, 17-19)"]
  S21 --> S92["S9.2 compromise detection + freeze (47)"]
  BUS --> S92
  S61 --> S51["S5.1 scheduler + interruption + budgets (14, 38)"]
  S61 --> S42["S4.2 truth filter (37)"]
  S42 --> S23["S2.3 authorship boundary + delegation (41, 42)"]
  S61 --> S62["S6.2 dissent + urgency override (32, 33)"]
  S51 --> S52["S5.2 deadlines + deep work + critique + standing (15, 16, 20, 21)"]
  S51 --> S53["S5.3 eval harness + learned selection (22, 43)"]
  S62 --> S63["S6.3 limits + values drift (44, 45)"]
  S51 --> S81["S8.1 self health (31)"]
  S21 --> S83["S8.3 privilege tiers (30)"]
  S53 --> S54["S5.4 circadian + compute bias + live routing (36, 39, 40)"]
  S63 --> S54
  S12 -.-> S54
  S83 --> S82["S8.2 storage stewardship (29)"]
  S83 --> S84["S8.4 delivery links (34)"]
  S84 --> S85["S8.5 privacy network (35)"]
  S85 -.-> S54
  S85 --> S71["S7.1 onboarding (26)"]
  S54 --> S71
  S71 --> S55["S5.5 self-improvement loop (22, via 43 PR path) — last"]
  BUS --> NS1["NS.1 namespaces + identity (58)"]
  S11 --> NS1
  NS1 --> S41
  S21 --> CL1["CL.1 classification + clearance (53)"]
  NS1 --> CL1
  NS1 --> S95["S9.5 sessionwatch (58 leak signal)"]
  S91 --> S95
  S31 --> S101["S10.1 PWA + Web Push (50)"]
  NS1 --> S101
  S22 --> S113["S11.3 conversational source onboarding (51)"]
  CL1 --> S113
  CL1 --> S114["S11.4 fleeting capture (62)"]
  S101 --> S102["S10.2 environment restraint (55)"]
  CL1 --> S102
  S113 --> S115["S11.5 export + connector manifest (52)"]
  S43 --> S115
  S43 --> S131["S13.1 real-time correction (61)"]
  S102 --> S103["S10.3 PWA location push (57)"]
  S51 --> S116["S11.6 physical documents (54)"]
  S22 --> S116
  S52 --> S121["S12.1 shutdown + handoff (60)"]
  BUS --> S121
  S61 --> S132["S13.2 rhythm model (64)"]
  S52 --> S134["S13.4 semantic diffs (69)"]
  S53 --> S135["S13.5 cross-lingual coherence (65)"]
  CL1 --> S54
  S132 --> S54
  S121 --> S122["S12.2 graceful degradation (59)"]
  S81 --> S122
  S83 --> S133["S13.3 accountable witness (66)"]
  S62 --> S133
  S103 --> S104["S10.4 location context (56)"]
  S54 --> S104
  S133 --> S136["S13.6 scenario simulation (67)"]
  S23 --> S137["S13.7 high-stakes prep (63)"]
  S133 --> S137
  S104 --> S105["S10.5 interruptibility contract (70)"]
  S132 --> S105
  S122 --> S105
  S42 --> S117["S11.7 external trigger monitoring (71)"]
  S85 --> S117
  S133 --> S138["S13.8 road not taken (68)"]
  S136 --> S138
  S117 --> S138
  S71 --> S118["S11.8 cold-start bootstrapping (72; parents 26, 51)"]
  S113 --> S118
  S118 --> S55
```

The waves (parallel inside a wave, one sub-agent per section) are listed in §17.1c. This table gives the order and the gate each slice must pass before its dependents start.
| Wave | Slice | Items | Gate before dependents start |
|---|---|---|---|
| 0 | CONTRACT.0 | 0, 45 template | contracts committed with sha256 LOCK |
| 1 | S1.1 tailnet edge + routing | 1, 3 | exposure guard, both compose renders |
| 1 | MIG.1 migration runner | 28 | snapshot-test up/down/up on an empty DB |
| 1 | S9.1 systemd floor + digest manifest | 49, 47a | systemd-analyze verify, bats, signed-lock test |
| 2 | BUS.1 event bus | — | exactly-once relay, replay test, snapshot-test |
| 2 | S1.2, S1.4 | 2, 40 (hardware), 1 | route check, catalog tests |
| 2 | S9.4 recovery mode | 46 | bats for freeze/rotate/restore in a container; no network or Docker dependency |
| 3 | S2.1 registry/policy/gate/proposals | 4, 6, 24 | gate tests, sovereignty check script added and passing |
| 3 | S1.3, S1.5 | 27, 1 | runner allowlist tests; DOCKER-USER script dry run |
| 3 | S9.3 Pi-hole choke point | 48 | dnswatch fixture tests |
| 3 | NS.1 namespaces + identity | 58 | RLS denies cross-namespace reads; merges need every party; switch re-authenticates |
| 3 | EGR.1 egress proxy core | 35 (core) | per-service allowlist fixtures; proxy env present on every Lar service and mcp_* |
| 4 | S3.1 stream + cards | 6–10 | SSE replay, card state machine, reduced-motion lint |
| 4 | S4.1 memory (namespace-keyed from the first row) | 11 | supersession tests; RLS cross-namespace denial |
| 4 | S2.2 connectors with intent | 5 | draft-only connector tests |
| 4 | CL.1 classification + clearance | 53 | secret never reaches a non-local destination; cloud sees placeholders |
| 4 | S9.5 sessionwatch | 58 (leak signal) | systemd-analyze verify, bats |
| 5 | S6.1 activity + confidence | 23, 25 | every failure maps to a class |
| 5 | S4.3 edits, identity, character, voice, personas | 12, 13, 17–19 | persona never invents (fixture), identity link needs confirm |
| 5 | S9.2 compromise detection | 47 | canary decision table, freeze state machine, auditd rule parse |
| 5 | S10.1 PWA + Web Push | 50 | installability checks; header restatement; payload classifier |
| 5 | S11.3, S11.4 source onboarding; fleeting capture | 51, 62 | nothing stored before confirm; captures never in drafts unpromoted |
| 6 | S5.1 scheduler + budgets | 14, 38 | scoring and pacing tests |
| 6 | S4.2 truth filter | 37 | truth suite ≥ 0.95 catch, ≤ 0.05 false quarantine |
| 6 | S10.2 environment restraint | 55 | tighten auto, loosen with confirmation; restricted tags block |
| 6 | S11.5 export + connector manifest | 52 | round-trip with no credentials; connectors restored disabled |
| 6 | S13.1 real-time correction | 61 | confirmation before dependent action; supersession |
| 7 | S2.3 authorship + delegation | 41, 42 | authorship rule cannot be overridden |
| 7 | S6.2 dissent + urgency | 32, 33 | scoring rules; urgency never bypasses the gate |
| 7 | S5.2, S5.3 | 15, 16, 20, 21, 22, 43 | deep-work caps; permanent suites in CI |
| 7 | S10.3 PWA location push | 57 | hospital shift eval 100 % |
| 7 | S11.6 physical documents | 54 | dates are proposals; confirmed reminders carry physical location |
| 8 | S6.3 limits + values | 44, 45 | limits and values eval gates |
| 8 | S8.1 health; S8.3 privilege tiers | 31; 30 | classifier tests; privilege lint |
| 8 | S12.1 shutdown + handoff | 60 | kill/resume tests; commit-class returns as proposal |
| 8 | S13.2, S13.4, S13.5 rhythm; semantic diffs; cross-lingual | 64, 69, 65 | own-writing-only signals; per-change accept; DE/EN parity ≤ 0.1 |
| 9 | S5.4 circadian + routing (calls CL.1 clearance before any cloud route) | 36, 39, 40 | objective fixtures, hysteresis, clearance fixtures |
| 9 | S8.2 storage; S8.4 delivery | 29; 34 | scoring/exclusion; link expiry and revocation |
| 9 | S12.2 graceful degradation | 59 | shed order and hysteresis; never_shed CI check |
| 9 | S13.3 accountable witness | 66 | key unreadable by lar_core; chain + anchor verify |
| 10 | S8.5 network | 35 | policy table, hold behaviour |
| 10 | S10.4 location context | 56 | place fixtures; fallback without location |
| 10 | S13.6, S13.7 simulation; high-stakes prep | 67, 63 | no apply path; clearance on inputs; never attends |
| 11 | S7.1 onboarding | 26 | dry run in CI; under 10 minutes on a clean `.env` |
| 11 | S10.5 interruptibility contract | 70 | transition table; day-long fixture |
| 11 | S11.7 external trigger monitoring | 71 | no task without an independent source |
| 12 | S11.8 cold-start bootstrapping (parents: S7.1 for 26, S11.3 for 51) | 72 | no outward use before confirm; rollback |
| 12 | S13.8 road not taken (v1.6: moved from wave 11 so S11.7's watchlist is merged) | 68 | reopen triggers; erase leaves only the tombstone |
| 13 | S5.5 self-improvement loop | 22 (component) | strip check; draft PR only; all suites green |

The brief's order holds: bridge, then registry, then memory, then scheduler and surfacing. Changes:
- Contracts are frozen first (wave 0).
- MIG.1 runs in parallel with the bridge, before any Lar state.
- The floor (S9) starts in wave 1 because it depends on nothing in Lar.
- Policy-shaping items (37, 41, 42, 32, 33, 44, 45) land before compute and host stewardship.
- Host stewardship follows the trust layer.
- v1.4: namespaces (NS.1, wave 3) land before memory (S4.1, wave 4), so memory is keyed by namespace from the first row; the contract change goes into CONTRACT.0 (§2.3a).
- v1.4: classification (CL.1, wave 4) lands before environment restraint (55), location (57), capture (62), onboarding (51) and before live routing expands cloud use (S5.4, wave 9).
- v1.4: the PWA (50) follows the dashboard push surface (S3.1); onboarding (51) and export (52) follow the registry and connectors; the shutdown ritual (60) follows the bus and the scheduler; cold-start bootstrapping (72) follows both of its parents, 26 (S7.1) and 51 (S11.3).
- The self-improvement loop is last (now wave 13), because it learns from everything else.

---

## 2. Cross-section contract: the Lar event bus (v1)

### 2.1 Changes from v0 (as published on the Page)
1. **Postgres outbox is the source of truth.** The stack Redis has persistence off and `allkeys-lru` eviction [V], so a stream key could be evicted under memory pressure. Producers insert into `lar.events` in Postgres; a relay publishes to Redis.
2. **Dedicated `lar_bus` Redis** [N] (`--appendonly yes --maxmemory 192mb --maxmemory-policy noeviction`, container limit 256 MB, §10.3c) for fan-out only. The existing Redis is untouched.
3. Tool namespace renamed `lar.tool.*` → **`lar.agent.tool.*`**; added `lar.budget.*`, `lar.model.*`, `lar.agent.proposal.*`.
4. Added `failure` block (class + retryable) and optional `budget` block.
5. `content_trust` added to `privacy` so tool output is always marked untrusted.

### 2.2 Envelope (JSON Schema, abbreviated)
```json
{
  "$id": "lar://schemas/envelope/1",
  "type": "object",
  "required": ["specversion","id","type","source","time","namespace","actor","privacy","data"],
  "properties": {
    "specversion": {"const": "lar.1"},
    "id": {"type": "string", "description": "ULID"},
    "type": {"type": "string", "pattern": "^lar\\.[a-z_]+(\\.[a-z_]+){1,4}$"},
    "source": {"type": "string", "examples": ["lifeforge://vm/mcp_gateway"]},
    "subject": {"type": "string", "pattern": "^[0-9A-Za-z_:./-]{1,128}$", "description": "v1.8: an id or lar:// ref only, never text"},
    "namespace": {"type": "string", "description": "item 58: person or joint:<id> namespace; consumers load only the active one"},
    "time": {"type": "string", "format": "date-time", "description": "UTC"},
    "seq": {"type": "integer", "description": "monotonic per correlation.run_id"},
    "correlation": {"type": "object", "properties": {
      "run_id": {"type": "string"}, "call_id": {"type": "string"}, "parent_id": {"type": ["string","null"]},
      "causation_id": {"type": ["string","null"]}, "conversation_id": {"type": ["string","null"]}, "thread_id": {"type": ["string","null"]}}},
    "actor": {"type": "object", "required": ["kind"], "properties": {
      "kind": {"enum": ["lar","user","system","device","agent_runner","scheduler"]},
      "principal": {"type": "string", "examples": ["tailnet:you@example.com"]},
      "device": {"type": "string"}, "surface": {"enum": ["chat","dashboard","voice","ntfy","api","scheduler"]}}},
    "idempotency_key": {"type": "string"},
    "privacy": {"type": "object", "required": ["class"], "properties": {
      "class": {"enum": ["local_only","tailnet","cloud_ok"]},
      "sensitivity": {"enum": ["public","personal","sensitive","secret"]},
      "tags": {"type": "array", "items": {"type": "string", "pattern": "^(restricted|pii):[a-z_]+$"}},
      "content_trust": {"enum": ["trusted","untrusted"]},
      "pii": {"type": "array", "items": {"type": "string"}},
      "redact_paths": {"type": "array", "items": {"type": "string"}}}},
    "trust": {"$ref": "lar://schemas/confidence/1"},
    "failure": {"type": "object", "properties": {"class": {"$ref": "lar://schemas/failure_class/1"}, "retryable": {"type": "boolean"}, "detail": {"type": "string", "pattern": "^[a-z0-9_.:-]{1,64}$", "description": "v1.8: a label code; tool error text goes to lar.call_parts via data_ref"}}},
    "budget": {"type": "object", "properties": {"route": {"type": "string"}, "cost_eur": {"type": "number"}, "envelope_id": {"type": "string"}}},
    "ui": {"type": "object", "properties": {"card_id": {"type": ["string","null"]}, "render": {"enum": ["progressive","log_only","silent"]}, "priority": {"enum": ["low","normal","interrupt"]}}},
    "data_schema": {"type": "string"},
    "data": {"type": "object", "description": "v1.7: content-free; validated against the per-type data schema (additionalProperties false)"},
    "data_ref": {"type": ["string","null"], "pattern": "^lar://[a-z_]+/[0-9A-Za-z_-]+(#[0-9A-Za-z_.-]+)?$", "description": "v1.7: pointer to the content in its owning store, encrypted under that record's key; never inline content"}
  }
}
```

**Content rule (v1.7, frozen; fixes "events never carry erasable content"):** an event's `data` may hold only identifiers (`*_id`), hashes (`*_hash`), enums, numbers, booleans, timestamps, tool and rule names, failure classes, label codes from the frozen catalog `docs/lar/contracts/labels.yaml`, and `data_ref`s. Text produced by a person, a model or a tool (arguments, previews, results, partial output, titles, bodies, statements, messages, transcripts, log lines) never enters `lar.events` or the Redis stream. It lives in its owning store under that record's key (`lar.proposals`, `lar.call_parts`, `lar.memory_records`, `lar.captures`, …) and is reached by `data_ref = lar://<store>/<id>[#part]`, resolved by the reader under its own namespace and RLS. So erasing the record (shredding its key) leaves no readable copy in `lar.events`, Redis or the event backups. Enforcement: every per-type data schema under `personal-assistant/lar/schemas/events/` has `additionalProperties: false`, and `tests/contracts/test_event_content_free.py` fails on any string property that is not an `enum`, a `pattern`-constrained id/hash/ref, or a label code, and on any property named `content`, `text`, `title`, `body`, `message`, `preview`, `statement`, `transcript` or `summary`. Every event fixture is validated against its type schema. **v1.8:** `lar_bus.publish()` also validates `data` against the type's `data_schema` at runtime and refuses the event if it fails (fail closed; for a commit this is the "event insert failed → deny" path). `subject` and `failure.detail` are pattern-constrained ids and label codes.

### 2.3 Type namespace
| Prefix | Owner | Types |
|---|---|---|
| `lar.infra.*` | S1 | `route.selected`, `route.fallback`, `route.blocked`, `provider.health`, `exposure.changed`, `device.seen` |
| `lar.agent.tool.*` | S2 | `call.requested`, `call.decided`, `call.started`, `call.progress`, `call.partial`, `call.artifact`, `call.log`, `call.completed`, `call.failed`, `call.cancelled` |
| `lar.agent.proposal.*` | S2 (reused by S6) | `created`, `confirmed`, `rejected`, `expired`, `executed` |
| `lar.agent.run.*` | S2/S3 | `started`, `step`, `finished` (agent turn, and agent_runner CLI runs) |
| `lar.ui.*` | S3 | `card.opened`, `card.updated`, `card.settled`, `card.needs_you`, `thread.appended` |
| `lar.memory.*` | S4 | `record.proposed`, `record.committed`, `record.superseded`, `record.retracted`, `edit.learned`, `edge.updated` |
| `lar.sched.*` | S5 | `trigger.fired`, `interrupt.scored`, `delivery.sent`, `task.queued`, `task.done`, `deepwork.progressed`, `critique.raised` |
| `lar.budget.*` | S5 | `spend.recorded`, `pacing.changed`, `envelope.exhausted` |
| `lar.model.*` | S5 | `shadow.result`, `selection.promoted` |
| `lar.trust.*` | S6 | `confidence.signalled`, `calibration.updated`, `weak_spot.annotated` |
| `lar.onboard.*` | S7 | `step.completed`, `first_value.reached` |
| `lar.ops.*` | S8 | `migration.{planned,snapshot_tested,applied,rolled_back,failed}`, `storage.{scanned,pressure,discovered,mounted,purge_proposed,purged,tiered}`, `privilege.{requested,executed,denied}` |
| `lar.health.*` | S8 | `anomaly`, `diagnosis.opened`, `diagnosis.updated`, `diagnosis.closed` |
| `lar.delivery.*` | S8 | `link.created`, `link.viewed`, `link.expired`, `link.revoked`, `fallback.prepared` |
| `lar.net.*` | S8 | `request.classified`, `path.changed`, `provider.unprotected`, `policy.held` |
| `lar.intake.*` | S4 | `received`, `scored`, `quarantined`, `claim.verified`, `claim.refuted`, `claim.expired` |
| `lar.values.*` | Principle/S6 | `loaded`, `changed`, `drift.scored` |
| added in v1.2 to existing prefixes | S2/S5/S6 | `lar.agent.authorship.blocked`, `lar.agent.lane.*`, `lar.agent.delegation.*`, `lar.model.route.decided`, `lar.sched.circadian.updated`, `lar.sched.delivery.deferred`, `lar.sched.urgency.*`, `lar.budget.reserve_breach`, `lar.trust.dissent.*`, `lar.trust.context_insufficient`, `lar.trust.model_mismatch` |
| added in v1.3 | S5/S6 | `lar.model.selfimprove.{case_opened,patch_proposed,rejected,merged_by_owner}` (§7.17), `lar.trust.review.decision_echo.{passed,failed}` (runtime review, §17.1a) |
| not on the bus (by design) | S9 floor | floor alerts go to the root-owned append-only `/var/log/lar-floor/alerts.jsonl` (§11.3), and Lar can only read a mirrored copy, so a compromised Lar cannot suppress them |
| added in v1.4 | S10–S13 | `lar.ui.pwa.*`, `lar.env.*`, `lar.ctx.place.*`, `lar.ctx.location.*`, `lar.attn.*`, `lar.ns.*`, `lar.class.*`, `lar.onboard.source.*`, `lar.export.*`, `lar.artifact.*`, `lar.capture.*`, `lar.watch.*`, `lar.bootstrap.*`, `lar.ops.load.*`, `lar.ops.shutdown.*`, `lar.ops.boot.*`, `lar.memory.correction.*`, `lar.prep.*`, `lar.rhythm.*`, `lar.lang.*`, `lar.witness.*`, `lar.sim.*`, `lar.road.*`, `lar.draft.diff.*` |

### 2.3a v1.4 contract amendments, v1.5 interfaces and v1.6 contracts (frozen in CONTRACT.0)
Items 50–72 were added before the marathon run starts, so their contract changes go straight into CONTRACT.0 (wave 0):
- **Envelope (item 58, item 53):** `namespace` is required; `privacy.sensitivity` gains `sensitive` (`public < personal < sensitive < secret`); `privacy.tags` carries `restricted:<env>` (55/57) and `pii:<kind>`.
- **Tables:** every table with personal state has `ns text NOT NULL` with Postgres row-level security from its first migration, including `lar.events`, `memory_records`, `identities`, `relationship_edges`, `proposals`, `activity` and all v1.4 tables. Qdrant collections are `lar_memory__<ns>`.
- **New frozen schemas:** `attention/1` (70), `handoff/1` (60), `export-connector/1` (52), `witness/1` (66), `semantic_diff/1` (69), `prep_dossier/1` (63), the classification span tag (53).
- **v1.5 frozen interfaces (CONTRACT.0, read-only for every slice; contract tests in `tests/contracts/`):**
  - `llm.call(ns, purpose, route_hint, messages, spans) -> {text|stream, route, clearance_decision}` in `lar-core/llm.py` (platform-owned stub in BUS.1): the **only** way any Lar code calls a model. It calls the registered `clearance` stage (`classify.check(spans, destination)`, resolved from the stage registry below, never imported directly) before any non-local route. Until CL.1's stage file is loaded, the placeholder returns `local_only` for everything (fails closed to `lar-local`). Consumers: S3.1 dispatcher, S4.3 lessons, S5.2 critique, S6.2 dissent rubric, S13.x, agent_runner job uploads (§3.3). The LiteLLM pre-call hook (§3.1a) applies the same check to Open WebUI and helper traffic.
  - `attention.enqueue(ns, item, deliver_after?) / attention.release(ns) / attention.state(ns) -> attention/1`: table `lar.attention_queue` built by **S3.1 (wave 4)** with a stub `state()` (manual override, else `idle`); S10.5 (wave 11) replaces only the inference.
  - `deepwork.stop(job_id, reason) -> {state, draft_ref, checkpoint_id}` and the `deadline.hard` field on scheduler jobs: S6.2 (wave 7) codes against a contract fake; S5.2 (same wave) implements it; the integration pass after wave 7 runs the contract test against the real S5.2.
  - **Identity (v1.6, one scheme everywhere; v1.7 adds `act` and `amr`):** `X-Lar-Identity: v1.<b64url(payload)>.<b64url(sig)>` with payload `{sub, ns, joint[], iss, aud, iat, exp, jti, amr?, act?}` (exp ≤ 60 s after iat, `jti` single use per audience) and an Ed25519 signature by the issuer; `X-Lar-NS` must equal `payload.ns`. Verifiers (`lar_core`, `mcp_gateway`) hold only public keys (`/run/secrets/lar_identity_pub/<iss>`). Issuers:
    - `iss=edge`: minted only by `mcp_gateway` `GET /auth/edge`, which nginx calls through `auth_request` for every human request on the dashboard/PWA paths. nginx receives those requests only from the Serve sidecars on the internal `lar_edge` network (Tailscale identity header) or from the existing LAN control allowlist (mapped to the system owner with `amr: lan`; Serve requests get `amr: tailnet`). The edge signing key exists only in `mcp_gateway`. `sub` is a human principal. **v1.7:** an `amr: lan` token can read, chat and confirm tier-0/tier-1 proposals only; confirming a tier-2 host action or an external/irreversible commit needs `amr: tailnet` (tailnet identity) or a Pocket ID passkey step-up (`amr: lan+passkey`), so source IP alone never approves a tier-2 action.
    - `iss=owui`: minted only by `mcp_gateway` for Open WebUI tool calls, from Open WebUI's forwarded user header, accepted only together with Open WebUI's own credential (its tool-server token or its LiteLLM virtual key). Human `sub`, but **never accepted for confirming proposals**. (`/lar/v1/route/check` mints no token; see Route check below for its caller authentication.)
    - `iss=svc:<service>`: each Lar service signs its own service calls with its own key; `sub` must be `svc:<service>`; verifiers reject a human `sub` from a service issuer. Service keys (v1.7): `svc:lar_core`, `svc:mcp_gateway`, `svc:langgraph_supervisor`, `svc:litellm` (route/check and its run hooks' bus events), `svc:n8n` (bus ingestion and gateway calls), `svc:lar_egress` (bus ingestion only), each a compose secret readable only by its own container.
    - **Acting human (`act`, v1.7):** a relayed call keeps the human it acts for. `act = {sub, origin_iss, origin_jti, scope, exp}`, where `scope` is `turn`, `delegation:<grant_id>` (item 42, a row in `lar.delegations`) or `schedule:<trigger_id>` (an owner-confirmed trigger, autonomy level 1). Only `svc:lar_core`, `svc:langgraph_supervisor` and `svc:mcp_gateway` tokens may carry `act`. For `scope: turn`, `origin_jti` must be a verified `edge`/`owui` token: for `mcp_gateway`, the token on the very request it forwards (for example a memory tool call to `lar_core`); for `lar_core` and the supervisor, the token recorded when the run started (`origin_jti` in the `lar.agent.run.started` event and the run's in-memory context), and `act.exp` may not exceed the run's deadline. **v1.9:** both cases are checked by `lar.act_scope_valid` (below): a gateway-originated turn passes through the verified-origin record in `lar.origin_jti`, a dispatcher run through its run-start event. For `delegation:`/`schedule:`, the verifier checks that the grant or trigger exists, is active and belongs to `act.sub`'s namespace. Policy evaluates ownership, autonomy level and `owner_stated` authority against `act.sub` (falling back to the service `sub`, which owns nothing). `act` **never** satisfies a confirmation: `POST /proposals/{id}/confirm` still requires a direct `iss=edge` token. Contract test cases: act from a non-relay issuer, act with an unknown or expired origin jti, act with a revoked grant, act used to confirm (all rejected).
    - **Relayed calls and the supervisor callback (v1.8; fixes confirmed actions being rejected):** every relay sends a signed `svc:` token with `act`; no relay relies on the legacy path.
      - *Supervisor callback:* when `lar_gate.enforce()` has decided a call (decision `allow`, or a confirmed proposal executing with its `sk_confirm` approval record, or, v1.9, only in `shadow` mode, a pre-Lar legacy commit that executes as `shadow_would_deny`, with `act: null`) and the tool is supervisor-delegated [V mcp-gateway/app.py L1019–1029, L2287–2293], `mcp_gateway` stores a single-use **delegation ticket** in process: `{request_id, tool, arguments_hash, ns, decision_id, act, proposal_id|null, exp = now + LANGGRAPH_SUPERVISOR_TIMEOUT_SECONDS + 5 s}`. `mcp_gateway` runs one uvicorn process [V mcp-gateway/Dockerfile CMD]; a static test fails if `--workers` is added without moving tickets to Postgres. It then calls `/execute` with an `iss=svc:mcp_gateway` token (aud `langgraph_supervisor`) whose `act` is the verified origin: for a direct call, the caller's own `edge`/`owui` token (`scope: turn`, `origin_jti` = that token's jti); for a confirmed proposal, the confirming `iss=edge` token; for a relayed call, the incoming `act` unchanged.
      - The supervisor verifies that token with `svc:mcp_gateway`'s public key. When it re-invokes `POST /invoke` [V langgraph-supervisor/app.py L144–163], it sends its own `iss=svc:langgraph_supervisor` token (aud `mcp_gateway`, same `act`, same `X-Lar-NS`, key mounted by `compose/lar/s2.yml`) plus `X-Lar-Internal-Sig`. The gateway accepts the callback only when the token, the marker and an unexpired, unused ticket all match on `request_id`, `tool`, `arguments_hash` and `act.origin_jti` (v1.9: for a shadow legacy ticket, `act` is null on both legs and must be null on the callback). It consumes the ticket and runs the execution leg under the original decision: no second policy evaluation, no new proposal, no legacy path. **v1.9:** the callback's `act` is validated only by byte-for-byte equality with the `act` stored in the ticket (which the gateway verified when it decided the call, for a confirmed proposal from the confirming `iss=edge` token). It is not re-scoped through `lar.act_scope_valid`, so a valid callback cannot be rejected by the scope check. A callback without a matching ticket gets 403 `POLICY_DENIED` and is never treated as a legacy call. So confirmed external or irreversible actions on supervisor-delegated tools run in enforce mode, and nothing else can use the callback.
      - *Lar's own relays* all sign through the platform helper `lar-core/identity.py` `sign_svc(aud, ns, act)` (BUS.1):
        - **Dispatcher entry point (v1.9, frozen; fixes delegated runs that could not carry their scope):** every run, whoever starts it, starts through `start_run(ns, act, origin) -> run_id` in `lar-core/dispatcher.py`. S3.1 builds it; the signature is frozen in CONTRACT.0, and a contract fake with the same signature lets S5.1 and S2.3 test before or without S3.1. `origin` is one of:
          - `{kind: "turn", token}`: the verified `edge`/`owui` token's claims;
          - `{kind: "scheduler", trigger_id, event_id}`;
          - `{kind: "delegation", grant_id, event_id}`.
          The caller passes `act = {sub, exp}`. The **dispatcher derives the rest from `origin` and signs every call of the run with it** through `sign_svc()`:
          - `turn` → `scope: turn`, `origin_iss` = token `iss`, `origin_jti` = token `jti`;
          - `scheduler` → `scope: schedule:<trigger_id>`, `origin_iss: "schedule"`, `origin_jti` = the `lar.sched.trigger.fired` event id;
          - `delegation` → `scope: delegation:<grant_id>`, `origin_iss: "delegation"`, `origin_jti` = the triggering event id.
          `act.exp` is capped at the run's deadline. A caller-supplied `scope`, `origin_iss` or `origin_jti` is rejected (`ValueError`), so callers cannot choose their own scope. Before it emits anything, `start_run` calls `lar.act_scope_valid(...)`. For `origin.kind = scheduler` with an unconfirmed (or not-yet-hooked) trigger, `start_run` starts the run without `act`. Its calls are signed as plain `svc:lar_core`, so commit-class calls become proposals or are denied by policy. Refuse to start only for `turn` and `delegation` origins whose scope fails. A refused turn or delegation returns `{refused: scope_invalid}` and starts no run. `lar.agent.run.started` records `origin_kind`, `origin_ref` (token jti, trigger id or grant id) and `origin_jti`.
        - the S3.1 dispatcher's own chat turns call `start_run(ns, {sub, exp}, {kind: "turn", token})`;
        - the S5.1 scheduler starts each scheduled task with `start_run(ns, {sub: trigger.confirmed_by, exp}, {kind: "scheduler", trigger_id, event_id})`. Its calls then carry `scope: schedule:<trigger_id>` (`act.sub` = the owner who confirmed the trigger);
        - S2.3's delegation executor starts each delegated run with `start_run(ns, {sub: grant owner, exp}, {kind: "delegation", grant_id, event_id})`. Its calls then carry `scope: delegation:<grant_id>` (`act.sub` = the grant's owner). S2.3 never edits `dispatcher.py`.
        - `act.exp` never exceeds the run's deadline.
      - *Scope verification* is one platform SQL function shared by both verifiers (`lar_core`, BUS.1; `mcp_gateway`, S2.1): `lar.act_scope_valid(scope, sub, ns, origin_jti, act_exp) RETURNS boolean` (v1.9 adds `act_exp`), `SECURITY DEFINER`, created in `001_bus.sql`.
        - **v1.9, verified-origin record (the jti replay cache in Postgres):** whenever either verifier (`lar_core` `identity.py`, BUS.1; `mcp_gateway` `lar_gate`, S2.1) accepts an `iss=edge` or `iss=owui` token, it inserts `(jti, aud, ns, sub, iss, verified_at, exp)` into `lar.origin_jti` (`001_bus.sql`; `ns` + RLS via `lar.ns_visible`; PRIMARY KEY `(jti, aud)`; no content) with `ON CONFLICT DO NOTHING`. A conflict means a replay, and the token is rejected. The Redis set in `lar_bus` stays only as a fast pre-check. `lar.ensure_partitions()` deletes rows older than 24 h.
        - `turn` is valid when **either** (a) a run-start event exists (type `lar.agent.run.started`, same `ns`, same `origin_jti`, run not yet finished), the dispatcher case, **or** (b) `lar.origin_jti` has a row with `jti = origin_jti`, the same `ns`, `sub = act.sub` and `iss` in (`edge`, `owui`), with `now() <= act_exp <= verified_at + 15 min`. Case (b) covers gateway-originated turns: a direct Open WebUI or edge tool call, the memory forwarder's `act` (S2.1 step 10), and the confirming `iss=edge` token of a proposal. 15 min is the confirm-nonce lifetime (§4.4).
        - `delegation:` calls `lar.act_scope_delegation(...)` (S2.3, migration `009`: the grant exists, is active, unexpired and unrevoked, and belongs to `ns` and `sub`). `schedule:` calls `lar.act_scope_schedule(...)` (S5.1, migration `006`: the trigger is enabled and owner-confirmed, with `confirmed_by = sub`). Each is called only if it exists (`to_regprocedure`); otherwise the scope is false, failing closed until the owning slice merges.
        - The supervisor ticket check lives in the gateway only; a ticket-matched callback is checked against the ticket's stored `act` and does not call this function (v1.9).
      - **Contract test** `tests/contracts/test_relay_act.py` (CONTRACT.0, coordinator):
        - in enforce mode, a confirmed proposal on a supervisor-delegated tool executes exactly once through a fake supervisor that re-invokes like the repo's `_gateway_invoke`; an `allow` call does the same;
        - callbacks with no ticket, a reused ticket, a different `arguments_hash`, a different `origin_jti`, an expired ticket or no svc token are denied, and never create a proposal or a legacy audit row;
        - `start_run` with each `origin` kind (turn, scheduler, delegation) produces calls whose token carries the scope derived from `origin` and passes `lar.act_scope_valid`. A caller-supplied scope is rejected, and a turn or delegation origin whose scope is invalid (revoked grant) starts no run. An unconfirmed trigger's run carries no act and its commits become proposals (v1.9). This runs against the contract fake until S3.1 merges and against S3.1's real `dispatcher.py` after it (rule 8 re-test);
        - a schedule scope for an unconfirmed trigger, a delegation scope for a revoked grant, and an `act` used to confirm are rejected;
        - **v1.9, against a real Postgres, never a fake database:** the scope cases run the real `001_bus.sql` functions in a real Postgres. That is testcontainers with the `postgres` image at the compose digest, or, without Docker, an `initdb`/`pg_ctl` instance of the same major version (the BUS.1 test pattern). If neither is available the test fails; it is never skipped or faked, and the slice parks with a build-environment finding;
        - **v1.9 case A, gateway-originated turn:** an `iss=edge` and an `iss=owui` token verified by the gateway leave `lar.origin_jti` rows, and the memory forwarder's `svc:mcp_gateway` token with `act {scope: turn, origin_jti}` passes `lar_core`'s verifier. An unknown jti, a jti of another `ns` or `sub`, a replayed jti, and an `act_exp` beyond `verified_at + 15 min` are rejected;
        - **v1.9 case B, supervisor callback for a confirmed proposal:** the ticket stores the confirming edge token's `act`, the callback with the same `act` executes once, and a callback whose `act` differs in any field gets 403 and creates no proposal or legacy row.
    - Unsigned identity headers (`Tailscale-User-Login`, `X-Lar-Principal`, forwarded user headers) are **never** accepted by `lar_core` or `mcp_gateway`; `X-Lar-Principal` is removed. **Key split (v1.7):** `X-Lar-Internal-Sig` is an HMAC with `LAR_SUPERVISOR_KEY`, a compose secret mounted only into `mcp_gateway` and `langgraph_supervisor`, used only as the "supervised" marker; it never carries a human identity. `LAR_INTERNAL_KEY` is removed from `.env`. n8n and LiteLLM never hold the marker key: n8n calls `POST /bus/v1/events` with an `iss=svc:n8n` token, and LiteLLM calls `/route/check` with `iss=svc:litellm`. Their events get the namespace bound to that service in the owner-owned rule file `personal-assistant/lar/services.yaml` (created deny-all by BUS.1; the owner adds bindings such as `svc:n8n → <owner ns>, tiers read/propose` in human step L-GATE; no default namespace) and `content_trust: untrusted`. A service with no binding gets 403.
    - **Legacy callers (v1.7, fail closed):** a gateway call with no identity token is a legacy call. Legacy calls may use only the pre-Lar tool set frozen in `docs/lar/contracts/legacy_tools.txt` (the tools in the repo at the baseline commit) for reads and drafts; they get no namespace, touch no `lar.*` row except a content-free audit event in the reserved `system:legacy` namespace (no memory, no proposals, visible only in the owner's audit view), and every commit-class legacy call is denied with 403 `NEEDS_IDENTITY` in enforce mode (it executes as before only in `shadow`, §4.3a). Every Lar-added tool and every `lar_core` endpoint returns 401 without a signed token. Contract test: `tests/contracts/test_identity.py` (forged, unsigned, expired, replayed, wrong-issuer, svc-with-human-sub, act-abuse, unbound-service, legacy-commit and ticketless-supervisor-callback cases are all rejected; a legacy read of a baseline tool passes with no namespace).
  - **Approval keys (v1.6):** confirm tokens and tier-2 host approvals are Ed25519 signatures by `sk_confirm`, held only by `mcp_gateway` (compose secret from root-owned `/etc/lar/keys/confirm.key`, 0400; human step). `mcp_gateway` signs only inside `POST /proposals/{id}/confirm` for an `iss=edge` token whose `sub` owns the proposal's namespace. There is no token-minting endpoint for services. `lar_core`, `lar-hostd`, the `lar` host user and the wrappers hold only `confirm.pub`, so Lar cannot approve itself.
  - **Key bundle (v1.7):** the encrypted key bundle of §10.3a is built only by `host/libexec/lar-keybundle` (v1.8: built by slice S9.4 within item 46 and owned by S9; a host-side console tool outside `host/floor/**`, independent of Lar), which the owner runs as root at the console after any key change (human step L-KEYS; a Lar card reminds the owner when a rotation recorded in the §10.4a inventory is newer than the bundle date in the backup manifest; Lar never stats the key files). It reads `/etc/lar/keys/*` (including `confirm.key` and the witness key), encrypts to the owner's offline `age` recipient (public key only on the host) and writes `/var/lib/lar/keybundle/bundle-<date>.age` (ciphertext, root-owned, mode 0644). Lar's backup job (S8.2) only copies that ciphertext. No process running as `lar`, and no container, ever reads a plaintext private key it does not own. **v1.8 builder rules:** `lar-keybundle` refuses unless `EUID=0`, on a local TTY (`/dev/tty[1-6]` or `/dev/ttyS*`), with no `SSH_CONNECTION` and outside any container (`/.dockerenv` absent, PID 1 is the host init). It reads a fixed input list: `/etc/lar/keys/*` (incl. `confirm.key`), `/etc/lar/secrets.kek`, the witness key directory created at S13.3's parked key generation, the repo's git-ignored `secrets/` (identity, supervisor and egress keys), the VAPID and Qdrant entries of `.env`, and `/etc/lar/keys/restic.pass` (root-only copy written at human step L-S8.2). It streams them as a tar straight into `age -R /etc/lar/keybundle-recipient.pub`, so no plaintext touches disk. It writes `bundle-<UTC date>.age`, `bundle-<date>.json` (date, public fingerprints, sha256 of the ciphertext, recipient; no key material) and a `latest` symlink. `confirm.key` and the KEK are required; other missing inputs are listed as absent. S8.2's backup only copies `latest` and its `.json`.
  - **Witness signer (v1.7):** `witness_sign(ns, payload_bytes) -> {sig, key_id}` and `witness_verify(ns, payload_bytes, sig, key_id) -> bool`, resolved through the stage registry slot `witness_sign` (S13.3 adds `lar-core/stages/s13_witness.py`, which calls the tier-1 wrapper `host/libexec/lar-witness-sign`; the key stays unreadable by `lar_core`). Frozen here with a contract fake in `tests/contracts/fakes/witness.py`. Until S13.3 lands, the placeholder raises `WITNESS_UNAVAILABLE`, so S11.5's export refuses to produce an unsigned archive and shows a card (fail closed). S11.5 and S13.3 code against this interface; rule 8 re-tests S11.5 against the real stage.
  - **Route check (v1.6; caller auth v1.7):** `POST /lar/v1/route/check {owui_user, model, messages_digest, spans} -> {model, redactions[], decision_id, canary_token|null, local_slot|null}` in `lar_core`. Callers must present an `iss=svc:litellm` token (the S1.1 hook signs with LiteLLM's own key); anything else gets 401. `owui_user` is taken as LiteLLM's statement that the request used the `owui` virtual key and is used for that routing decision only (it grants no memory or confirmation rights; residual risk: a compromised LiteLLM can misattribute routing, which it could already do). BUS.1 (wave 2) builds the endpoint with three registered stages, each a placeholder until its owner's stage file loads: clearance (stub: `local_only`, CL.1 wave 4), routing (stub: requested alias if its privacy class allows, else `lar-local`; S5.4 wave 9 via `route.decide()`), canary (stub: no token; S9.2 wave 5 via its stage file `lar-core/stages/s9_canary.py`, v1.8 wording). The S1.1 hook calls it from wave 1 and falls back to `lar-local` while it is unreachable. Rule 8 re-tests the hook against each real stage.
  - **Route decision (v1.6):** `route.decide(ns, purpose, spans, hint) -> {alias|defer, decision_id}`, stubbed in BUS.1 and called by the S3.1 dispatcher, the S5.1 scheduler and `/route/check`; S5.4 registers the real policy without editing the callers.
  - **Stage registry (v1.7):** pluggable stages load at startup, so no slice edits `llm.py`, `route_check.py` or `route_decide.py`. The platform loader `lar-core/stages/__init__.py` (BUS.1) imports every `lar-core/stages/s<N>_*.py` when `lar_core` starts; each file exports `STAGE = {"slot": <slot>, "impl": <callable>, "owner": "<slice>"}`. Slots: `clearance` (CL.1, `lar-core/stages/s11_clearance.py`), `routing` (S5.4, `lar-core/stages/s5_route_decide.py`), `local_queue` (S5.4, `lar-core/stages/s5_local_queue.py`), `canary` (S9.2, `lar-core/stages/s9_canary.py`), `witness_sign` (S13.3, `lar-core/stages/s13_witness.py`). A slot with no file uses the BUS.1 placeholder. Two files for one slot means startup refuses (fail closed). On startup `lar_core` emits `lar.ops.stage.loaded {slot, impl_module, sha256}` per slot and exposes them at `GET /lar/v1/health/stages`. The frozen `docs/lar/contracts/stages.yaml` (coordinator-owned) lists each slot, its owner and `expected: placeholder|<module>`; the integration pass after the owner merges changes `expected` to the module. **v1.8:** the coordinator flips `expected` in the merge commit itself. On an owner's slice branch the test reads `LAR_STAGES_EXPECTED=<slot>=<module>` (v1.9: set by the coordinator in the environment when it runs that slice's tests, from the slot table of `stages.yaml`; `.github/workflows/ci.yml` is not used for this), so the owner slice passes before its merge and burns no attempt. The static test `tests/contracts/test_stage_loading.py` builds the app object offline (no network) and asserts, for every slot, that the implementation registered at startup is exactly the `expected` module. So once CL.1, S5.4, S9.2 or S13.3 has landed, a still-loaded placeholder fails the test. Callers (`llm.call`, `/route/check`, `route.decide`, the S3.1 dispatcher) resolve stages only through `stages.get(slot)`.
  - **Router and region registry (v1.6):** `lar-core/app.py` (platform) auto-discovers `lar-core/routers/s<N>_*.py`; each section adds HTTP routes only in its own router files. v1.8: every route path starts with `/lar/v1/` (plus BUS.1's `/lar/health` and `/health`, and `/bus/v1/events`), checked by `tests/contracts/test_nginx_paths.py`. **v1.9:** `/d/` is a deliberate second prefix, used only by S8.4's one-time delivery links (`GET /d/{link_id}`, item 34, §10.6) in `lar-core/routers/s8_delivery.py`. No other router may register under `/d/`, and the test fails on any `/d/` route outside S8's router files. Shared files carry coordinator-created marked regions per section (§17.1b region map).
  - **Table lint (v1.6):** `tests/contracts/test_migration_ns_rls.py` parses every SQL migration under `personal-assistant/lar/migrations/` offline. Every `CREATE TABLE lar.<x>` not listed in the frozen `docs/lar/contracts/system_tables.txt` must have `ns text NOT NULL`, `ALTER TABLE lar.<x> ENABLE ROW LEVEL SECURITY` and at least one `CREATE POLICY … ON lar.<x>` using `lar.ns_visible(ns)`. The same test validates every event fixture under `tests/fixtures/events/` against `envelope.json` (namespace required). **v1.8:** a `CREATE TABLE lar.<x> PARTITION OF lar.<parent> …` (range or `DEFAULT`) passes when its parent passes, because it inherits the parent's columns and is reached only through the parent, whose RLS applies; the roles have no direct grants on partitions. The exempt list: `schema_migrations`, `namespaces`, `health_samples`, `diagnoses`, `storage_datasets`, `model_posteriors`, `shred_tombstones`. When an ephemeral Postgres is available, the test also checks `pg_class.relrowsecurity` after `up`.
  - **Backup manifest (v1.6):** the archive layout and `MANIFEST.json` schema of §10.3a are frozen, so Lar's backup job and its restore path (`host/libexec/lar-restore`, both S8.2, wave 9) and the human console procedure agree. (v1.7: the floor no longer restores data; see S9.4.)
  - No identity means 401; there is no default namespace.
  - Egress (v1.6): every outbound connection from an egress-subject service (`lar_core`, `litellm`, `mcp-fetch`, `mcp-playwright`, `agent_runner`, `lar_sandbox`) goes through `lar_egress:3128`. This is enforced at the network level (§10.7), not by env vars alone: the services' direct egress is dropped by DOCKER-USER rules and, for new services, by internal-only networks. **v1.7:** the network `lar_egress_net` and the frozen egress service settings (`docs/lar/contracts/egress-service.yaml`: proxy env including the `NO_PROXY` list of §10.7, the proxy-credential entrypoint wrapper, `cap_drop: [NET_RAW]`, networks) are defined by CONTRACT.0 in the coordinator region at the top of `docker-compose.yml` (the anchor `x-lar-egress` and the network), so no slice depends on EGR.1 to apply them and the anchor exists before any region that uses it. New Lar services in `docker-compose.yml` use the anchor in their own region; changes to pre-existing services (`litellm`, `mcp-fetch`, `mcp-playwright`) copy the same frozen settings into the owning section's compose override file; `tests/contracts/test_egress_env.py` asserts every egress-subject service matches the frozen settings exactly. **v1.8:** `egress-service.yaml` has two frozen profiles. `internal_clients` (`lar_core`, `litellm`, `agent_runner`) gets the full internal `NO_PROXY` list of §10.7. `untrusted_fetchers` (`mcp-fetch`, `mcp-playwright`, `lar_sandbox`) gets `NO_PROXY=localhost,127.0.0.1,::1` only, so all their traffic goes through the proxy, which denies private ranges. The test asserts each service's profile.
  - **Compose overrides (v1.7):** new Lar services stay in their section's region of `docker-compose.yml` (§17.1b). Any change a section makes to a service it does not own (limits, env keys, profiles, `stop_grace_period`, networks) goes in that section's override file `compose/lar/s<N>.yml` (owned by the section), merged after `docker-compose.yml` in section-number order. **v1.8, one file set for every caller:** the repo's `lifeforge.sh` has no `compose_cmd` function; it calls `$(get_docker_compose_cmd)` with no `-f` [V lifeforge.sh L618–624, L1442–2080], and `scripts/safe-update.sh` hard-codes `-f docker-compose.yml` [V safe-update.sh L6]. So CONTRACT.0 creates the frozen list `compose/lar/FILES` (base file first, then every `compose/lar/s<N>.yml` in section order) and `scripts/lar-compose-env.sh` (coordinator), which every caller sources. It `cd`s to the project directory and exports `COMPOSE_FILE` (absolute paths from `FILES`, `:`-separated) and `COMPOSE_PATH_SEPARATOR=:`. `lifeforge.sh` sources it at the top (coordinator region), so every `$(get_docker_compose_cmd)` call, including `update`, `start-service`, `build` and the preflight, uses the full set. `scripts/*.sh` source it (CONTRACT.0 adds the line to the existing `doctor.sh`, `check-config.sh`, `smoke-test.sh` and `switch-pdf-loader.sh`; MIG.1 to `safe-update.sh`; S9.1 to `weekly-stack-update.sh`), and `lifeforge.sh generate-secrets` writes the same `COMPOSE_FILE=` line into `.env` (v1.9: built by BUS.1 step 6, which already edits `generate-secrets`), so a manual `docker compose …` in the project directory (for example the playbook commands) also loads every override. Whether the host's Compose reads `COMPOSE_FILE` from `.env` is build check U-COMPOSE-1. No script may pass `-f`. `tests/contracts/test_compose_invocations.py` (coordinator) scans `lifeforge.sh`, `scripts/**/*.sh` and `docs/playbooks/*.md` for `docker compose`, `docker-compose`, `$COMPOSE` and `$compose_cmd` calls. It fails on any `-f` argument and on any script that calls Compose without sourcing `lar-compose-env.sh`; `workshop/` and the throwaway project of `scripts/lar-nginx-test.sh` are exempt. It also renders `docker compose config` with that environment and asserts the override keys are present (litellm's wrapper entrypoint, Open WebUI's `QDRANT_URI`, the `compose/lar/s8.yml` limits). Compose merges maps per key, so two sections can set different keys on the same service (for example S1's Open WebUI env and S9's `QDRANT_URI`) without editing the same lines. Removing or replacing a base key needs Compose's `!reset` / `!override` tags (Compose ≥ 2.24, build check U-COMPOSE-1); an empty value only sets `VAR=` (v1.8 correction). No slice relies on removing a key. `tests/contracts/test_compose_overrides.py` fails if two override files set the same key on the same service.
- **Privacy axes mapping (v1.5, fixes the two-axis ambiguity):**

| `privacy.sensitivity` | default `privacy.class` | cloud route allowed? |
|---|---|---|
| `public` | `cloud_ok` | yes |
| `personal` | `cloud_ok` after `classify.check` passes, else `tailnet` | yes, if clearance passes |
| `sensitive` | `tailnet` | only redacted spans, with the owner's per-turn consent |
| `secret` | `local_only` | never |

  The stricter of the two axes always wins; `privacy.tags` (`restricted:<env>`, `pii:<kind>`) can only tighten.
- **If CONTRACT.0 is already frozen** when these land, the coordinator applies them through a **major contract PR** (envelope v2), re-queues every dependent slice already merged, and adds a backfill migration (`ns = 'owner-<principal>'`, `sensitivity` unchanged). This is the contract-PR rule of §17.0, not an exception to it.

### 2.4 Storage and transport
```sql
-- personal-assistant/lar/migrations/001_bus.sql  [N]  (database "lar" on the existing postgres service)
CREATE SCHEMA IF NOT EXISTS lar;
-- v1.7: lar.ns_visible is created at the top of 001_bus.sql, before any policy (§2.4a); v1.8: listed first here too
CREATE FUNCTION lar.ns_visible(row_ns text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT row_ns = current_setting('lar.ns', true)
      OR row_ns = ANY (string_to_array(coalesce(current_setting('lar.ns_joint', true), ''), ','))
$$;   -- reads settings only; lar.ns_joint is set server-side from lar.namespaces.principals (NS.1), never from the client
CREATE TABLE lar.events (
  id              text NOT NULL,               -- ULID, generated once by the caller and reused on retries
  type            text NOT NULL,
  source          text NOT NULL,
  subject         text,
  time            timestamptz NOT NULL,        -- set once by the caller (envelope.time); publish never regenerates it
  ns              text NOT NULL,               -- = envelope.namespace (§2.3a); RLS below
  run_id          text,
  seq             integer,
  idempotency_key text,
  privacy_class   text NOT NULL CHECK (privacy_class IN ('local_only','tailnet','cloud_ok')),
  sensitivity     text NOT NULL DEFAULT 'personal' CHECK (sensitivity IN ('public','personal','sensitive','secret')),
  envelope        jsonb NOT NULL,
  published_at    timestamptz,                 -- set by relay after XADD
  PRIMARY KEY (id, time)                       -- partition key must be part of every unique constraint
) PARTITION BY RANGE (time);
-- v1.6: idempotency lives in an unpartitioned table, so a retry can never insert twice
CREATE TABLE lar.event_dedupe (
  ns         text NOT NULL,                    -- v1.7: keyed per namespace, with RLS
  source     text NOT NULL,
  dedupe_key text NOT NULL,                    -- idempotency_key, or the event id when the caller sent none
  event_id   text NOT NULL UNIQUE,
  event_time timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, source, dedupe_key)
);                                             -- no content; kept 30 days, longer than any retry window
ALTER TABLE lar.event_dedupe ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.event_dedupe USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));
-- v1.9: verified-origin record = the jti replay cache of record (§2.3a "Scope verification"); filled by both verifiers
CREATE TABLE lar.origin_jti (
  jti         text NOT NULL,
  aud         text NOT NULL,
  ns          text NOT NULL,
  sub         text NOT NULL,                   -- human principal id, no content
  iss         text NOT NULL CHECK (iss IN ('edge','owui')),
  verified_at timestamptz NOT NULL DEFAULT now(),
  exp         timestamptz NOT NULL,
  PRIMARY KEY (jti, aud)                       -- INSERT ... ON CONFLICT DO NOTHING; no row returned = replay
);                                             -- purged after 24 h by lar.ensure_partitions()
ALTER TABLE lar.origin_jti ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.origin_jti USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));
CREATE INDEX ON lar.events (run_id, seq);
CREATE INDEX ON lar.events (type, time DESC);
CREATE INDEX ON lar.events (published_at) WHERE published_at IS NULL;
CREATE INDEX ON lar.events (ns, time DESC);
ALTER TABLE lar.events ENABLE ROW LEVEL SECURITY;            -- roles and worker rules: §2.4a
CREATE POLICY ns_read  ON lar.events FOR SELECT USING (lar.ns_visible(ns));
CREATE POLICY ns_write ON lar.events FOR INSERT WITH CHECK (ns = current_setting('lar.ns', true));
```
- **Publish:** `lar_bus.publish(envelope)` (Python, shared module copied into `mcp-gateway/`, `lar-core/`, `langgraph-supervisor/`) validates against the schema and inserts. HTTP `POST /bus/v1/events` on `lar_core` for n8n, LiteLLM's success/failure hooks and `lar_egress`, each authenticated with its own `iss=svc:<service>` token and service binding (§2.3a, v1.7); no shared key.
- **Relay:** `lar_core` relay loop: `SELECT … WHERE published_at IS NULL ORDER BY time LIMIT 500 FOR UPDATE SKIP LOCKED` → `XADD lar:events:v1 * id <id> env <json>` → set `published_at`.
- **Fan-out:** consumer groups `ui`, `activity`, `trust`, `proactive`, `memory`. `XACK` only after the side effect; `XAUTOCLAIM` after 60 s.
- **Ordering:** per stream by entry ID; per run by `(run_id, seq)`. No cross-run ordering assumed.
- **Idempotency (v1.6):** `publish()` runs one transaction under `SET LOCAL lar.ns = envelope.namespace`: `INSERT INTO lar.event_dedupe (ns, source, dedupe_key, …) … ON CONFLICT DO NOTHING RETURNING event_id` (v1.7: two namespaces can reuse one key; a namespace never sees another's `event_id`). If no row comes back, the event already exists and publish returns the stored `event_id` without touching `lar.events`; otherwise it inserts the event with the caller's `id` and `time`. A retry therefore never double-inserts, whatever the partition. Consumers still dedupe on `id`.
- **Retention (v1.7):** Redis `XADD … MINID` ~7 days; `lar.events` keeps 13 monthly partitions for every type (whole partitions are dropped by `lar.ensure_partitions()`, §2.4a; no per-type DELETE job). Events are content-free, so there is no erasable payload to keep or rewrite; streamed tool output lives in `lar.call_parts` (S2, per-call key, rows deleted after 14 days by S2's cleanup job). The `lar-events` bucket is retired.
- **Privacy:** `local_only` events never reach a consumer that calls a cloud route; `tailnet` events may reach tailnet surfaces; `secret` events reach UIs as a stub; `redact_paths` are blanked in any cloud-bound or log-bound copy; `content_trust: untrusted` content is always delimited before entering a prompt.
- **Rejected options:** stack Redis (non-persistent, LRU), Postgres LISTEN/NOTIFY as transport (8,000-byte payload, no replay; used only as a relay wake-up), NATS JetStream (new dependency; revisit if multi-host).

---
### 2.4a Database roles, RLS and cross-namespace workers (v1.5)
Row-level security only holds if every connection has a namespace or an explicit, narrow bypass:

| Role | Used by | RLS | How `lar.ns` is set |
|---|---|---|---|
| `lar_app` | `lar_core` HTTP handlers, `mcp_gateway` | enforced | `SET LOCAL lar.ns = <X-Lar-NS>` at the start of every request transaction (the signed identity header, §2.3a) |
| `lar_worker` | consumer groups (`ui`, `activity`, `trust`, `proactive`, `memory`), scheduler jobs | enforced | per message: `SET LOCAL lar.ns = envelope.namespace` inside the transaction that handles that message; a job carries its `ns` |
| `lar_relay` | outbox relay only | `BYPASSRLS`, but granted `SELECT, UPDATE(published_at)` on `lar.events` only | not needed; it never reads other tables |
| `lar_migrate` | `lar_migrate` CLI | table owner | migrations and backups only |
| `lar_backup` | backup job (§10.3a) | `BYPASSRLS`, read-only | `pg_dump` only |
| `lar_relay` (partition duty, v1.7) | same relay connection | `EXECUTE` on `lar.ensure_partitions()` only | not needed |

- Joint namespaces (`joint:<id>`): a request may set `lar.ns_joint` to the joint namespaces its principal belongs to (resolved server-side from `lar.namespaces.principals` (NS.1), never from the client). Every policy uses the function `lar.ns_visible(ns)`, created by BUS.1 in migration `001_bus.sql` before any policy (v1.7): true when `ns = current_setting('lar.ns', true)` or `ns = ANY(string_to_array(current_setting('lar.ns_joint', true), ','))`. It reads only settings, so it needs no table; NS.1 later fills `lar.ns_joint` from `lar.namespaces.principals` and does not redefine the function or switch any policy. The table lint is therefore strict from the first migration.
- **Partitions (v1.7):** `lar.ensure_partitions()` is a `SECURITY DEFINER` function owned by `lar_migrate` (the table owner), created in `001_bus.sql` with `SET search_path = lar, pg_temp`; `lar_relay` may only `EXECUTE` it. The relay calls it at startup and every 6 hours. It creates `lar.events` monthly partitions 3 months ahead and drops partitions older than 13 months; S8.1's migration `008a_health` adds its own function `lar.ensure_partitions_s8()` (also `SECURITY DEFINER`, owned by `lar_migrate`), which creates `lar.health_samples` daily partitions 7 days ahead and drops those older than 48 h. The platform function calls it if it exists (`to_regprocedure`), so S8.1 never redefines the platform function (v1.8). The platform function also purges `lar.event_dedupe` rows older than 30 days (v1.8: the owner of that job) and `lar.origin_jti` rows older than 24 h (v1.9). It runs as the table owner, so the purge is not limited by RLS. Both tables have a `DEFAULT` partition created in their migrations, so an insert never fails for a missing partition. The function moves any rows in a `DEFAULT` partition into the newly created range partition in the same transaction (Postgres refuses to create a range that overlapping default rows would violate), and the relay emits `lar.ops.partition.default_rows {table, rows}` plus a `needs_you` card whenever a `DEFAULT` partition holds rows. A missing partition therefore never denies a commit (§4.4 "bus insert fails → deny" stays for real failures only).
- Open WebUI traffic: the forwarded Open WebUI user header (`ENABLE_FORWARD_USER_INFO_HEADERS`, §3.1a) is accepted only with Open WebUI's own credential and is turned into an `iss=owui` identity token (§2.3a); unknown users get 401 on Lar tools.
- Test: `tests/contracts/test_rls_roles.py` proves `lar_app` and `lar_worker` cannot read another namespace without `lar.ns` set, and `lar_relay` cannot read any table but `lar.events`.

## 3. Section 1 — Infrastructure and access (items 1, 2, 3, 27)

Items: (1) Tailscale bridge with scoped folder and app exposure, including the Ollama exposure hardening and the Docker/UFW bypass fix · (2) multi-provider LLM auth · (3) Ollama in LiteLLM as one routing table · (27) coding agents as tools: Cursor and Claude Code CLIs in `agent_runner`. The hardware profile built here is an input to convergent routing (item 40).

### 3.1 Item 1 — Tailscale bridge with scoped exposure
**Decision:** keep the host tailscaled (exit node, Pi-hole DNS, Gluetun fixes) untouched; add a dedicated tagged sidecar `ts_lar` running Serve in userspace mode. It gets its own `lar.<tailnet>.ts.net` name, a valid certificate, identity headers, and no host port.

```yaml
# docker-compose.yml  [N service]
  ts_lar:
    image: tailscale/tailscale:<pinned-tag>@sha256:<digest>
    container_name: ts_lar
    hostname: lar
    profiles: ["tailnet"]
    restart: unless-stopped
    environment:
      TS_AUTHKEY: ${TS_LAR_AUTHKEY:-}
      TS_EXTRA_ARGS: --advertise-tags=tag:lf-edge
      TS_HOSTNAME: ${TS_LAR_HOSTNAME:-lar}
      TS_STATE_DIR: /var/lib/tailscale
      TS_SERVE_CONFIG: /config/lar.json
      TS_USERSPACE: "true"
      TS_ACCEPT_DNS: "false"
    volumes:
      - ts_lar_state:/var/lib/tailscale
      - ./tailscale/serve:/config:ro       # directory mount so edits hot-reload
    networks:
      ai_network:
        ipv4_address: 172.20.0.39            # .10–.38 are taken [V]
      lar_edge:
        ipv4_address: 172.29.0.3             # v1.7: the address nginx sees; ts_lar_app is 172.29.0.4
    security_opt: ["no-new-privileges:true"]
    deploy: { resources: { limits: { memory: 96M, cpus: '0.1' } } }   # v1.7: = §10.3c
```

```json
// tailscale/serve/lar.json  [N]   (S3 adds "/lar/" -> lar_core later)
{
  "TCP": { "443": { "HTTPS": true }, "8443": { "HTTPS": true } },
  "Web": {
    "${TS_CERT_DOMAIN}:443":  { "Handlers": { "/":    { "Proxy": "http://172.20.0.14:8080" } } },
    "${TS_CERT_DOMAIN}:8443": { "Handlers": { "/v1/": { "Proxy": "http://172.20.0.28:4000/v1/" } } }
  },
  "AllowFunnel": { "${TS_CERT_DOMAIN}:443": false, "${TS_CERT_DOMAIN}:8443": false }
}
```

**Funnel blocked three ways:** `AllowFunnel: false`; no `funnel` nodeAttr anywhere in the tailnet policy; `scripts/check-tailnet-exposure.sh` [N] fails CI and `validate_security()` on any Funnel flag, unknown upstream, non-`/v1/` LiteLLM path, or host port on `ts_lar`.

Tailnet policy sketch (`tailscale/policy.example.hujson` [N], applied by the owner in the admin console):
```hujson
{
  "groups":    { "group:lar-owner": ["<your-tailnet-login>"] },
  "tagOwners": { "tag:lf-edge": ["group:lar-owner"] },
  "hosts":     { "lf-host": "<TAILSCALE_IP of the VM>" },
  "grants": [
    { "src": ["group:lar-owner"], "dst": ["tag:lf-edge"], "ip": ["tcp:443", "tcp:8443"] },
    { "src": ["group:lar-owner"], "dst": ["tag:lf-edge"],
      "app": { "techuties.com/cap/lar": [{ "role": "owner", "surfaces": ["chat","dashboard","api"] }] } },
    // keep today's exit-node playbook working:
    { "src": ["group:lar-owner"], "dst": ["lf-host"], "ip": ["tcp:443","tcp:8443","tcp:53","udp:53"] },
    { "src": ["group:lar-owner"], "dst": ["autogroup:internet"], "ip": ["*"] },
    // S1.4 Taildrive
    { "src": ["group:lar-owner"], "dst": ["lf-host"], "app": { "tailscale.com/cap/drive": [
        { "shares": ["lar-inbox"], "access": "rw" }, { "shares": ["lar-outbox"], "access": "ro" } ] } }
  ],
  "nodeAttrs": [
    { "target": ["lf-host"], "attr": ["drive:share"] },
    { "target": ["group:lar-owner"], "attr": ["drive:access"] }
  ],
  "tests": [
    { "src": "<your-tailnet-login>", "accept": ["tag:lf-edge:443", "tag:lf-edge:8443"] },
    { "src": "tag:lf-edge", "deny": ["lf-host:443", "lf-host:22"] }
  ]
}
```

**Exposure matrix**

| App / folder | Reach | Path | Auth |
|---|---|---|---|
| Open WebUI | Tailnet | `ts_lar` :443 | OWUI login (later identity header) |
| LiteLLM `/v1/` | Tailnet | `ts_lar` :8443 | Virtual key with model allowlist |
| Lar dashboard / stream (S3) | Tailnet | `ts_lar` path `/lar/` → nginx `172.29.0.2:8088` (`lar_edge`) → `lar_core` | signed `iss=edge` token via `auth_request` (§2.3a, §12.2; v1.7) + `techuties.com/cap/lar` grant |
| PWA (S10; node built by S1.1) | Tailnet | separate node `ts_lar_app` (`lar-app`, 172.20.0.43) `/` → nginx `172.29.0.2:8088` (`lar_edge`) | signed `iss=edge` token via `auth_request` (§2.3a) |
| lf.lan landing | LAN + tailnet (as today) | host nginx | `control_allowlist` + `CONTROL_TOKEN`; `/assistant/stream` additionally `auth_request` → `iss=edge` token with `amr: lan` (v1.7) |
| Taildrive `lar-inbox` rw / `lar-outbox` ro | Tailnet, owner | host tailscaled | `tailscale.com/cap/drive` grant |
| Pi-hole DNS | LAN + tailnet (as today) | host :53 | — |
| Ollama | Local only | LiteLLM; nginx `ollama.*` allowlisted | internal |
| MCP gateway, agent_runner, open_terminal, MCP servers | Local only | ai_network / `mcp_internal` | tokens |
| n8n, AFFiNE, Vikunja, ntfy, Pocket ID | LAN + tailnet via nginx (as today) | unchanged in S1 | app logins |
| MinIO, Pi-hole admin, Postgres, Redis, Qdrant, Tika | Local / LAN admin | — | — |
| Repo checkout `/home/srv/tu-vm`, `.env`, `ssl/`, `vpn/`, volumes | Never shared | — | — |

### 3.1a Open WebUI goes through LiteLLM (v1.5 correction)
Open WebUI must not bypass routing, clearance and the canary through its direct Ollama link.
- **Compose (S1.1, coordinator region of `open-webui`):** remove `OLLAMA_BASE_URL`; set `ENABLE_OLLAMA_API: "false"`, `ENABLE_OPENAI_API: "true"`, `OPENAI_API_BASE_URL: http://litellm:4000/v1`, `OPENAI_API_KEY: ${LAR_OWUI_LITELLM_KEY}` (a LiteLLM virtual key limited to the `lar-*` aliases), `ENABLE_FORWARD_USER_INFO_HEADERS: "true"` [U: variable names for the pinned Open WebUI version; verify in §18.2].
- **LiteLLM hook (S1.1 creates, CL.1 and S5.4 extend):** `litellm/lar_hooks.py`, registered as a custom callback in `litellm/config.yaml`:
  - **Scope (v1.6):** the hook acts only on requests made with the `owui` virtual key or a `lar-*` service key. n8n, helper and master-key traffic pass through unchanged, so existing workflows keep their routes.
  - `async_pre_call_hook`: calls the frozen `POST /lar/v1/route/check` (§2.3a) with an `iss=svc:litellm` identity token signed by LiteLLM's own key (compose secret `lar_identity_litellm_key`, S1 region; v1.7). **BUS.1 builds the endpoint in wave 2** as a pipeline of stages loaded at startup from the stage registry (§2.3a): clearance (placeholder `local_only` until CL.1's stage file), routing (placeholder until S5.4's), canary (placeholder until S9.2's). It applies the returned model and redactions and injects the canary token bound to `decision_id`. If `lar_core` is unreachable or errors, the call is forced to `lar-local` (fail closed). Whenever the result is `lar-local` it sets `fallbacks: []` on the request, so a router fallback cannot leave the box [U: whether the pinned LiteLLM re-runs the hook on fallback; the empty list makes it irrelevant].
  - **Local slot (v1.6):** an Open WebUI request routed to `lar-local` takes a lease in the same `llm.call()` priority queue (owner-chat priority, §7.5a) via `local_slot` in the route/check response (the `local_queue` stage, S5.4; the BUS.1 placeholder is a FIFO with the same lease API); after the lease timeout the hook returns HTTP 429 "Lar is busy".
  - `async_log_success_event` / `async_log_failure_event`: post `lar.agent.run.finished` with `decision_id` and the response digest (no response text, §2.2 content rule) to `POST /bus/v1/events` with the same `svc:litellm` token; `lar_core` runs the canary echo check against the floor (47).
- **Ollama** stays reachable only from LiteLLM (and the existing `ollama.*` vhost, locked by item 1).
- **Verification (static):** compose config test asserts Open WebUI has no `OLLAMA_BASE_URL` and points at `litellm:4000`; hook unit tests with a fake `lar_core` (allow, redact, down → `lar-local`).

### 3.2 Hardening (Ollama exposure, Docker/UFW bypass)
- **S1.1:** add `include /etc/nginx/dynamic/control_allowlist.conf;` inside `location /` of both `ollama.*` server blocks in `nginx/conf.d/default.conf`.
- **S1.5 Docker/UFW bypass fix** [N `lifeforge.sh firewall-docker`]: published ports are DNAT'ed into FORWARD, so UFW INPUT rules never apply. Enforce in the `DOCKER-USER` chain, idempotently, matching the original destination port:
  ```bash
  # allow loopback-originated, LAN and (optionally) tailnet to nginx; drop the rest
  iptables -N LF-EDGE 2>/dev/null || iptables -F LF-EDGE
  iptables -A LF-EDGE -s "${LAN_CIDR}" -j RETURN
  iptables -A LF-EDGE -i tailscale0 -j "${LF_TAILNET_POLICY:-RETURN}"   # DROP once ts_lar carries Lar surfaces
  iptables -A LF-EDGE -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  iptables -A LF-EDGE -j DROP
  # v1.7: match only traffic DNAT'ed by Docker's port publishing (inbound to a published port, from the LAN NIC or tailscale0).
  # Container -> internet traffic is never DNAT'ed (only masqueraded), so it never enters LF-EDGE.
  for p in 80 443 8443; do   # one jump per original destination port, inserted only if missing
    iptables -C DOCKER-USER -p tcp -m conntrack --ctstate DNAT --ctorigdstport "$p" -j LF-EDGE 2>/dev/null \
      || iptables -I DOCKER-USER -p tcp -m conntrack --ctstate DNAT --ctorigdstport "$p" -j LF-EDGE
    # idempotent migration: delete a v1.6 jump without --ctstate DNAT if present
    iptables -D DOCKER-USER -p tcp -m conntrack --ctorigdstport "$p" -j LF-EDGE 2>/dev/null || true
  done
  ```
  The dry-run test asserts that a container→internet tuple (in-interface a Docker bridge, ctstate NEW/SNAT, original destination port 443) matches no LF-EDGE jump, while a LAN-foreign source to a published 443 is dropped. Whether `--ctstate DNAT` matches published-port traffic under the VM's Docker version and `userland-proxy` setting is build check U-EDGE-1 (§18.2).
  Also bind nginx to `${HOST_IP}` and `127.0.0.1` instead of `0.0.0.0` where the exit-node playbook allows it. Must be tested against `scripts/fix-gluetun-tailscale.sh` and Gluetun host-mode rules, which also edit iptables [U].
- **S1.5:** remove bare `"*"` from LiteLLM once `helper_index` uses `lar-fast`; replace with explicit `openai/*` so a typo can never silently route to the cloud.

### 3.3 Item 2 — Multi-provider LLM auth (honest verdict)
- **Claude Code subscription:** Anthropic's Claude Code legal page says OAuth is for Claude Code and native Anthropic apps; third parties may not route requests through Free/Pro/Max/Ultra credentials or collect those tokens. Allowed: the owner signs in to the **unmodified** `claude` binary. Automated `claude -p` use is a gray zone (draws from subscription limits "for now"; third-party harnesses were moved to paid extra usage in April 2026). → `agent_runner` tool, owner-initiated only; scheduled work uses the Anthropic **API key** route.
- **Cursor subscription:** no OpenAI-compatible, subscription-backed endpoint. Sanctioned path: Cursor CLI (`agent -p`) or Cursor SDK with the owner's user API key (`CURSOR_API_KEY`), billed to the plan's usage pool. → `agent_runner` tool.
- **API-key providers** (OpenAI [V exists], Anthropic, optional Gemini/xAI/OpenRouter) live only in `.env` → `litellm`. Every consumer gets its own LiteLLM virtual key with a model allowlist and budget; `helper_index` stops using the master key.

```yaml
# personal-assistant/lar/providers.yaml  [N]
version: 1
providers:
  - { id: openai,     kind: llm_api,   auth: api_key,   secret_env: OPENAI_API_KEY,    via_litellm: true,  tos: ok, billing: metered_api, allowed_triggers: [owner, scheduled] }
  - { id: anthropic,  kind: llm_api,   auth: api_key,   secret_env: ANTHROPIC_API_KEY, via_litellm: true,  tos: ok, billing: metered_api, allowed_triggers: [owner, scheduled] }
  - { id: ollama,     kind: local_llm, auth: none,                                     via_litellm: true,  tos: ok, billing: free,        allowed_triggers: [owner, scheduled] }
  - { id: claude_code, kind: agent_cli, auth: cli_login,                               via_litellm: false, tos: restricted_own_use, billing: claude_subscription, allowed_triggers: [owner] }
  - { id: cursor,     kind: agent_cli, auth: api_key,   secret_env: CURSOR_API_KEY,    via_litellm: false, tos: ok, billing: cursor_plan_pool, allowed_triggers: [owner] }   # agent CLIs are owner-initiated only (§3.3)
```

**agent_runner** [N dir `agent-runner/`, profile `agent-runners`, ai_network only, separate from `open_terminal` because open_terminal runs model-written code]:
```
POST /v1/runs   {runner: claude_code|cursor_agent, workspace, mode: read_only|edit, prompt, timeout_s, principal, idempotency_key}
  -> 202 {run_id, events: "/v1/runs/{run_id}/events"}
GET  /v1/runs/{run_id}/events   SSE: {type: text_delta|tool_use|file_change|usage|done|error, seq, run_id, payload}
POST /v1/runs/{run_id}/cancel
```
Built from each CLI's stream-json output [U: flag names checked with `--help` at build]. Never `--dangerously-skip-permissions`/`--force` outside an ephemeral workspace; `edit` requires an allowlisted workspace (`personal-assistant/lar/runners.yaml` [N]). Usage per run recorded to `lar.budget.spend.recorded` (Cursor SDK exposes usage per run; Claude Code usage parsed from its result message [U]).

- **v1.6 egress for agent_runner (S1.3; v1.7 no intra-wave dependency):** S1.3 applies the `x-lar-egress` anchor, which CONTRACT.0 defines with the `lar_egress_net` network in the coordinator region at the top of `docker-compose.yml` (§2.3a), to `agent_runner`; it does not need EGR.1's files (v1.8: the credential wrapper `compose/lar/proxy-env.sh` is frozen in CONTRACT.0 too), so S1.3 passes `docker compose config` whether or not EGR.1 has merged. S1.3 also copies the frozen egress settings to `litellm` in `compose/lar/s1.yml`. It puts `agent_runner` only on `lar_egress_net` (not on ai_network; `mcp_gateway` and `lar_core` reach it there), sets its §10.3c limit and adds its compose test; rule 8 re-tests it at the integration pass.
- **v1.5 clearance for agent_runner uploads:** before a job starts, `agent_runner` lists the files the CLI may read; `.larignore` (default: `.env*`, `secrets/`, `*.key`, `*.age`, `backups/`) and the CL.1 detectors exclude secrets always, and files classed `sensitive` or `secret` are shown in the job proposal (item 27 gate) and excluded unless the owner includes them explicitly for that job (sensitive only; secret never). Until CL.1 merges, the stub treats every file outside the workspace allowlist as excluded.

### 3.4 Item 3 — One routing table, hardware-aware
| Alias | Primary | Fallback | Privacy | Cost | Latency | Hardware gate |
|---|---|---|---|---|---|---|
| `lar-local` | `ollama_chat/qwen2.5:1.5b` | none (fail closed) | local_only | free | slow | model ≤ 0.8 × Ollama mem limit |
| `lar-default` | same, 30 s timeout | `lar-fast` | cloud_ok | free→low | slow | same |
| `lar-fast` | `openai/gpt-4o-mini` | — | cloud_ok | low | fast | — |
| `lar-deep` (S1.2) | Anthropic Sonnet-class via API key | OpenAI frontier | cloud_ok | high | medium | — |
| `lar-batch` (S1.2) | API-key model chosen by S5.3 | `lar-fast` | cloud_ok | budgeted | any | — |
| `"*"` legacy | `openai/*` | — | cloud_ok | metered | — | removed in S1.5 |

```yaml
# litellm/config.yaml (S1.1 target)
model_list:
  - model_name: lar-local
    litellm_params: { model: ollama_chat/qwen2.5:1.5b, api_base: http://172.20.0.13:11434, keep_alive: "10m", timeout: 120 }
    model_info: { lar_privacy: local_only, lar_cost_tier: free, lar_locality: vm, lar_latency_class: slow, lar_capabilities: [chat, stream], lar_param_b: 1.5 }
  - model_name: lar-default
    litellm_params: { model: ollama_chat/qwen2.5:1.5b, api_base: http://172.20.0.13:11434, keep_alive: "10m", timeout: 30 }
    model_info: { lar_privacy: cloud_ok, lar_cost_tier: free, lar_locality: vm, lar_latency_class: slow }
  - model_name: lar-fast
    litellm_params: { model: openai/gpt-4o-mini, api_key: os.environ/OPENAI_API_KEY }
    model_info: { lar_privacy: cloud_ok, lar_cost_tier: low, lar_locality: cloud, lar_latency_class: fast }
  - model_name: "*"                     # legacy, last; exact names always win over the wildcard
    litellm_params: { model: "openai/*", api_key: os.environ/OPENAI_API_KEY }
router_settings:
  fallbacks: [ { lar-default: [lar-fast] } ]   # lar-local deliberately absent
  num_retries: 0
litellm_settings: { drop_params: true, telemetry: false }
general_settings: { master_key: os.environ/LITELLM_MASTER_KEY, database_url: os.environ/DATABASE_URL }
```

**Hardware-aware routing** [N `scripts/lar-hw-profile.sh` → `personal-assistant/lar/hardware.json`]: reads the `ollama` memory/CPU limits from `docker compose config`, GPU presence (`nvidia-smi`, as `should_start_ollama_in_server()` already does [V]) and pulled model sizes (`/api/tags`). `lar-route-check.sh` and the S5.3 selector refuse any local model whose size exceeds 0.8 × the memory limit. Raising the 2 GB cap is a VM sizing decision recorded in `hardware.json`, never a silent config change.

### 3.5 File-by-file delta (S1)
| Path | Today | Change | Slice |
|---|---|---|---|
| `docker-compose.yml` | 32 services [V] | `ts_lar`, `ts_lar_state`; later `agent_runner`, `lar_bus` (BUS.1) | 1.1, 1.3 |
| `litellm/config.yaml` | single `"*"` [V] | aliases + fallbacks; later lar-deep/lar-batch; drop `"*"` | 1.1, 1.2, 1.5 |
| `tailscale/serve/lar.json`, `tailscale/policy.example.hujson` | absent | new | 1.1 |
| `nginx/conf.d/default.conf` | `ollama.*` open [V] | allowlist include; later binds | 1.1, 1.5 |
| `scripts/check-tailnet-exposure.sh`, `scripts/lar-route-check.sh`, `scripts/lar-hw-profile.sh` | absent | new | 1.1, 1.2 |
| `scripts/smoke-test.sh` | static A/B, live C [V] | tailnet profile render + guard | 1.1 |
| `env.example` | `TAILSCALE_IP`, `OPENAI_API_KEY` [V] | `TS_LAR_*`; later `ANTHROPIC_API_KEY`, `CURSOR_API_KEY`, per-consumer keys | 1.1, 1.2 |
| `lifeforge.sh` | no edge [V] | help, guard in `validate_security()`; later `keys-rotate`, `firewall-docker` | 1.1, 1.2, 1.5 |
| `helper/uploader.py` | master key [V] | own virtual key, alias `lar-fast`, `/status/tailnet-edge` | 1.2 |
| `personal-assistant/lar/{providers,runners}.yaml`, `hardware.json` | absent | new | 1.2, 1.3 |
| `agent-runner/` | absent | Dockerfile + API | 1.3 |
| `docs/playbooks/lar-tailnet-bridge.md` | absent | new, linked from `docs/playbooks/README.md` | 1.1 |

### 3.6 Handoff contracts (S1 → later)
| Contract | Consumer | Shape |
|---|---|---|
| Route catalog | S2, S3 dispatcher, S4, S5 | LiteLLM `/model/info` filtered to `lar-*`: `{alias, privacy, cost_tier, locality, latency_class, capabilities[], param_b, fallback[]}` |
| Provider registry | S2 policy, S5 budgets | `providers.yaml` entries |
| Principal | S2, S3, S4 | `{principal: "tailnet:<login>", display_name, device, surface, caps, source: tailnet|lan|local}` read only from the verified `X-Lar-Identity` token (§2.3a). The Serve headers (`Tailscale-User-Login`, `Tailscale-App-Capabilities`) are consumed only by `mcp_gateway` `/auth/edge` when nginx forwards a request that arrived from a Serve sidecar on `lar_edge` |
| Exposure registry | S2 defaults, S3 URLs, S7 checks | rows of the exposure matrix, derived from `tailscale/serve/*.json` |
| agent_runner | S2 tools `agent.claude_code.run`, `agent.cursor.run` | API above; chunks → `lar.call_parts`, announced by `lar.agent.tool.call.partial` (`data_ref` only) |
| Privacy routing | S4, S5, S6 | `local_only` data → only `lar_privacy: local_only` routes; else `route.blocked` + failure `PRIVACY_BLOCKED` |
| Hardware profile | S5.3 | `hardware.json {ollama_mem_mb, ollama_cpus, gpu, models[{name,size_mb}]}` |

### 3.7 Risks and failure modes (S1)
| Component | Failure mode | Mitigation |
|---|---|---|
| ts_lar | Funnel enabled | three-way block above |
| Tailnet policy | Replacing allow-all breaks exit-node clients | policy keeps owner→host 53/443/8443 + `autogroup:internet`; `tests` block; keep previous version for rollback |
| ts_lar | Auth key leak | tagged, single-use, pre-approved; `.env` mode 600 (checked by `validate_security()` [V]) |
| ts_lar | Behind Gluetun kill-switch, control traffic relays via DERP | userspace tolerates relay; never add `100.64.0.0/10` to Gluetun (existing rule [V]) |
| Open WebUI on ts.net | Pocket ID redirect is `oweb.lf.lan` → SSO fails | local login in S1.1; add ts.net callback or identity-header auth in S1.2 |
| nginx/UFW | UFW looks protective but is bypassed | DOCKER-USER chain in S1.5; nginx allowlist remains the gate until then |
| Ollama | CPU-only, 2 GB: slow, OOM, container stopped (`restart: "no"`) | ≤1.5B model; `lar-default` 30 s then cloud; `lar-local` fails closed; hardware gate |
| LiteLLM `"*"` | typo routes to OpenAI | key model allowlists now; remove in S1.5 |
| LiteLLM DB models | `STORE_MODEL_IN_DB` lets UI models shadow config | aliases only in config; S1.2 check diffs `/model/info` vs config |
| LiteLLM via tailnet | admin routes reachable | Serve mounts only `/v1/`; route check asserts `/key/list` and `/ui` not 200 |
| Claude Code | terms breach | no token routing; unmodified binary; owner-initiated |
| Vendors | billing/headless policy change | every runner task has an API-key alternative |
| Taildrive (alpha) | over-broad share | two named shares under `/srv/lar`; repo path on guard deny list |

### 3.8 Acceptance (S1.1)
1. `scripts/smoke-test.sh` passes incl. `docker compose --profile tailnet config --quiet` and the guard; flipping one `AllowFunnel` to true makes the guard fail.
2. Node `lar` shows `tag:lf-edge`; `tailscale serve status` lists 443 and 8443, no Funnel.
3. From a tailnet laptop: `https://lar.<tailnet>.ts.net/` shows Open WebUI login.
4. `lar-route-check.sh`: `lar-local` and `lar-default` answer from Ollama; with Ollama stopped `lar-local` fails, `lar-default` answers via `lar-fast`.
5. Smoke key cannot call `gpt-4o`; `/key/list` and `/ui` not 200 over the tailnet; `ollama.lf.lan` from a non-allowlisted client gets the denied page.
6. Exit node, lf.lan dashboard and Pi-hole DNS unchanged.

### 3.9 Cursor prompt — S1.1 (self-contained)
```text
You are working in the GitHub repo TechUties/LifeForge, branch "dev" (base commit 922c311).
LifeForge is a Docker Compose private-AI stack on one Ubuntu VM. No compiled app code; services are containers in
docker-compose.yml, controlled by ./lifeforge.sh (./tu-vm.sh only forwards to it). Read AGENTS.md first and follow it
(container DNS rules, Pi-hole-only dns:, digest-pinned images, no secrets in git).

SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 1, 3); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: first vertical slice of "Section 1: infrastructure and access". A device on the owner's tailnet opens Open WebUI and
calls the LiteLLM API through a new tagged Tailscale node "lar" (Tailscale Serve, never Funnel), and LiteLLM serves a local
Ollama model as "lar-local" plus a local-first alias "lar-default" that falls back to OpenAI. Nothing else becomes reachable.

VERIFIED FACTS (do not re-invent):
- litellm/config.yaml has exactly one entry: model_name "*" -> model "openai/*" (os.environ/OPENAI_API_KEY); general_settings
  master_key + database_url. Service "litellm" is 172.20.0.28:4000 on ai_network (172.20.0.0/16), no host port, STORE_MODEL_IN_DB "True".
- Service "ollama": profile ["ollama"], restart "no", CPU-only, limits memory 2G / cpus 1.0, 172.20.0.13:11434, no host port.
- Service "open-webui": 172.20.0.14:8080 (host bind 127.0.0.1:8080 only).
- nginx publishes 80/443/8443 on all interfaces. In nginx/conf.d/default.conf the "ollama.*" server blocks proxy to
  172.20.0.13:11434 WITHOUT "include /etc/nginx/dynamic/control_allowlist.conf;" (the lf.lan landing has it).
- The host already runs tailscaled as exit node + Pi-hole DNS (docs/playbooks/lifeforge-exit-node.md, scripts/fix-gluetun-tailscale.sh,
  lifeforge.sh enable_exit_node). DO NOT touch host tailscaled, Gluetun, Pi-hole upstreams, UFW, or the exit-node path.
- Static IPs .10 to .38 are used; 172.20.0.39 is free.
- Validation: scripts/smoke-test.sh (compose config, bash -n, py_compile, validate_status_full_contract.py, check-config.sh). No unit suite.

CHANGES:
1. docker-compose.yml: add service "ts_lar": image tailscale/tailscale pinned to a current stable tag WITH sha256 digest
   (docker buildx imagetools inspect tailscale/tailscale:<tag>); container_name ts_lar; hostname lar; profiles ["tailnet"];
   restart unless-stopped; env TS_AUTHKEY=${TS_LAR_AUTHKEY:-}, TS_EXTRA_ARGS=--advertise-tags=tag:lf-edge,
   TS_HOSTNAME=${TS_LAR_HOSTNAME:-lar}, TS_STATE_DIR=/var/lib/tailscale, TS_SERVE_CONFIG=/config/lar.json, TS_USERSPACE="true",
   TS_ACCEPT_DNS="false"; volumes ts_lar_state:/var/lib/tailscale and ./tailscale/serve:/config:ro; ai_network ipv4 172.20.0.39;
   security_opt no-new-privileges:true; limits 96M / 0.1 CPU (roadmap §10.3c; ts_lar_app the same). No ports, no cap_add, no /dev/net/tun. Add volume ts_lar_state.
2. tailscale/serve/lar.json: TCP 443 and 8443 HTTPS true; "${TS_CERT_DOMAIN}:443" "/" -> "http://172.20.0.14:8080";
   "${TS_CERT_DOMAIN}:8443" "/v1/" -> "http://172.20.0.28:4000/v1/"; AllowFunnel false for both. LiteLLM admin routes must not be reachable.
   v1.6 (all Serve handlers are created here, so no later slice edits tailscale/** or the guard): on :443 also "/lar/" ->
   "http://172.29.0.2:8088/lar/" and "/d/" -> "http://172.29.0.2:8088/d/" (nginx on lar_edge, step 13). tailscale/serve/lar-app.json for a
   second sidecar "ts_lar_app" (same image and hardening as ts_lar, hostname lar-app, 172.20.0.43, TS_AUTHKEY=${TS_LAR_APP_AUTHKEY:-},
   TS_SERVE_CONFIG=/config/lar-app.json, volume ts_lar_app_state, profile tailnet) with the single handler "/" -> "http://172.29.0.2:8088".
3. tailscale/policy.example.hujson: reference policy (comment: apply in admin console; replacing allow-all is breaking): group:lar-owner,
   tagOwners tag:lf-edge, grant owner -> tag:lf-edge tcp:443,8443; keep owner -> host tcp:443,8443,53 udp:53 and owner -> autogroup:internet;
   no "funnel" nodeAttr; "tests" asserting owner reaches tag:lf-edge:443/8443.
4. litellm/config.yaml: keep "*" LAST; above it add lar-local (ollama_chat/qwen2.5:1.5b, api_base http://172.20.0.13:11434, keep_alive "10m",
   timeout 120, model_info lar_privacy local_only, lar_cost_tier free, lar_locality vm, lar_latency_class slow, lar_capabilities [chat, stream],
   lar_param_b 1.5), lar-default (same model, timeout 30, lar_privacy cloud_ok), lar-fast (openai/gpt-4o-mini, lar_privacy cloud_ok,
   lar_latency_class fast); router_settings fallbacks [{lar-default: [lar-fast]}], num_retries 0. lar-local has NO fallback.
   Header comment: aliases, privacy classes, exact names win over "*". Model must be <=1.5B params (2G cap).
5. nginx/conf.d/default.conf: in BOTH "ollama.*" server blocks add "include /etc/nginx/dynamic/control_allowlist.conf;" inside
   "location /". Change nothing else.
6. scripts/check-tailnet-exposure.sh (bash + python3 stdlib, executable): exit 1 with one line per violation if any tailscale/serve/*.json
   is invalid JSON, has an AllowFunnel true, proxies to anything outside the per-node allowlist (lar.json: 172.20.0.14:8080 "/", 172.20.0.28:4000 "/v1/",
   172.29.0.2:8088 "/lar/" and "/d/"; lar-app.json: 172.29.0.2:8088 "/" only; this allowlist is complete for the whole run), claims a path twice on one node, or mounts LiteLLM on a
   path other than "/v1/"; or if docker-compose.yml gives ts_lar or ts_lar_app a "ports:" key or TS_USERSPACE other than "true".
7. scripts/lar-route-check.sh: BASE_URL=https://lar.<tailnet>.ts.net:8443 KEY=sk-... ; GET /v1/models expects lar-local and lar-default;
   POST /v1/chat/completions for both ("Reply with the single word: pong"), print "model" and x-litellm-model-id; GET BASE_URL/key/list and
   /ui must not be 200. curl + python3 only; non-zero exit on failure.
8. scripts/smoke-test.sh Phase A: add "compose_cmd --profile tailnet config --quiet", bash -n for the two scripts, run the guard.
9. env.example: commented "TAILNET EDGE (profile: tailnet)" block: TS_LAR_AUTHKEY= and TS_LAR_APP_AUTHKEY= (tagged, single-use, pre-approved; never commit;
   minting both is a human step, §18.3 L-TS), TS_LAR_HOSTNAME=lar, LAR_OWUI_LITELLM_KEY= (minted by the owner with the SMOKE KEY
   procedure using key_alias "owui", models lar-*; human step L-TS).
10. lifeforge.sh: help lines for "start-service ts_lar"; in validate_security() run scripts/check-tailnet-exposure.sh if present and add an
   issue on failure. No other changes.
11. docs/playbooks/lar-tailnet-bridge.md: prerequisites (MagicDNS + HTTPS certificates enabled; tag:lf-edge defined; auth key), bring-up,
   minting a smoke key (below), verification, rollback (docker compose --profile tailnet rm -sf ts_lar; remove node; revert config).
   Link from docs/playbooks/README.md. 12. CHANGELOG.md: one line under [Unreleased].

SMOKE KEY (document it):
  docker compose exec -T litellm python3 - <<'PY'
  import json, os, urllib.request
  req = urllib.request.Request("http://127.0.0.1:4000/key/generate", method="POST",
      headers={"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"], "Content-Type": "application/json"},
      data=json.dumps({"key_alias": "lar-tailnet-smoke", "models": ["lar-local", "lar-default"], "duration": "7d"}).encode())
  print(json.load(urllib.request.urlopen(req))["key"])
  PY

12. Open WebUI through LiteLLM (roadmap §3.1a), in the open-webui service: remove OLLAMA_BASE_URL; set ENABLE_OLLAMA_API "false",
   ENABLE_OPENAI_API "true", OPENAI_API_BASE_URL http://litellm:4000/v1, OPENAI_API_KEY ${LAR_OWUI_LITELLM_KEY} (virtual key limited to
   lar-* aliases), ENABLE_FORWARD_USER_INFO_HEADERS "true" (these keys sit in the S1 region of the open-webui service). Add litellm/lar_hooks.py
   (custom callback) and register it in litellm/config.yaml. Scope: the hook acts only on requests made with the "owui" virtual key or a
   lar-* service key; every other key (n8n, helper, the master key) passes through unchanged. async_pre_call_hook POSTs the frozen
   /lar/v1/route/check (§2.3a; built by BUS.1 in wave 2 with placeholder stages) with an iss=svc:litellm X-Lar-Identity token signed with
   LiteLLM's own key (compose secret lar_identity_litellm_key in the S1 region of the litellm service; the hook never holds any other key) and applies the returned model, redactions and canary token; when
   lar_core is unreachable it forces lar-local. Whenever the result is lar-local it also sets the request's fallbacks to [] so a router
   fallback can never leave the box [U: whether the pinned LiteLLM re-runs pre-call hooks on fallback; the static test asserts fallbacks=[]
   either way]. For lar-local it waits for the local_slot lease returned by route/check (§7.5a) and returns HTTP 429 "Lar is busy" after
   the lease timeout. success/failure hooks post lar.agent.run.finished with decision_id and the response text digest (never the text) to /bus/v1/events with
   the same svc:litellm token (the canary scan runs in lar_core).
13. (v1.6) Edge network: compose network "lar_edge" (internal: true, subnet 172.29.0.0/28 [N]) joined by nginx (172.29.0.2), ts_lar
   (static 172.29.0.3) and ts_lar_app (static 172.29.0.4) (v1.7: /auth/edge trusts exactly these two lar_edge addresses). In nginx/conf.d/default.conf add the server "listen 172.29.0.2:8088" skeleton with the /_lar_auth, /lar/ and /d/ locations
   of roadmap §12.2 (v1.8: location /lar/ uses `proxy_pass http://172.20.0.40:8000;` with NO URI part, so /lar/v1/... reaches lar_core unchanged; v1.9: location
   /d/ likewise has NO URI part, so /d/{link_id} reaches lar_core's S8.4 route unchanged, the second allowed prefix;
   tests/contracts/test_nginx_paths.py; put `$lar_edge_key` in an http-level `map` in the include file so both the 8088 and the lf.lan server see it) (auth_request to mcp_gateway /auth/edge, which S2.1 builds; until then they fail closed with 401/502) and empty marked
   regions "lar:S10" (PWA root and headers) and "lar:S8" (/d/ details). $lar_edge_key comes from an include file outside git (human step).
   Add cap_drop [NET_RAW] to ts_lar and ts_lar_app.
CONSTRAINTS: no secrets in git; no Funnel; no host port for ts_lar; do not modify host tailscaled, Gluetun, Pi-hole, UFW, exit-node scripts,
Open WebUI env other than the step-12 keys (S1 region of the open-webui service), mcp-gateway, helper, personal-assistant/. Pin images by digest. bash -n and py_compile must pass. If the LiteLLM image rejects
the fallbacks shape, use the shape its docs accept and say so in the PR body; never drop the fallback silently.

TESTS: smoke-test.sh static passes; guard passes, fails when an AllowFunnel is set true (revert); both compose renders pass.
DONE WHEN (static): check-tailnet-exposure.sh passes on the committed serve configs and fails on negative fixtures (Funnel true, unknown
upstream, LiteLLM off /v1/, host port on ts_lar); docker compose config -q passes for the default, ollama, tailnet and agent-runners
profiles; a config test asserts Open WebUI has no OLLAMA_BASE_URL, ENABLE_OLLAMA_API false and OPENAI_API_BASE_URL http://litellm:4000/v1;
litellm/config.yaml schema test (lar-local without fallback, '*' last); lar_hooks.py unit tests with a fake lar_core (allow, redact,
lar_core down -> lar-local); nginx -t via scripts/lar-nginx-test.sh (v1.7: creates a throwaway network with subnet 172.29.0.0/28, runs the pinned nginx image attached
at 172.29.0.2 with the conf and dummy include files mounted read-only and a fake upstream host map, then removes both; an unattached
container would fail on listen 172.29.0.2 with EADDRNOTAVAIL) on the changed conf. The guard passes for both lar.json and lar-app.json with the complete allowlist and fails for a fixture that maps '/' twice on lar-app.json; a hook test asserts that n8n/helper keys pass through untouched, that an lar-local result sets fallbacks=[] and that lar-local waits for the local slot (429 after timeout); a compose test asserts lar_edge is internal and nginx listens on 8088 only on 172.29.0.2. LIVE (post-run, §18.3 L-S1.1): the owner checklist on
the real tailnet.
PR into lar/s1-edge: "S1.1: tailnet edge (ts_lar Serve) + Ollama in LiteLLM routing table".
```

---
## 4. Section 2 — Lar's agent core (items 4, 5, 6, 41, 42)

Items: (4) tool and connector registry with per-tool permission model · (5) connectors with intent: draft-but-never-send, propose-but-never-book, fail-closed gating · (6) structured partial-results protocol (tool side).

### 4.1 What exists (verified) and what is wrong with it
- `mcp_gateway` is already the right enforcement point: everything Open WebUI calls goes through `POST /call/{tool}` → `invoke()` [V]. It has quotas (`QuotaManager`), an n8n circuit breaker, dedupe, signed proofs and a kill switch (`MCP_EXECUTION_KILL_SWITCH`) [V].
- Holes the gate must close [all V]: (a) `confirm: true` and `approvalToken` are tool arguments, i.e. the model approves itself; (b) `X-LangGraph-Supervised: true` from any token holder skips approval and supervisor; (c) empty `MCP_WRITE_APPROVAL_TOKENS` accepts any token; (d) unknown tools fall through to AFFiNE; (e) `n8n_run_webhook` without `workflowId` skips the allowlist, and the allowlist defaults to empty; (f) `n8n_create_and_activate_workflow` can arm arbitrary flows that use n8n's stored credentials; (g) `/openapi-tools.json` and KB public reads need no token, and nginx's `/api/mcp/` on the oweb vhost is not allowlisted; (h) one shared token, so `tenantId`/`actorId` are caller-asserted (defaults `oweb-default`/`oweb-operator`); (i) the helper's Ask loop writes to Vikunja without the gateway; (j) the four MCP servers listen unauthenticated on ai_network.
- `docs/connectors/catalog.v0.yaml` is the seed of the connector registry [V].

### 4.2 Registry: connector catalog v1 + tool manifests
Connectors stay in `docs/connectors/catalog.v1.yaml` (successor of v0); each tool gets a manifest in `personal-assistant/lar/registry/tools/<connector>/<tool>.yaml` [N]. The gateway loads both at start, validates them, and refuses to start on an invalid manifest (fail closed).

```yaml
# personal-assistant/lar/registry/tools/vikunja/tasks_delete.yaml
apiVersion: lar.registry/v1
kind: Tool
id: vikunja.tasks_delete               # <connector>.<tool>; gateway name stays "tasks_delete"
gateway_name: tasks_delete
connector: vikunja
provider: personal_os                   # module/backend inside mcp_gateway, or "mcp:<server>" for upstream MCP servers
mcp_server: null                        # e.g. "mcp_filesystem" when proxied
version: 1
description: Permanently delete a Vikunja task.
capabilities: [tasks.write]
side_effect:
  class: commit                         # read | draft | propose | commit
  reversible: false
  external: false                       # leaves the owner's systems (email, calendar, webhooks to third parties)?
  irreversible_after_s: 0
scopes: ["vikunja:tasks:delete"]
data:
  sensitivity: personal                 # public | personal | sensitive | secret (§2.2/§2.3a); tags go in privacy.tags
  privacy_class_out: tailnet            # strictest class of what the tool returns
  reads_untrusted_content: false        # true for fetch, playwright, mail, kb (external docs)
confirmation:
  required: always                      # never | policy | always
  preview: {template: "Delete task #{{args.id}}: {{lookup.title}}"}
  downgrade_to: propose                 # how the gate converts a commit it may not run
rate_limits: {per_minute: 10, per_day: 50}
owner:
  principal: "tailnet:<owner-login>"   # S1 identity; who may grant this tool
  surfaces: [chat, dashboard]
verification: {supervisor: true, verifier: "vikunja_task_absent"}
emits: [lar.agent.tool.call.*]
```

Side-effect classes:
| Class | Meaning | Default decision |
|---|---|---|
| `read` | no state change | allow (subject to privacy and rate limits) |
| `draft` | creates an artifact only the owner sees (mail draft, doc in `kb-private/lar/drafts/`) | allow |
| `propose` | creates a pending action awaiting a human (calendar hold proposal, outgoing message proposal) | allow (creates proposal) |
| `commit` | changes state in a system (send, book, delete, activate workflow, publish) | **require_confirmation** unless a policy rule allows; external or irreversible commits are always converted to proposals |

Existing tools classified (initial manifests): `kb_list_objects/get_object/extract_text/search`, `tasks_list/due`, `notify_status`, `n8n_list_*/get_*/diagnose/reference`, `n8n_mcp_*` → read · `kb_put_object` to `kb-private/lar/drafts/` → draft, elsewhere → commit reversible · `kb_index_document`, `tasks_create`, `tasks_complete` → commit, reversible, internal · `tasks_delete`, `n8n_delete_*` → commit irreversible · `notify_publish` default topic → commit reversible internal, other topic → commit external · `n8n_create/update/activate/deactivate/create_and_activate_workflow` → commit (activation = external until the workflow's own manifest says otherwise) · `n8n_run_webhook` → commit, external unless the target workflow manifest declares otherwise · AFFiNE tools → read or commit per tool, **unregistered = denied**.

### 4.3 Policy model and evaluation API
Policy file `personal-assistant/lar/policy.yaml` [N]; rules are evaluated in order, first match wins, **no match = deny**.
```yaml
apiVersion: lar.policy/v1
defaults: {decision: deny}
autonomy_level: 1          # 0 = read only, 1 = internal reversible commits allowed, 2 = + selected external with standing approval
rules:
  - id: reads
    match: {side_effect: read}
    decision: allow
  - id: drafts-and-proposals
    match: {side_effect: [draft, propose]}
    decision: allow
  - id: tainted-run-commits                      # prompt-injection guard
    match: {side_effect: commit, run.tainted: true}
    decision: allow_as_proposal
  - id: external-or-irreversible
    match: {side_effect: commit, any: [{external: true}, {reversible: false}]}
    decision: allow_as_proposal
  - id: internal-reversible-owner
    match: {side_effect: commit, external: false, reversible: true, principal.is_ns_owner: true, autonomy_level_gte: 1}   # the principal owns the namespace of the request (§13.2)
    decision: allow
    obligations: [verify_after, log_activity]
  - id: scheduler-no-subscription-runners
    match: {actor.kind: scheduler, tool.provider_in: [claude_code]}
    decision: deny
```

Evaluation API (in-process in `mcp_gateway`, also exposed for `lar_core` and tests):
```json
// POST /policy/v1/evaluate  (X-Lar-Identity: iss=svc:<caller> token, §2.3a)
{
  "request_id": "01JF…",
  "tool": "tasks_delete",
  "arguments_hash": "sha256:…",
  "arguments_preview": {"id": 42},
  "principal": {"id": "tailnet:you@example.com", "role": "owner", "surface": "chat", "device": "macbook"},
  "actor": {"kind": "lar", "run_id": "01JF…", "parent_call_id": null},
  "run": {"tainted": false, "taint_sources": [], "privacy_floor": "cloud_ok"},
  "context": {"autonomy_level": 1, "time": "2026-12-04T20:10:00Z", "budget_ok": true}
}
// 200
{
  "decision": "allow" | "allow_as_draft" | "allow_as_proposal" | "require_confirmation" | "deny",
  "rule_id": "external-or-irreversible",
  "reasons": ["side_effect=commit", "reversible=false"],
  "obligations": ["verify_after", "log_activity"],
  "proposal": {"ttl_s": 86400, "preview": "Delete task #42: Renew passport"},
  "failure_class": null,
  "policy_version": "sha256:…",
  "decided_at": "2026-12-04T20:10:00.120Z"
}
```
Every evaluation is audited as `lar.agent.tool.call.decided` (bus) with the full request minus raw arguments (hash + preview only).

### 4.3a Gate mode: shadow → enforce (v1.5 correction)
`LAR_GATE_MODE` is a real switch with an owner, a precondition and a deadline; the build is not complete in shadow.
- **Config:** `env.example` (coordinator region): `LAR_GATE_MODE=enforce` (default from v1.5) and `LAR_GATE_SHADOW_UNTIL=` (ISO date, required when the mode is `shadow`, at most 14 days ahead). Both `mcp_gateway` and `lar_core` read them.
- **Startup sequence** (`mcp_gateway` and `lar_core`, in this order):
  1. load `VALUES.md` / `values/<ns>.md` (missing or unparsable → that namespace is read-only, §item 45);
  2. load `policy.yaml`; verify the hard rules are present and on top (`lar-sovereignty-check` logic); failure → **read-only** (no commit-class tool runs);
  3. load the approval public key `confirm.pub` (mounted read-only; `mcp_gateway` additionally loads its private `sk_confirm` compose secret); missing → read-only in enforce mode;
  4. resolve the mode: `shadow` only if `LAR_GATE_SHADOW_UNTIL` is set and in the future; otherwise `enforce` (an expired shadow date switches to enforce and raises a card);
  5. emit `lar.agent.gate.mode {mode, until, policy_sha, values_sha}` and an activity row;
  6. only then open the HTTP routes.
- **Legacy behaviour (the one statement, v1.7 fail closed; §2.3a, §4.4 step 1 and §19 repeat it):** an unsigned call has no namespace and no principal; it may read and draft with the baseline tools in `docs/lar/contracts/legacy_tools.txt` only; every legacy commit-class call is denied with 403 `NEEDS_IDENTITY` in `enforce` and executes as before only in `shadow`; Lar-added tools and `lar_core` endpoints return 401 without a signed token. Callers that need commits (n8n) use their own `svc:` token and owner binding (§2.3a).
- **Shadow semantics:** decisions are computed and logged as `lar.agent.gate.shadow_would_deny`; only **pre-Lar legacy tool paths** execute as before. Every Lar-added commit-class tool (memory commit, delivery, delegation, host actions) is enforced even in shadow.
- **Who flips it, when:**
  - **During the marathon:** slices run their tests in both modes. At the final integration pass the coordinator asserts the repo default is `enforce` and runs the enforce-mode gate suite (`tests/contracts/test_gate_enforce.py`); **completion requires it green** (§17.0).
  - **On the live host (post-run, §18.3):** the owner sets the mode. Precondition for `enforce`: confirm key installed, policy loaded (startup event shows both shas), and, if the owner chose a shadow observation window, its `shadow_would_deny` report reviewed. The owner flips with `./lifeforge.sh lar gate enforce` (writes `.env`, restarts `mcp_gateway` and `lar_core`).
- **Rollback:** `./lifeforge.sh lar gate shadow --until <date ≤ 14 days>` (owner only; logged; auto-expires to enforce).

### 4.4 Gating enforcement point and proposals
Insert `lar_gate.enforce()` in `mcp-gateway/app.py` `invoke()` **right after `_apply_contract_defaults()` and before `_policy_check()`/`_enforce_write_approval()`/supervisor delegation**:
1. Resolve principal: from the signed `X-Lar-Identity` token (§2.3a; issuers `edge`, `owui`, `svc:*`). A call without a token is a legacy call. **Legacy behaviour (single statement, v1.7):** an unsigned call has no namespace and no principal; it may read and draft with the baseline tools in `docs/lar/contracts/legacy_tools.txt` only; every legacy commit-class call is denied with 403 `NEEDS_IDENTITY` in `enforce` and executes as before only in `shadow`; Lar-added tools and `lar_core` endpoints return 401 without a signed token.
2. Look up the manifest by `gateway_name`; unknown → deny (`POLICY_DENIED`), replacing the AFFiNE fall-through.
3. Strip model-supplied authority: remove `confirm`, `approvalToken` from arguments before evaluation (kept as `intent_confirm` hint only).
4. Evaluate policy. `allow` → continue into the existing pipeline (quota, supervisor, dedupe, proof). `allow_as_proposal` / `require_confirmation` → write `lar.proposals` row, return a tool result `{"status":"proposed","proposal_id":…,"preview":…,"expires_at":…}` so the model can tell the owner what is waiting. `deny` → 403 with `failure_class`.
5. Replace the `X-LangGraph-Supervised` boolean with `X-Lar-Internal-Sig: HMAC(LAR_SUPERVISOR_KEY, request_id|tool|arguments_hash)` (compose secret in `mcp_gateway` and `langgraph_supervisor` only, v1.7); unsigned header = ignored. **v1.8:** the marker alone never authorises the callback. Before delegating, the gateway stores a delegation ticket and sends an `iss=svc:mcp_gateway` token carrying `act`; the supervisor's re-invoke carries an `iss=svc:langgraph_supervisor` token with the same `act`. It executes under the original decision only when it matches the ticket (§2.3a "Relayed calls and the supervisor callback"), so a confirmed proposal on a supervisor-delegated tool is not rejected as a legacy commit.
6. Emit `lar.agent.tool.call.requested` / `decided` / `started` / `completed|failed` events.

```sql
-- personal-assistant/lar/migrations/002_registry_proposals.sql  [N]
CREATE TABLE lar.proposals (
  id            text PRIMARY KEY,                -- ULID
  ns            text NOT NULL,                   -- §2.3a; RLS below
  run_id        text, call_id text,
  tool          text NOT NULL,
  arguments     jsonb NOT NULL,                  -- v1.7: ciphertext under the proposal's per-record key (secrets.py); events carry arguments_hash + proposal_id only
  arguments_hash text NOT NULL,
  preview       text NOT NULL,                   -- v1.8: ciphertext under the same per-record key as arguments; rendered at read time
  principal     text NOT NULL,
  side_effect   text NOT NULL, external boolean NOT NULL, reversible boolean NOT NULL,
  status        text NOT NULL CHECK (status IN ('pending','confirmed','rejected','expired','executed','failed')),
  edited_arguments jsonb,                         -- owner edits before confirming (S4 learns from the diff)
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  resolved_at timestamptz, resolved_by text, result jsonb
);
ALTER TABLE lar.proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.proposals USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
Confirmation API (called from the dashboard/PWA card through nginx, **never by the model**; Open WebUI shows a link to the card instead of confirming itself, because its identity is `iss=owui`):
```
POST /proposals/{id}/confirm   headers: X-Lar-Identity (iss=edge, §2.3a), X-Lar-NS, X-Lar-Confirm-Nonce
     body: {"edited_arguments": {...} | null}
  X-Lar-Confirm-Nonce: random, single use, 15-minute expiry, bound to (proposal_id, arguments_hash, sub) when the card is rendered.
  The gateway checks that the edge token's sub owns the proposal's namespace (lar.namespaces.principals), then signs the approval
  record {proposal_id, arguments_hash, sub, ns, exp, jti} with sk_confirm (Ed25519, held only by mcp_gateway, §2.3a). Verifiers
  (lar-hostd tier-2, wrappers, lar_core) hold only confirm.pub. There is no token-minting endpoint for services. Gateway re-evaluates policy with decision forced to execute, then runs the normal
  pipeline (supervisor verification included) and emits lar.agent.proposal.executed.
POST /proposals/{id}/reject    {"reason": "..."}
GET  /proposals?status=pending
```
S6's universal draft-then-confirm reuses exactly this table and these endpoints.

### 4.5 Connectors with intent
| Connector | Intent rule | Mechanism |
|---|---|---|
| Mail (planned; `mail-to-task` in catalog v0) | draft, never send | only `mail.draft_create` (IMAP APPEND to Drafts) is registered; no send tool exists. Sending is the owner's action in their mail client |
| Calendar (new) | propose, never book | `calendar.propose_slot` writes a proposal + ICS preview; the owner accepts in their calendar or via proposal confirm which creates a tentative hold only |
| ntfy | internal push ok, other topics proposed | `notify_publish` default topic → allow; other topic → proposal |
| Vikunja | internal reversible writes allowed at autonomy 1; delete proposed | manifests above |
| n8n | workflows are connectors | each workflow under `n8n-workflows/` gets a manifest (`side_effect`, `external`); `n8n_run_webhook` requires a registered `workflowId`; create/activate always proposals; `N8N_ALLOWED_WORKFLOW_IDS` must be non-empty for Lar |
| agent_runner | owner-initiated; `edit` = commit internal reversible in an allowlisted workspace | manifests `agent.claude_code.run`, `agent.cursor.run` |
| MCP servers | behind the gateway | gateway acts as MCP client to `http://mcp_filesystem:3001/sse` etc. on a new internal network `mcp_internal`; filesystem writes only under `/shared/lar-drafts`; fetch/playwright `reads_untrusted_content: true`, egress denies 172.16.0.0/12, 10.0.0.0/8, 192.168.0.0/16 |

**Fail-closed rules:** registry invalid → gateway refuses to start; policy engine error → deny; bus insert fails for a commit → deny (no unaudited commit); proposal store down → deny commits, reads continue; unknown tool → deny; principal unresolved → reads only.

### 4.6 Item 6 — tool-side partial results (S2 owns) vs UI protocol (S3 owns)
**S2 owns:** that every tool call emits typed `lar.agent.tool.*` events; their data schemas; per-call `seq`; size limits; the untrusted marking; and terminal-state guarantees (exactly one of completed/failed/cancelled). **S3 owns:** how chunks become cards, coalescing/throttling, the latency dispatcher, transport to surfaces, rendering and motion.

| Type | `data` schema |
|---|---|
| `call.requested` | `{call_id, tool, arguments_hash, arguments_ref, side_effect}` (v1.7: `arguments_ref` = `lar://call_parts/<call_id>#args`; no preview) |
| `call.decided` | `{call_id, decision, rule_id, proposal_id?}` |
| `call.started` | `{call_id, expected_ms?, steps_total?}` |
| `call.progress` | `{call_id, step, steps_total?, label_code, pct?}` (≤ 4/s per call) |
| `call.partial` | `{call_id, part_index, mime: "text/plain"|"application/json"|"text/markdown", data_ref, final_part: bool}` (v1.7: the chunk is stored in `lar.call_parts` under the call's key; never inline) |
| `call.artifact` | `{call_id, artifact_id, kind: table|chart|file|draft|proposal, data_ref}` |
| `call.log` | `{call_id, level, code, data_ref?}` (not shown to UI by default) |
| `call.completed` | `{call_id, result_ref, verification: {verified, reason_code}, duration_ms}` |
| `call.failed` | `{call_id, failure_class, retryable, code}` (the UI sentence comes from the failure-class catalog) |
| `call.cancelled` | `{call_id, by: user|dispatcher|timeout}` |

All tool-output-bearing types carry `privacy.content_trust: "untrusted"`. Existing one-shot tools emit `started` + `completed`; streaming sources (agent_runner SSE, KB extract, n8n execution polling, MCP progress notifications) emit `partial`/`progress`.

### 4.7 File-by-file delta (S2)
| Path | Today | Change |
|---|---|---|
| `mcp-gateway/app.py` | `invoke()` as above [V] | call `lar_gate.enforce()`; unknown tool → deny; signed internal header replaces `X-LangGraph-Supervised`; `_check_auth` on `/openapi-tools.json`; `confirm`/`approvalToken` stripped; proposal endpoints; bus events |
| `mcp-gateway/lar_registry.py`, `lar_policy.py`, `lar_gate.py`, `lar_proposals.py`, `lar_bus.py` | absent | new modules |
| `mcp-gateway/personal_os.py` | `confirm` checks [V] | keep checks but gate makes them non-authoritative |
| `mcp-gateway/requirements.txt` | fastapi, mcp, httpx, minio, pydantic [V] | + `psycopg[binary]`, `redis`, `PyYAML`, `jsonschema`, `pytest` (dev) |
| `mcp-gateway/Dockerfile` | copies app.py, personal_os.py [V] | copy new modules + registry mount |
| `mcp-gateway/tests/` | absent (no suite in repo [V]) | pytest for registry, policy, gate, proposals |
| `langgraph-supervisor/app.py` | sends `X-LangGraph-Supervised` [U exact header use] | sign `X-Lar-Internal-Sig` |
| `personal-assistant/lar/registry/**`, `policy.yaml`, `migrations/00{1,2}_*.sql` | absent | new |
| `docs/connectors/catalog.v1.yaml` | v0 exists [V] | new v1 referencing manifests |
| `docker-compose.yml` | mcp-tools always on [V] | `mcp_internal` network; mcp-tools profile `mcp-tools`; gateway env `LAR_DB_URL`; compose secret `lar_supervisor_key` (gateway + supervisor only); gateway-only compose secrets `lar_confirm_key`, `lar_identity_edge_key`, `lar_identity_owui_key` (§2.3a); registry volume |
| `helper/uploader.py` | Ask tools direct to Vikunja/MinIO [V] | call gateway `/call/{tool}` with helper's own principal |
| `nginx/conf.d/default.conf` | `/api/mcp/` not allowlisted [V] | allowlist include on `/api/mcp/`; `/proposals/` routed via `/assistant/` |
| `mcp-tools/*/Dockerfile` | `@latest` [V] | pin versions (see `suggestions/website/mcp-tool-build-pin-contract.md`) |
| `scripts/lar-gate-check.sh` | absent | runs pytest + registry lint in smoke test |

### 4.8 Handoff contracts (S2 → later; consuming S1)
| To | Contract |
|---|---|
| S3 | `lar.agent.tool.*` stream (4.6), `call_id`/`run_id`/`seq` ordering, terminal-state guarantee, `ui.render` hint per manifest (`progressive` for long tools) |
| S4 | memory operations are tools: `memory.search` (read), `memory.propose` (draft), `memory.commit` (commit internal reversible; people/standing decisions require confirmation), `memory.retract` (commit, always confirmed) |
| S5 | scheduler calls tools with `actor.kind: scheduler`; policy forbids subscription runners and external commits without standing approval; budget check in `context.budget_ok` |
| S6 | `call.decided` + proposals = activity log source; failure classes on every failed/denied call; proposal endpoints are the universal confirm path |
| from S1 | principal (Serve headers), route catalog for tools that call models, `agent_runner` API, provider `allowed_triggers` |

### 4.9 Risks and failure modes (S2)
| Risk | Failure mode | Mitigation |
|---|---|---|
| Prompt injection via tool output | fetched page / document / mail tells the model to call a commit tool | `content_trust: untrusted`, delimited in prompts; run taint flag set whenever an untrusted-reading tool returns; tainted runs can only create proposals; previews show the exact arguments |
| MCP servers bypassing the gateway | OWUI or any container calls `mcp_*:300x` directly | move them to `mcp_internal` (only `mcp_gateway` attached), profile-gate, remove direct OWUI connections; guard script checks compose networks |
| Filesystem over-permission | RW on `mcp_shared` (also mirrored into KB) | RO mount of `/shared`, RW only `/shared/lar-drafts`; manifest classes |
| Playwright over-permission | `--allowed-hosts *`, can reach internal services | egress allowlist; deny RFC1918 + 172.20.0.0/16; untrusted marking |
| n8n webhooks as side-channel sends | model builds/arms a flow that mails or posts with stored credentials | create/activate = proposal; webhook only for registered workflow IDs; allowlist non-empty; workflow manifests declare `external` |
| Self-approval | model passes `confirm`/`approvalToken` | stripped; only human-minted confirm tokens execute |
| Header bypass | `X-LangGraph-Supervised` spoofed | HMAC-signed internal header |
| Shared token | identity spoofing via `actorId` | per-service `svc:*` identity tokens + Ed25519 `X-Lar-Identity` (§2.3a); legacy (unsigned) calls → baseline reads/drafts only, no namespace, commits denied 403 in enforce (v1.7) |
| Policy outage | gate errors | fail closed; reads may degrade to cached registry; kill switch kept |
| Proposal fatigue | too many confirmations | autonomy level 1 for internal reversible; batch confirm in S6; S4 learns standing approvals as memory (`standing_decision`) |
| JSON stores | slow at 20k items | proofs/dedupe/DLQ move to Postgres in S2.2 |

### 4.10 Cursor prompt — S2.1 (self-contained)
```text
Repo: TechUties/LifeForge, branch dev (base 922c311 plus any merged S1.1/BUS.1 work). Read AGENTS.md first.
LifeForge is a Docker Compose stack. The tool layer is mcp-gateway/app.py (FastAPI on :9002, ~2.5k lines) plus mcp-gateway/personal_os.py.
Open WebUI calls POST /call/{tool_name}, which builds an InvokePayload and calls invoke(). There is no unit-test suite in the repo.

SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 4, 6, 24); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: add a tool registry, a default-deny policy engine and a gate in invoke() so that no write tool executes without a policy decision, and
commit-class actions that are external or irreversible become proposals that only a human-bound token can execute.

VERIFIED CURRENT BEHAVIOUR (fix these):
- _is_write_tool() is a hard-coded set; MCP_WRITE_APPROVAL_REQUIRED defaults false; empty MCP_WRITE_APPROVAL_TOKENS accepts any token;
  approvalToken can come from tool arguments.
- personal_os.py requires confirm=true as a TOOL ARGUMENT for tasks_create/complete/delete and non-default notify_publish (model-supplied).
- Any caller with MCP_GATEWAY_TOKEN can send header X-LangGraph-Supervised: true to skip approval and supervisor delegation.
- In invoke()._execute(), a tool name that is not n8n_/kb_/tasks_/notify_ is forwarded to affine_conn.call_tool (route-by-default).
- GET /openapi-tools.json has no auth.
- Tools today: 16 n8n_* (incl. n8n_run_webhook, n8n_create_and_activate_workflow, n8n_delete_*), 5 n8n_mcp_*, 6 kb_*, tasks_list/create/
  complete/due/delete, notify_publish/status, plus AFFiNE tools discovered at runtime.

BUILD:
1. personal-assistant/lar/registry/tools/<connector>/<tool>.yaml: one manifest per built-in tool using this schema (apiVersion lar.registry/v1,
   kind Tool, id, gateway_name, connector, provider, mcp_server, version, description, capabilities[], side_effect{class: read|draft|propose|commit,
   reversible, external}, scopes[], data{sensitivity: public|personal|sensitive|secret, tags[], privacy_class_out, reads_untrusted_content}, confirmation{required:
   never|policy|always, preview.template, downgrade_to}, rate_limits{per_minute, per_day}, owner{principal, surfaces[]}, verification{supervisor}).
   Classification: kb/tasks_list/tasks_due/notify_status/n8n list|get|diagnose|reference/n8n_mcp_* = read; kb_put_object = commit reversible
   internal (draft when key starts with "lar/drafts/" in kb-private); kb_index_document, tasks_create, tasks_complete = commit reversible internal;
   tasks_delete, n8n_delete_* = commit irreversible; notify_publish = commit reversible internal (external=true when topic != NTFY_DEFAULT_TOPIC);
   n8n_create/update/activate/deactivate/create_and_activate_workflow and n8n_run_webhook = commit external.
   Also docs/connectors/catalog.v1.yaml listing connectors (vikunja, ntfy, n8n, kb, affine) with tool ids; keep catalog.v0.yaml.
2. personal-assistant/lar/policy.yaml: ordered rules, first match wins, default deny:
   reads allow; draft/propose allow; commit with run.tainted -> allow_as_proposal; commit external or irreversible -> allow_as_proposal;
   commit internal reversible by a principal with principal.is_ns_owner=true (the verified token's sub is in
   lar.namespaces.principals for the call's ns) at autonomy_level>=1 -> allow with obligations [verify_after, log_activity].
3. mcp-gateway/lar_registry.py (load + jsonschema-validate manifests; refuse startup on any invalid manifest), lar_policy.py (pure function
   evaluate(request)->decision with shapes: request {request_id, tool, arguments_hash, arguments_preview, principal{id, role, surface, device},
   actor{kind, run_id}, run{tainted, taint_sources}, context{autonomy_level, budget_ok}}; decision {decision: allow|allow_as_draft|
   allow_as_proposal|require_confirmation|deny, rule_id, reasons[], obligations[], proposal{ttl_s, preview}, failure_class, policy_version,
   decided_at}), lar_proposals.py (Postgres table lar.proposals; see SQL below), lar_gate.py (enforce()).
4. In app.py invoke(): right after _apply_contract_defaults(payload, rid) call lar_gate.enforce(). It must: resolve principal from the signed
   X-Lar-Identity token (§2.3a: Ed25519, iss edge|owui|svc:*, X-Lar-NS must match; verify with the issuer public keys); a call without a
   token is a legacy call with NO namespace and no principal (v1.7 fail closed): baseline tools from docs/lar/contracts/legacy_tools.txt
   may read and draft; legacy commit-class calls -> 403 NEEDS_IDENTITY in enforce (execute as before only in shadow); Lar-added tools -> 401;
   the only lar.* write is a content-free audit event in the reserved namespace system:legacy (§2.3a, §4.3a);
   look up the manifest (unknown tool -> HTTP 403 {"failure_class":"POLICY_DENIED"} and NEVER fall through to AFFiNE; AFFiNE tools are allowed
   only if a manifest exists, else denied); remove "confirm" and "approvalToken" from arguments before evaluation; evaluate; on
   allow_as_proposal/require_confirmation insert a proposal and return {"status":"proposed","proposal_id","preview","expires_at"} as the tool
   result (HTTP 200); on deny return 403 with failure_class. Replace the X-LangGraph-Supervised check with X-Lar-Internal-Sig =
   HMAC_SHA256(LAR_SUPERVISOR_KEY, request_id|tool|arguments_hash) (compose secret lar_supervisor_key, mounted only into mcp_gateway and
   langgraph_supervisor; n8n and LiteLLM never get it); unsigned/invalid = treated as not supervised. Update langgraph-supervisor/app.py
   to send the signed header, only inside its lar:S2 region (region map §17.1b). Add _check_auth to GET /openapi-tools.json.
   v1.8 supervisor callback (roadmap §2.3a "Relayed calls and the supervisor callback"): before _invoke_langgraph_supervisor, store a
   single-use in-process delegation ticket {request_id, tool, arguments_hash, ns, decision_id, act, proposal_id, exp} and send an
   iss=svc:mcp_gateway X-Lar-Identity token (aud langgraph_supervisor) whose act is the verified origin (direct caller token -> scope turn;
   confirmed proposal -> the confirming edge token; relayed call -> incoming act unchanged). In the lar:S2 region of langgraph-supervisor/app.py,
   _gateway_invoke verifies that token and sends its own iss=svc:langgraph_supervisor token with the same act and X-Lar-NS plus the HMAC
   marker (its identity key is a compose secret in compose/lar/s2.yml). In invoke(), a call with the marker plus a supervisor token that
   matches an unexpired, unused ticket on request_id, tool, arguments_hash and act.origin_jti consumes the ticket and runs the execution leg
   under the original decision (no re-evaluation, no new proposal, never the legacy path); anything else with the marker -> 403 POLICY_DENIED.
   Verify act on every svc token that is NOT a ticket-matched supervisor callback: issuer allowed to carry act, then
   lar.act_scope_valid(scope, sub, ns, origin_jti, act_exp) (BUS.1 platform function; delegation: and schedule: stay false until S2.3 / S5.1
   add their functions). A ticket-matched supervisor callback is checked only against the act stored in its ticket (v1.9; equality, no
   re-scoping), so a callback for a confirmed proposal or an allow is never rejected by the scope check. On accepting any iss=edge/owui
   token, insert its (jti, aud, ns, sub, iss, verified_at, exp) into lar.origin_jti (ON CONFLICT -> replay -> reject; roadmap §2.3a v1.9). Policy evaluates ownership and autonomy level
   against act.sub. A static test asserts the Dockerfile CMD has no --workers.
5. Proposal endpoints in app.py: POST /proposals/{id}/confirm (requires an iss=edge X-Lar-Identity whose sub owns the proposal ns and X-Lar-Confirm-Nonce;
   signs the approval record with sk_confirm (Ed25519 compose secret readable only by mcp_gateway); svc and owui issuers are rejected;
   optional edited_arguments re-hashed and re-previewed); POST /proposals/{id}/reject; GET /proposals?status=pending; GET
   /proposals/{id}/card (edge token; renders the preview and issues the single-use nonce). No service token can obtain a confirmation. Confirm runs the original pipeline (quota, supervisor, dedupe, proof).
6. Events: write lar.agent.tool.call.requested|decided|started|completed|failed and lar.agent.proposal.created|confirmed|rejected|executed
   rows to Postgres lar.events using the envelope fields specversion "lar.1", id (ULID), type, source "lifeforge://vm/mcp_gateway", time (UTC),
   correlation{run_id, call_id}, actor, privacy{class, sensitivity, content_trust}, data. Every event also carries namespace (the
   proposal's ns) and privacy.tags (§2.2, §2.3a). v1.7 content rule (§2.2): data holds ids, hashes, enums and data_refs only; arguments,
   previews, partial output and results go to lar.call_parts (migration 002, ns + RLS via lar.ns_visible, per-call key via the platform
   secrets.py, rows deleted after 14 days by a cleanup task in mcp_gateway) or to lar.proposals (ciphertext under the proposal key). Events are written with lar_bus.publish() (BUS.1 is merged before wave 3); this slice never
   creates or edits 001_bus.sql. A failed event insert for a commit = deny.
7. SQL personal-assistant/lar/migrations/002_registry_proposals.sql:
   CREATE TABLE lar.proposals (id text PRIMARY KEY, ns text NOT NULL, run_id text, call_id text, tool text NOT NULL, arguments jsonb NOT NULL,
   arguments_hash text NOT NULL, preview text NOT NULL, principal text NOT NULL, side_effect text NOT NULL, external boolean NOT NULL,
   reversible boolean NOT NULL, status text NOT NULL CHECK (status IN ('pending','confirmed','rejected','expired','executed','failed')),
   edited_arguments jsonb, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, resolved_at timestamptz,
   resolved_by text, result jsonb); ALTER TABLE lar.proposals ENABLE ROW LEVEL SECURITY; CREATE POLICY ns_isolation ON lar.proposals
   USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns')) (lar.ns_visible exists from BUS.1's 001_bus.sql, §2.4a).
   Gateway connects with LAR_DB_URL (postgresql://.../lar); add env + compose wiring; create database "lar" idempotently the way
   lifeforge.sh ensure_vikunja_database() creates the Vikunja DB.
8. requirements: psycopg[binary], PyYAML, jsonschema (pin versions); Dockerfile copies new modules; compose mounts
   ./personal-assistant/lar:/app/lar:ro for mcp_gateway; env.example documents LAR_DB_URL and LAR_AUTONOMY_LEVEL (default 1); keys are compose secrets, never env:
   lifeforge.sh generate-secrets creates secrets/lar_supervisor_key (0400, git-ignored) if missing; mount it as a compose secret into
   mcp_gateway (your region) and langgraph_supervisor (compose/lar/s2.yml), and into nothing else (v1.7 key split).

9. Gate mode (roadmap §4.3a): env.example LAR_GATE_MODE=enforce (default) and LAR_GATE_SHADOW_UNTIL=; startup sequence values -> policy hard
   rules -> confirm key -> mode resolution (expired shadow -> enforce) -> emit lar.agent.gate.mode -> open routes; shadow logs
   lar.agent.gate.shadow_would_deny and enforces every Lar-added commit tool anyway; lifeforge.sh lar gate enforce|shadow --until (owner
   command, coordinator region). tests/contracts/test_gate_enforce.py is the coordinator's (CONTRACT.0, against the frozen gate API);
   add your enforce-mode cases as fixtures in mcp-gateway/tests/gate_enforce_cases/*.yaml, which that test loads (v1.7 ownership).
10. Ownership moves (v1.6, rule 9 root cause): this slice also creates the memory tool manifests
   personal-assistant/lar/registry/tools/memory/*.yaml (memory.search, memory.write_proposal, memory.correct; shapes per roadmap §6.2) and
   the mcp_gateway provider "lar_core" that forwards those tools to http://172.20.0.40:8000/lar/v1/memory/* with an svc:mcp_gateway identity
   token carrying act = the verified caller (§2.3a, v1.7; unsigned/legacy callers get 401 on these tools). Until S4.1 merges, the provider returns HTTP 503 {failure_class: TOOL_UNAVAILABLE}. S4.1 implements the endpoints only. This slice
   also adds the nginx location /lar/proposals/ (S2 region of nginx/conf.d/default.conf) with auth_request to /auth/edge (v1.8: proxy_pass
   http://172.20.0.26:9002/proposals/, a deliberate prefix replacement because the gateway serves /proposals/...; the same location in the lf.lan
   server uses auth_request /_lar_auth_lan, so the LAN Live panel can confirm within the amr rules; v1.9: this slice also creates that internal
   location in the S2 region of the lf.lan server, so it exists in the same wave as its first user: location = /_lar_auth_lan { internal;
   proxy_pass http://172.20.0.26:9002/auth/edge; proxy_pass_request_body off; proxy_set_header Content-Length ""; proxy_set_header
   Tailscale-User-Login ""; proxy_set_header X-Edge-Origin "lan"; proxy_set_header X-Edge-Remote $remote_addr; proxy_set_header X-Edge-Key
   $lar_edge_key; }; S3.1 reuses it), and mcp_gateway
   GET /auth/edge, which mints iss=edge tokens (§2.3a). v1.7: /auth/edge reads the Serve identity header only when X-Edge-Remote is a
   sidecar's lar_edge address (ts_lar 172.29.0.3, ts_lar_app 172.29.0.4) and X-Edge-Key matches (amr tailnet); for X-Edge-Origin lan it
   maps an X-Edge-Remote inside LAR_LAN_OWNER_CIDRS (owner-set env, empty = disabled; a test rejects 172.20.0.0/16, 172.29.0.0/28 and any
   Docker gateway address) to the owner with amr lan, ignoring any identity header. Confirm of tier-2 or external/irreversible proposals
   requires amr tailnet or lan+passkey (Pocket ID step-up; §2.3a).
TESTS (mcp-gateway/tests/, pytest, no network; fake DB via a small adapter or sqlite-compatible shim for unit tests only; v1.9: the act and
supervisor-callback cases of tests/contracts/test_relay_act.py run against a real Postgres (testcontainers or initdb/pg_ctl), never a fake):
- every built-in tool has exactly one valid manifest; an invalid manifest makes registry load raise.
- policy: read allow; tasks_create allow for owner; tasks_delete -> allow_as_proposal; n8n_run_webhook -> allow_as_proposal; tainted run +
  tasks_create -> allow_as_proposal; unknown principal role + commit -> deny; no rule match -> deny.
- gate: unknown tool returns 403 POLICY_DENIED and affine_conn.call_tool is never called; "confirm": true in arguments does not change the
  decision; X-LangGraph-Supervised: true without signature does not skip anything; proposal confirm with a wrong/expired/reused token fails;
  valid token executes once.
- scripts/lar-gate-check.sh runs pytest + manifest lint; scripts/smoke-test.sh calls it.
ALSO: add scripts/lar-sovereignty-check.py (Sovereignty Loop gate check): fail if a commit-class manifest has no policy rule more specific
than default deny plus a confirmation/delegation/proposal path, if a tool has no activity projection, or if any rule sits above the hard rules.
CONSTRAINTS: keep existing quotas, circuit breaker, dedupe, proofs, kill switch and supervisor verification; do not change n8n/KB/Vikunja
behaviour for allowed calls; no secrets in git; python3 -m py_compile passes for all modules.
DONE WHEN (static): pytest with fakes: every built-in tool has a valid manifest; policy fixtures decide as specified; in
LAR_GATE_MODE=enforce a commit-class call without a confirm token returns a proposal and executes only with a minted token (respx fake
Vikunja delete) and emits lar.agent.proposal.executed; in shadow mode the decision is logged as lar.agent.gate.shadow_would_deny, Lar-added
commit tools are still enforced, and an expired LAR_GATE_SHADOW_UNTIL resolves to enforce; startup without the confirm key in enforce is
read-only; scripts/lar-sovereignty-check.py passes; smoke-test.sh static checks pass. Identity contract test passes (tests/contracts/test_identity.py: forged, unsigned, expired, replayed, wrong-issuer and svc-with-human-sub tokens rejected); a confirm with an owui or svc token is rejected; v1.8: tests/contracts/test_relay_act.py passes for the supervisor-callback and act cases (a confirmed tasks_delete-style proposal on a supervisor-delegated fixture tool executes once in enforce through a fake supervisor that re-invokes like the repo's _gateway_invoke; ticketless, reused, mismatched and expired callbacks are denied and never become legacy calls; act with an unknown origin, a non-relay issuer or used for confirm is rejected; v1.9 cases A (gateway-originated turn via lar.origin_jti,
incl. the memory forwarder) and B (confirmed-proposal callback checked against the ticket's act) pass against a real Postgres); the memory provider returns TOOL_UNAVAILABLE against a fake absent lar_core. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. LIVE (§18.3 L-S2.1): the Open WebUI delete-task flow
in a running stack.
PR: "S2.1: tool registry, default-deny policy, gate and proposals in mcp_gateway".
```

---
### 4.11 Item 41 — Shared-space authorship boundary (hard policy rule)
**Rule:** Lar may watch, summarize and prepare in shared spaces, but **never sends as the owner where others can read and reply**. The single exception is a **declared lane**: a space the owner explicitly opened to Lar, where every message carries the attribution "Lar on behalf of Sebastian". Owner confirmation does not lift the rule; outside a lane, Lar hands the draft to the owner, who sends it.

Manifest additions (every commit-class tool):
```yaml
communication:
  speaks_as: owner | lar | system        # whose voice the message is in
  audience_fn: vikunja.project_members   # adapter that returns private | one_to_one | shared | public for the given arguments
  attribution_field: body                # where the gate inserts and verifies the attribution
```
Unknown audience counts as `shared` (fail closed). `n8n_run_webhook` and AFFiNE tools without an adapter are treated as `shared`; `notify_publish` to a topic other than `NTFY_DEFAULT_TOPIC` is `shared`.

Lane record:
```sql
CREATE TABLE lar.lanes (
  lane_id text PRIMARY KEY, space_ref text NOT NULL,           -- e.g. vikunja:project:42, ntfy:topic:family
  attribution text NOT NULL,                -- set from the namespace owner's display name, e.g. 'Lar on behalf of Sebastian'
  ns text NOT NULL,
  allowed_tools text[] NOT NULL, declared_by text NOT NULL, declared_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz, revoked_at timestamptz, announce_event text  -- id of the message telling members the lane exists
);
ALTER TABLE lar.lanes ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lanes USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
Policy (inserted at the **top** of `policy.yaml`, before tainted-run, delegation and autonomy rules; not overridable by autonomy level, standing delegation or urgency override):
```yaml
- id: authorship-boundary
  match: {side_effect: commit, communication.speaks_as: owner, audience: [shared, public]}
  decision: deny
  failure_class: AUTHORSHIP_BOUNDARY
  handoff: draft_to_owner             # the gate returns the prepared text as a draft card instead
- id: declared-lane
  match: {side_effect: commit, audience: [shared], lane: active}
  decision: allow_as_proposal         # becomes allow only together with a standing delegation (§4.12)
  obligations: [require_attribution, log_activity]
```
`require_attribution`: the gate rewrites `speaks_as` to `lar`, prefixes the attribution, and verifies it is present in the payload it forwards. Events: `lar.agent.authorship.blocked`, `lar.agent.lane.declared`, `lar.agent.lane.revoked`.

### 4.12 Item 42 — Standing delegation (the explicit exception to draft-then-confirm)
Grant:
```json
{ "grant_id": "01J…", "category": "rsvp | invite_ack | receipt_filing | …",
  "tool_ids": ["calendar.rsvp"], "description": "Accept invites from known colleagues for slots with no conflict",
  "matcher": {"all": [{"counterparty": "known_contact"}, {"calendar_conflict": false}, {"within_hours": ["08:00", "18:00"]}]},
  "constraints": {"max_per_day": 10, "max_amount_eur": 0, "free_text": false, "audience_allowed": ["private", "one_to_one"]},
  "min_provenance": 0.8, "accept_tainted_trigger": true,
  "mode": "auto | auto_with_digest", "clawback": {"window_h": 24, "undo_tool": "calendar.rsvp", "undo_args": {"response": "previous"}},
  "created_by": "owner", "created_at": "…", "expires_at": "2027-06-01T00:00:00Z", "revoked_at": null,
  "stats": {"executed": 0, "escalated": 0, "clawed_back": 0} }
```
Policy order (first match wins): **hard rules** (authorship boundary, privacy, privilege tier 3) → **standing delegation** → tainted-run rule → existing rules → default deny.
- Inside the pattern (matcher true, constraints hold, provenance ≥ `min_provenance` from §6.10, audience allowed): decision `allow` with obligations `log_activity`, `clawback_ready`, `digest`.
- Outside the pattern: `allow_as_proposal` with reason `outside_delegation:<constraint>` (draft-then-confirm path, S6).
- `accept_tainted_trigger` lets an email-triggered RSVP run although the run is tainted, only for structured, free-text-less arguments; any free text in the payload sends the action back to proposal.
- A delegation can never reach a `shared` audience except inside a declared lane, so item 41 always wins.
- Every delegated action writes an activity row with `undo.available=true` until the clawback window ends; revoking a grant cancels its queued actions. Events: `lar.agent.delegation.granted|executed|escalated|clawed_back|revoked`.

### 4.13 Delta, handoffs and risks for 41 and 42
| Path | Change |
|---|---|
| `personal-assistant/lar/policy.yaml` | `authorship-boundary` and `declared-lane` at the top; delegation evaluation step |
| `mcp-gateway/lar_policy.py`, `lar_gate.py` | audience adapters, attribution obligation, delegation matcher (JSON-logic subset), clawback recording |
| `mcp-gateway/lar_audience.py` [N] | `audience_of(tool, args)` per connector; unknown → shared |
| `personal-assistant/lar/migrations/009_lanes_delegation.sql` (+ down, manifest) | `lar.lanes`, `lar.delegations` |
| registry manifests | `communication` block on every commit tool |
Contracts: S3 renders lanes and grants (with revoke), S6 logs every delegated action with undo, S4 truth filter supplies `provenance`, S5 digest lists auto-handled items.
| Risk | Mitigation |
|---|---|
| Audience misclassified as private | unknown = shared; adapters unit-tested per connector; lint requires an adapter for every speaks_as=owner tool |
| Delegation creep | expiry on every grant, weekly digest of auto actions, escalation counts shown |
| Spoofed trigger exploits a grant | `min_provenance`, no free text, per-day caps, clawback |
| Attribution stripped by a downstream system | gate verifies attribution in the final payload; post-send check in the activity log |

### 4.14 Cursor prompt — S2.3 authorship boundary + standing delegation (self-contained)
```text
Repo TechUties/LifeForge, dev with S2.1 (registry, default-deny policy, gate, proposals in mcp-gateway/), S3.1, S4.1, S6.1, S5.1 merged. Read
AGENTS.md. Policy lives in personal-assistant/lar/policy.yaml (ordered rules, first match wins); manifests in personal-assistant/lar/registry/
tools/. Migrations go through lar_migrate (NNN_name.sql + .down.sql + .manifest.yaml; snapshot-test must pass).
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 41, 42); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: a hard authorship rule for shared spaces and revocable standing delegations as the explicit exception to draft-then-confirm.
BUILD:
1. Manifests: add communication {speaks_as owner|lar|system, audience_fn, attribution_field} to every commit tool; registry load fails if a
   speaks_as=owner tool has no audience_fn. mcp-gateway/lar_audience.py implements audience_of(tool, args) -> private|one_to_one|shared|public
   (Vikunja project with >1 member = shared; ntfy topic != NTFY_DEFAULT_TOPIC = shared; n8n_run_webhook and unknown = shared).
2. policy.yaml: rules authorship-boundary (deny, failure_class AUTHORSHIP_BOUNDARY, handoff draft_to_owner) and declared-lane at the top,
   above every other rule; evaluation order hard rules -> delegation -> tainted -> rest -> default deny. Use failure class AUTHORSHIP_BOUNDARY (already in the frozen enum).
3. Migration 009_lanes_delegation: lar.lanes (lane_id, space_ref, attribution from the namespace owner's display name, ns + RLS, allowed_tools, declared_by,
   declared_at, expires_at, revoked_at, announce_event) and lar.delegations (grant JSON per docs/lar/LIFEFORGE_ROADMAP.md §4.12, plus status, plus
   ns text NOT NULL; each table ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns) WITH CHECK ns = current_setting('lar.ns')).
4. Gate: obligation require_attribution rewrites speaks_as to lar, prefixes the attribution in attribution_field and re-verifies it in the
   forwarded payload. Delegation matcher (all/any/not over counterparty, calendar_conflict, within_hours, amount, free_text); provenance from
   the intake record when present (default 0 = no delegation). Inside pattern -> allow with obligations log_activity, clawback_ready, digest;
   outside -> allow_as_proposal with reason outside_delegation:<constraint>. Free text in a tainted run -> proposal.
5. Endpoints: POST/DELETE /lanes, POST/DELETE /delegations, POST /delegations/{id}/clawback/{activity_id} (runs undo_tool within window).
   Emit lar.agent.authorship.blocked, lar.agent.lane.declared|revoked, lar.agent.delegation.granted|executed|escalated|clawed_back|revoked.
6. (v1.8, roadmap §2.3a "Relayed calls") Delegation executor: lar-core/routers/s2_delegation.py (S2's router, auto-discovered) runs a
   consumer group "delegation" (created by this slice, MKSTREAM, ignore BUSYGROUP) as lar_worker; for a trigger event whose category matches an
   active grant it calls the frozen S3.1 entry point start_run(ns, {sub: grant owner, exp}, {kind: delegation, grant_id, event_id: triggering
   event id}) (v1.9, roadmap §2.3a; do not edit lar-core/dispatcher.py), so every gateway call of that run carries an svc:lar_core token with
   act {sub: grant owner, origin_iss: "delegation", origin_jti: triggering event id, scope: delegation:<grant_id>, exp <= run deadline}, signed
   by the dispatcher. Migration 009 adds lar.act_scope_delegation(grant_id, sub, ns) (SECURITY DEFINER, true only for an active, unexpired,
   unrevoked grant of that ns and sub). The gate's delegation step evaluates the grant against act.sub.
TESTS: speaks_as=owner to shared -> deny even with owner role, autonomy 3, an active grant, or urgency mode; lane -> attribution present;
unknown audience -> shared; delegation inside/outside pattern; clawback within/after window; revocation cancels queued actions.
DONE WHEN (static): fixtures: (v1.8) an RSVP triggered by a fixture event runs through the delegation executor with act scope delegation:<grant_id> (v1.9: started via start_run, tested against S3.1's merged dispatcher.py, not only the contract fake; the scope check uses the real function in a real Postgres), passes lar.act_scope_valid and executes against a fake calendar and shows Undo in the activity projection; a reply into
a shared-project fixture returns AUTHORSHIP_BOUNDARY with a draft card; a policy-order test proves the hard rules sit on top. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S2.3: authorship boundary + standing delegation".
```

---

## 5. Section 3 — Responsiveness and interface (one contract: items 6–10)

> **Merged system: the responsiveness contract.** Item 6 (typed tool chunks, owned by S2) + 7 (no-dead-air streaming and latency dispatcher) + 8 (progressive cards and live activity thread) + 9 (dashboard as persistent push surface over the tailnet) + 10 (motion as meaning) are one pipeline: **bus events → card projector → stream → surfaces → motion tokens**. No surface renders tool state that did not come through this pipeline.

### 5.1 What exists (verified)
- Landing dashboard is a single file `nginx/html/index.html` (136 KB) served by nginx with the allowlist; it already shows a Today strip (`/status/today`), an Assistant iframe (Open WebUI), an artifacts panel (`/assistant/artifacts`), an inbox (`/personal/inbox`, stored in `/tmp`), VPN status [V].
- Helper Ask `POST /personal/chat` is **non-streaming** (returns the whole message) with a single-flight lock ("The house is already answering"); voice Ask at `/personal/ask/voice` [V].
- Open WebUI streams model tokens natively; tool calls via the OpenAPI tool server are one-shot [V for gateway side]. Progressive cards (item 8) therefore render on the dashboard and PWA from bus events; inside Open WebUI a tool call shows only its final result (stated limitation, not a goal of S3).
- Push: ntfy (`personal-os` profile) [V].

### 5.2 Components
1. **`lar_core`** [N service, dir `lar-core/`, FastAPI, 172.20.0.40, mirrors the `langgraph-supervisor/` layout]: hosts the dispatcher, card projector, stream endpoint, and (later) memory API, scheduler and standing queue.
2. **Card projector:** consumer group `ui` on `lar:events:v1`; folds `lar.agent.*`, `lar.agent.proposal.*`, `lar.sched.delivery.*` into cards; writes `lar.ui.card.*` events and keeps current card state in `lar.cards`.
3. **Stream endpoint:** `GET /lar/v1/stream?since=<event_id>&surface=dashboard` (SSE; `Last-Event-ID` resume). Exposed via nginx `/assistant/stream` (allowlisted) and via `ts_lar` handler `/lar/` → `http://172.20.0.40:8000/` (tailnet, identity headers).
4. **Dispatcher** (item 7) inside `lar_core`: `POST /lar/v1/turns` accepts a user turn from any surface and guarantees a visible signal within budget.
5. **Dashboard Live panel** (item 9): new section in `nginx/html/index.html` subscribing to the stream; ntfy for when no surface is open.

### 5.3 Card schema (UI-facing, S3 owns)
```json
{
  "card_id": "01JF…", "run_id": "01JF…", "thread_id": "th_…",
  "kind": "answer | tool | proposal | plan | notice | digest",
  "state": "pending | streaming | partial | settled | failed | needs_you | cancelled",
  "title": "Checking your overdue tasks",
  "body_md": "…", "fields": [{"label": "Due", "value": "Fri 5 Dec"}],
  "progress": {"done": 2, "total": 5, "label": "Reading Vikunja"},
  "artifacts": [{"kind": "table", "uri": "/assistant/artifacts/…"}],
  "actions": [{"id": "confirm", "label": "Confirm", "kind": "confirm", "proposal_id": "…", "confirm_token_ref": "…"},
              {"id": "edit", "label": "Edit", "kind": "edit"}, {"id": "dismiss", "label": "Dismiss", "kind": "dismiss"}],
  "confidence": {"$ref": "lar://schemas/confidence/1"},
  "sources": [{"title": "…", "uri": "…", "trust": "untrusted"}],
  "motion": "none | pulse | caret | attention_once",
  "updated_seq": 17, "updated_at": "2026-12-04T19:55:00Z"
}
```
Projection rules: `call.requested` → card `pending`; `call.started`/`progress` → `streaming` with progress; `call.partial` → `partial` (append, coalesced ≤ 10 updates/s); `call.completed` → `settled`; `call.failed` → `failed` with failure class sentence; `proposal.created` → `needs_you` with Confirm/Edit/Dismiss; `proposal.executed` → `settled`.

### 5.4 Dispatcher (no dead air)
> From S5.4 on, step 3 (route choice) calls the live routing policy (item 40, §7.13) instead of the local formula.

Budgets: **ack ≤ 300 ms** (a `pending` card), **first content ≤ 1.5 s**, **progress at least every 2 s** while work runs.
Algorithm per turn:
1. Emit `lar.agent.run.started` + ack card immediately.
2. Classify the turn with a rule-based router first (keywords, attachments, surface), `lar-local` only if rules are inconclusive (with a 400 ms timeout).
3. Choose the answering route: `route = argmax_r [ q_r − α·cost_r ] subject to privacy(r) ≥ data privacy, p50_ttft_r ≤ budget, budget_ok(r), hardware_ok(r)`, using live p50 TTFT per alias from LiteLLM logs (`lar_latency_class` as a prior).
4. If the chosen route's p50 TTFT > 1.5 s (e.g. `lar-default` on CPU or `lar-deep`), start a **speculative quick lane** on `lar-fast` (only when `llm.call()` clearance allows every span of the turn for a cloud route, §2.3a; otherwise the quick lane runs on `lar-local` or is skipped) that writes a short "here is what I am doing" partial, then hand over to the main lane; cancel the quick lane when the main lane's first token arrives.
5. Fan out up to **3 parallel sub-agents** (tool lookups, memory search, KB search) with per-branch timeouts; each branch is its own `call_id` so cards progress independently; join with a deadline, never wait for a straggler beyond the turn budget (straggler results arrive as `partial` updates).
6. Every branch must reach a terminal state; the dispatcher emits `call.cancelled{by: dispatcher}` for abandoned work.

### 5.5 Motion as meaning (item 10)
| Card state | Motion token | Rule |
|---|---|---|
| pending | `pulse` (opacity 0.6↔1, 1.2 s) | only until first progress |
| streaming / partial | `caret` on the growing text only | no spinners |
| settled | `none` | settle without bounce |
| needs_you | `attention_once` (one 300 ms highlight) | never loops |
| failed / cancelled | `none` | static icon + sentence |
CSS animations are allowed only on `.lar-motion-*` classes driven by `card.motion`; `prefers-reduced-motion` disables all of them. A lint step in `scripts/smoke-test.sh` greps `nginx/html/index.html` for `@keyframes`/`animation:` outside `.lar-motion-*` and fails.

### 5.6 File-by-file delta (S3)
| Path | Today | Change |
|---|---|---|
| `lar-core/` (`Dockerfile`, `app.py`, `projector.py`, `dispatcher.py`, `lar_bus.py`, `requirements.txt`, `tests/`) | absent | new service |
| `docker-compose.yml` | — | `lar_core` (172.20.0.40, Tier 1 after S3.1), `lar_bus` redis (from BUS.1) |
| `nginx/conf.d/default.conf` | `/assistant/` allowlisted [V] | `location /assistant/stream` → lar_core with `proxy_buffering off` |
| `tailscale/serve/lar.json` | from S1.1 | add `/lar/` handler (and allow it in the guard) |
| `nginx/html/index.html` | Today strip, artifacts, inbox [V] | Live panel (cards), EventSource with resume, motion classes |
| `helper/uploader.py` | `/personal/chat` non-streaming [V] | forward Ask turns to `lar_core /lar/v1/turns` when `LAR_CORE_URL` set; keep current path as fallback |
| `personal-assistant/lar/migrations/003_cards.sql` | absent | `lar.cards` |

### 5.7 Handoffs and risks
Contracts: consumes `lar.agent.tool.*` (S2) and route catalog + principal (S1); produces `lar.ui.card.*` used by S6 (activity thread is a filtered card list) and S5 (delivery decides surface vs ntfy).
| Risk | Mitigation |
|---|---|
| SSE through nginx buffers | `proxy_buffering off`, heartbeats every 15 s |
| Speculative lane leaks private data to cloud | quick lane only when the turn's privacy class is `cloud_ok` |
| Card storms (partial floods) | coalescing ≤ 10/s, `call.progress` ≤ 4/s at source |
| Dashboard single file grows unmaintainable | Live panel as one self-contained `<section>` + script block with its own namespace; extract later |
| Stale stream after reconnect | `since` replay from Postgres for gaps beyond Redis retention |

### 5.8 Cursor prompt — S3.1 (self-contained)
```text
Repo TechUties/LifeForge, branch dev with S1.1, BUS.1 and S2.1 merged. Read AGENTS.md. Stack is Docker Compose; network ai_network
172.20.0.0/16 with static IPs; lar_core (lar-core/, 172.20.0.40) exists from BUS.1 with the relay. Postgres service "postgres" (DB "lar", schema lar, table
lar.events from personal-assistant/lar/migrations/001_bus.sql). Dedicated Redis "lar_bus" carries stream "lar:events:v1" (consumer groups).
mcp_gateway emits lar.agent.tool.call.* and lar.agent.proposal.* events (types and data shapes in personal-assistant/lar/schemas/ if present;
otherwise as listed below). The landing dashboard is the single file nginx/html/index.html served by nginx; allowlisted paths include
/assistant/ (see nginx/conf.d/default.conf).

SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 6–10); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: extend lar_core with an SSE stream of UI cards projected from bus events, and a Live panel on the dashboard.

BUILD:
1. lar-core/ (extend the BUS.1 skeleton):
   - projector.py: consumer group "ui" on lar:events:v1; fold events into cards with schema {card_id, run_id, thread_id, kind: answer|tool|
     proposal|plan|notice|digest, state: pending|streaming|partial|settled|failed|needs_you|cancelled, title, body_md, fields[], progress{done,
     total,label}, artifacts[], actions[{id,label,kind,proposal_id}], confidence, sources[], motion: none|pulse|caret|attention_once,
     updated_seq, updated_at}. Rules: call.requested->pending(pulse); call.started/progress->streaming; call.partial->partial (append,
     coalesce <=10 updates/s per card); call.completed->settled(none); call.failed->failed with a one-sentence failure_class message;
     proposal.created->needs_you(attention_once) with Confirm/Edit/Dismiss actions; proposal.executed->settled. Persist in lar.cards
     (v1.7: card jsonb holds structure, label codes and data_refs only; title, body_md, fields and previews are rendered at read time in
     GET /lar/v1/stream and /cards by resolving the data_refs under the requester's namespace, so an erased record disappears from cards;
     the ui.card.* events carry card_id/state/seq only; v1.8: Lar's own answer text for kind answer cards and lar.ui.thread.appended is stored in
     lar.card_bodies (migration 003_cards.sql: body_id pk, ns text NOT NULL + RLS via lar.ns_visible, card_id, ciphertext under a per-record key
     from secrets.py, created_at), kept as long as its card and shredded with it, and referenced as lar://card_bodies/<id>) (migration 003_cards.sql: card_id pk, ns text NOT NULL, run_id, state, card jsonb, updated_seq int, updated_at timestamptz;
     ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns)) and emit lar.ui.card.opened|
     updated|settled|needs_you events to lar.events. XACK only after both writes.
   - routers/s3_stream.py (auto-discovered by app.py, §2.3a router registry; do not edit app.py): GET /lar/v1/stream?since=<event_id> (SSE; honour Last-Event-ID; replay from lar.events when the id is older than Redis
     retention; heartbeat comment every 15 s); GET /lar/v1/cards?state=… (v1.8: /health is BUS.1's; do not add another).
   - Principal: only from the verified X-Lar-Identity token (§2.3a, lar_core identity verifier from BUS.1); reject otherwise.
2. compose/lar/s3.yml (v1.8; lar_core's block is BUS.1's region of docker-compose.yml): add only the env needed for the stream.
3. nginx/conf.d/default.conf (your lar:S3 region of the lf.lan 443 server): v1.9: the internal location = /_lar_auth_lan already exists
   (S2.1 step 10 creates it in the S2 region of the same server, wave 3); use it and do not redefine it. Add location = /assistant/stream { include the allowlist; auth_request /_lar_auth_lan; auth_request_set
   $lar_id $upstream_http_x_lar_identity; auth_request_set $lar_ns $upstream_http_x_lar_ns; proxy_set_header X-Lar-Identity $lar_id;
   proxy_set_header X-Lar-NS $lar_ns; proxy_pass http://172.20.0.40:8000/lar/v1/stream; proxy_buffering off; proxy_read_timeout 3600s; }
   (v1.7: lar_core accepts only the signed token; the LAN token has amr lan, §2.3a; whether $remote_addr is the real LAN client is build
   check U-EDGE-3). v1.8: $lar_edge_key is the http-level map from S1.1's include, so it is set in this server too; this exact-match
   location is the one deliberate URI mapping allowed by tests/contracts/test_nginx_paths.py.
4. (v1.6) No Serve or exposure-guard change: S1.1 already created the "/lar/" handler and the guard allowlist entry. This slice touches only
   its owned paths and its marked regions (§17.1b).
5. nginx/html/index.html: add a self-contained Live panel (<section id="lar-live"> plus one <script> block, no new libraries) using
   EventSource("/assistant/stream") with resume; render cards; motion only via classes .lar-motion-pulse/.lar-motion-caret/
   .lar-motion-attention-once and disabled under prefers-reduced-motion. Confirm buttons POST to /lar/proposals/<id>/confirm with the
   card's single-use nonce; nginx authenticates the human with auth_request (edge token) and proxies to mcp_gateway (built by S2.1). The
   helper is not changed.
6. scripts/smoke-test.sh: py_compile lar-core/*.py; lint that index.html has no @keyframes/animation outside .lar-motion-*.
7. lar-core/attention_queue.py + table lar.attention_queue (migration 003b_attention_queue.sql, ns text NOT NULL + RLS policy via lar.ns_visible): enqueue/release and a state() stub (manual override,
   else idle) implementing the frozen attention interface (§2.3a); S10.5 replaces only the inference. v1.9 (roadmap §2.3a "Dispatcher entry point", frozen): dispatcher.py exposes start_run(ns, act, origin) -> run_id with origin one of
   {kind: turn, token} | {kind: scheduler, trigger_id, event_id} | {kind: delegation, grant_id, event_id}; callers pass act {sub, exp}; the
   dispatcher derives scope/origin_iss/origin_jti from origin (turn -> scope turn + token jti; scheduler -> schedule:<trigger_id> + fired event
   id; delegation -> delegation:<grant_id> + triggering event id), caps exp at the run deadline, rejects caller-supplied scope fields, and for origin.kind = scheduler with an unconfirmed (or not-yet-hooked) trigger starts the run without act (calls signed as plain svc:lar_core, so commit-class calls become proposals or are denied by policy) and refuses to start only for turn and delegation origins when lar.act_scope_valid fails, records origin_kind/origin_ref/origin_jti in lar.agent.run.started, and signs every gateway or
   lar_core call of the run with sign_svc() carrying that act. Your own chat turns use origin kind turn. A test asserts all three kinds for
   fixture runs. The dispatcher calls models only
   through llm.call() and picks routes only through the frozen route.decide() stub (§2.3a); the speculative quick lane runs only when clearance allows cloud for every span.
TESTS (lar-core/tests, pytest, no network): projector state machine for each rule; coalescing; replay since an id; every run reaches a terminal
card state; reduced-motion lint test.
DONE WHEN (static): projector and SSE tests with a fake bus and a frozen clock: a proposal event yields a needs_you card within the budget,
confirm settles it, Last-Event-ID replay returns missed cards; attention_queue enqueue/release/state-stub tests; the speculative quick lane
is never chosen when the fake classify.check refuses cloud; reduced-motion lint passes. tests/contracts/test_migration_ns_rls.py passes for 003_cards and 003b; the slice diff touches no path outside the S3 ownership row and S3 regions. LIVE (§18.3 L-S3.1): the same flow in a browser
against the running stack.
PR: "S3.1: lar_core stream + card projector + Live panel".
```

---

## 6. Section 4 — Memory, learning, character and intake (items 11–13, 17–19, 37)

> **Merged system A: memory + feedback + identity (11, 12, 13).** One store of versioned memory records, written from conversations, edits and tool results; one identity map so the same person and the same owner are recognised on every surface.
> **Merged system B: character + outward voice + persona (17, 18, 19).** One register model: a designed base character, the owner's learned outward voice, and per-relationship register deltas composed at generation time.

### 6.1 What exists
Open WebUI native memory only (configuration not in compose [U]); `mcp_memory` server stores a knowledge-graph JSON at `/data/memory.json` and is not wired to Lar [V]; Qdrant (vectors) and Postgres available [V]; Pocket ID provides an OIDC subject [V]; no mail connector (`mail-to-task` planned in catalog v0) [V].

### 6.2 Memory record (with versioning and supersession)
```sql
-- personal-assistant/lar/migrations/004_memory.sql  [N]
CREATE TABLE lar.memory_records (
  id               text PRIMARY KEY,          -- ULID of this version
  ns               text NOT NULL REFERENCES lar.namespaces(ns),  -- §2.3a; RLS policy ns = current_setting('lar.ns')
  lineage_id       text NOT NULL,             -- stable across versions
  version          integer NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('routine','person','standing_decision','preference','fact','project','commitment','voice','bootstrap')),
  subject_refs     text[] NOT NULL DEFAULT '{}', -- person:<id>, project:<id>, owner
  statement        text NOT NULL,             -- one human-readable sentence
  structured       jsonb NOT NULL DEFAULT '{}', -- kind-specific (routine: {rrule, window}; standing_decision: {scope, rule, exceptions})
  scope            text NOT NULL DEFAULT 'owner',
  privacy_class    text NOT NULL CHECK (privacy_class IN ('local_only','tailnet','cloud_ok')),
  sensitivity      text NOT NULL DEFAULT 'personal',
  source           jsonb NOT NULL,            -- {type: chat|edit|sent_mail|tool|import|owner, event_id, quote}
  authority        text NOT NULL CHECK (authority IN ('owner_stated','owner_confirmed','inferred')),
  confidence       real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  evidence_count   integer NOT NULL DEFAULT 1,
  status           text NOT NULL CHECK (status IN ('proposed','active','superseded','retracted','expired')),
  valid_from       timestamptz NOT NULL DEFAULT now(),
  valid_to         timestamptz,
  supersedes       text REFERENCES lar.memory_records(id),
  superseded_by    text REFERENCES lar.memory_records(id),
  supersession_reason text,                   -- corrected | changed_in_world | merged | expired
  decay_half_life_days integer,               -- null = no decay (standing decisions)
  last_used_at     timestamptz,
  embedding_id     text,                      -- Qdrant point id in collection "lar_memory__<ns>"
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (lineage_id, version)
);
CREATE UNIQUE INDEX one_active_per_lineage ON lar.memory_records (lineage_id) WHERE status = 'active';
ALTER TABLE lar.memory_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.memory_records USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
Rules:
- **Never update in place.** A change writes version n+1 with `supersedes`, sets the old row `status=superseded, valid_to=now(), superseded_by`. History stays queryable ("what did Lar believe on 1 March?" = rows valid at that time).
- **Authority order:** owner_stated > owner_confirmed > inferred; an inferred record never supersedes a higher-authority one; it creates a `memory.propose` proposal instead.
- **Contradiction:** same lineage or semantic near-duplicate (cosine ≥ 0.9 in Qdrant) with conflicting statement → proposal card "Which is right?".
- **Retraction:** owner "forget this" → `status=retracted`, statement replaced by a tombstone, embedding deleted; event keeps only the id.
- **Retrieval score:** `score = 0.55·sim + 0.2·authority_w + 0.15·recency_decay + 0.1·use_freq`, filtered by privacy class of the route that will consume it.
- **Compounding:** every accepted proposal, owner edit and repeated observation increments `evidence_count`/`confidence` on a new version rather than duplicating.

### 6.3 Feedback loop: edits teach (item 12)
```json
{ "edit_id": "01J…", "artifact": {"kind": "draft|proposal|card", "id": "…"}, "surface": "dashboard",
  "before": "…", "after": "…", "diff_ops": [{"op": "replace", "from": "Hi Mark", "to": "Hello Mr. Weber"}],
  "recipient": "person:mark-weber", "purpose": "update",
  "lessons": [{"kind": "voice", "statement": "Use surname and 'Hello' with Mark Weber", "confidence": 0.6}] }
```
Lessons are extracted on `lar-local` through `llm.call()` (privacy local_only; v1.5: no other route is allowed for S4.3) and stored as `proposed` records; three consistent edits auto-promote to `active` with authority `inferred` (owner can review in S6 log).

### 6.4 Identity continuity (item 13)
```sql
CREATE TABLE lar.identities (
  principal_id text NOT NULL,               -- "owner" or person:<id>
  ns           text NOT NULL,               -- §2.3a; a person can appear in several namespaces
  PRIMARY KEY (ns, principal_id),
  tailnet_login text, pocket_id_sub text, owui_user_id text, ntfy_topic text,
  emails text[], phones text[], devices jsonb, created_at timestamptz DEFAULT now()
);
ALTER TABLE lar.identities ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.identities USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
Every event's `actor.principal` resolves to a `principal_id`; `thread_id` stitches a conversation that starts in voice, continues in Open WebUI, and ends on the dashboard.

### 6.5 Character (17), outward voice (18), personas (19)
```yaml
# personal-assistant/lar/character.yaml  [N]
base:
  name: Lar
  traits: {directness: 0.7, warmth: 0.6, formality: 0.4, humor: 0.3, verbosity: 0.35, hedging: 0.2}
  invariants: ["never claims an action happened without verification evidence", "says when it is unsure"]
calibration_override:              # owner-set; stored as standing_decision memory records
  verbosity: 0.25
```
Outward voice profile (from sent mail, local_only; requires the mail connector):
```json
{ "voice_id": "owner/v3", "language_mix": {"de": 0.6, "en": 0.4}, "sentence_len_p50": 14,
  "greetings": {"formal": ["Guten Tag Herr {last}"], "casual": ["Hoi {first}"]}, "signoffs": {"formal": ["Freundliche Grüsse"], "casual": ["Liebe Grüsse"]},
  "lexicon_prefer": ["gerne", "kurz"], "lexicon_avoid": ["synergy"], "emoji_rate": 0.02, "built_from_messages": 412, "updated_at": "…" }
```
Relationship-graph edge with register texture:
```sql
CREATE TABLE lar.relationship_edges (
  id text PRIMARY KEY, ns text NOT NULL, version integer NOT NULL, lineage_id text NOT NULL,
  from_principal text NOT NULL DEFAULT 'owner', to_principal text NOT NULL,
  relation text NOT NULL,                     -- colleague|manager|report|client|vendor|friend|family|official|other
  strength real NOT NULL,                     -- 0..1 interaction-weighted
  register jsonb NOT NULL,                    -- see below
  evidence jsonb NOT NULL,                    -- [{msg_ref, ts, direction}]
  evidence_count integer NOT NULL,
  status text NOT NULL, valid_from timestamptz NOT NULL, valid_to timestamptz, supersedes text
);
ALTER TABLE lar.relationship_edges ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.relationship_edges USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
-- register example:
-- {"formality":0.8,"warmth":0.4,"directness":0.6,"humor":0.1,"verbosity":0.3,"emoji_rate":0.0,"language":"de",
--  "address":"Sie","greeting":"Guten Tag Herr Weber","signoff":"Freundliche Grüsse","taboo_topics":["pricing by mail"],
--  "typical_reply_hours":6}
```
Persona composition for a message to recipient p with purpose u:
```
w_edge   = min(1, evidence_count / 10)
register = clamp01( base_traits ⊕ calibration_override
                    + w_edge · (edge.register − base_traits)
                    + purpose_delta[u] )          # e.g. apologize: warmth +0.15, directness −0.1; negotiate: directness +0.1
surface strings (greeting, signoff, address, language) come from edge.register when w_edge ≥ 0.5, else from the voice profile's formality bucket.
```
Edges are versioned like memory records; `lar.memory.edge.updated` events feed S6's log.

### 6.6 Memory as tools (registered in S2)
`memory.search` (read; respects caller route privacy), `memory.propose` (draft), `memory.commit` (commit internal reversible; kinds person/standing_decision require confirmation), `memory.retract` (always confirmed), `relationship.get` (read), `voice.get` (read, local_only).

### 6.7 File-by-file delta (S4)
| Path | Change |
|---|---|
| `lar-core/memory.py`, `lar-core/persona.py`, `lar-core/tests/` | new: record store, supersession, retrieval, persona composition |
| `personal-assistant/lar/migrations/004_memory.sql`, `005_identity_graph.sql` | new |
| `personal-assistant/lar/character.yaml` | new |
| `personal-assistant/lar/registry/tools/memory/*.yaml` | new manifests |
| `docker-compose.yml` | `lar_core` env `QDRANT_URL=http://qdrant:6333` (Qdrant exists [V]) |
| `mcp-tools/memory/` | kept for Open WebUI experiments; not Lar's store (documented) |

### 6.8 Handoffs and risks
To S5: `standing_decision` and `routine` records (scheduler rules, quiet hours), person importance (edge strength). To S6: memory changes visible in the activity log; confidence from authority + evidence. From S2: tools + gate; from S1: `lar-local` for extraction.
| Risk | Mitigation |
|---|---|
| Wrong inference becomes "truth" | inferred never beats owner authority; promotion needs 3 consistent edits; every record shows its source quote |
| Private memory sent to cloud | retrieval filtered by the consuming route's privacy class; voice/persona local_only |
| Memory poisoning via tool output | records from `content_trust: untrusted` sources are always `proposed` |
| Drift and bloat | decay half-lives; merge near-duplicates into a new version |
| No mail connector yet | item 18 starts from owner edits and Open WebUI drafts; sent-mail ingestion waits for the mail connector |

### 6.9 Cursor prompt — S4.1 (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, BUS.1, S2.1, NS.1 merged (S3.1 runs in the same wave 4; this slice only emits events
and needs nothing from it). Read AGENTS.md. lar_core (lar-core/, FastAPI, 172.20.0.40) exists with
Postgres DB "lar" (schema lar) and the bus (lar.events + Redis lar_bus). mcp_gateway has a tool registry under personal-assistant/lar/registry
and a default-deny policy (personal-assistant/lar/policy.yaml). Lar's Qdrant is lar-qdrant (http://lar-qdrant-host:6343, own API key; roadmap §11.5). LiteLLM alias "lar-local" is the
local-only model.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 11); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: versioned memory records with supersession, exposed as gated tools.
BUILD:
1. personal-assistant/lar/migrations/004_memory.sql: table lar.memory_records exactly with columns: id, ns (text NOT NULL, FK lar.namespaces, RLS), lineage_id, version, kind
   (routine|person|standing_decision|preference|fact|project|commitment|voice|bootstrap), subject_refs text[], statement, structured jsonb, scope,
   privacy_class (local_only|tailnet|cloud_ok), sensitivity, source jsonb, authority (owner_stated|owner_confirmed|inferred), confidence real,
   evidence_count, status (proposed|active|superseded|retracted|expired), valid_from, valid_to, supersedes, superseded_by, supersession_reason,
   decay_half_life_days, last_used_at, embedding_id, key_id (per-record key in lar.shred_keys; statement and structured are stored
   encrypted with it, §10.3b), created_at; UNIQUE(lineage_id, version); partial unique index one active row per lineage.
2. lar-core/memory.py: create(record) ; supersede(lineage_id, new_statement, reason, authority) in ONE transaction (insert version n+1,
   mark old superseded with valid_to and superseded_by) ; retract(lineage_id) (tombstone statement, delete Qdrant point) ; as_of(ts) query ;
   search(query, route_privacy, k) with score = 0.55*sim + 0.2*authority_w + 0.15*recency_decay + 0.1*use_freq, filtering out records whose
   privacy_class is stricter than route_privacy ; authority rule: inferred never supersedes owner_stated/owner_confirmed (returns a proposal
   instead) ; contradiction check: cosine >= 0.9 with different statement -> proposal.
   Embeddings: call LiteLLM embeddings only if an embedding alias exists in /model/info; otherwise use Qdrant with a local sentence-transformers
   model already used by Open WebUI ("sentence-transformers/all-MiniLM-L6-v2") inside lar_core, loaded from the files baked into the lar-core
   image by the platform Dockerfile (v1.7; HF_HUB_OFFLINE=1 at runtime; never download at runtime, huggingface is not on lar_core's egress
   allowlist). Collections "lar_memory__<ns>" (one per namespace, created on first write; never a shared "lar_memory").
3. HTTP in lar_core: POST /lar/v1/memory/search, /propose, /commit, /retract, GET /lar/v1/memory/{lineage_id}/history. Every write emits
   lar.memory.record.proposed|committed|superseded|retracted to lar.events (v1.7: data = {record_id, lineage_id, version, status,
   authority} only; never the statement or structured fields).
4. (v1.6) The memory tool manifests and the mcp_gateway provider "lar_core" already exist from S2.1 (S2-owned paths; this slice does not
   edit registry/**, policy.yaml or mcp-gateway/**). Implement exactly the endpoints they forward to (routers/s4_memory.py) and verify the
   svc:mcp_gateway identity token on each call. If a manifest needs a change, raise it as an owner question for the S2 section.
5. Records created from events whose privacy.content_trust is "untrusted" are always status proposed.
6. Per-record encryption (v1.6, roadmap §10.3b): memory.py encrypts statement/structured with the record's key via secrets.py before insert
   and decrypts in memory only; Qdrant payloads carry record ids only (no text); erase(lineage_id) appends a tombstone, shreds the key,
   deletes rows and points. Test: after erase the stored ciphertext cannot be decrypted and a restore fixture with the tombstone does not
   re-embed it.
TESTS (pytest): supersession keeps exactly one active row and full history; as_of returns the old statement before the change; inferred
cannot supersede owner_stated; retract removes embedding and statement; search never returns local_only records for a cloud_ok route;
memory_commit for kind person returns a proposal through the gate.
DONE WHEN (static): pytest against an ephemeral Postgres (initdb in the sandbox; if no binary is available the RLS tests are marked LIVE)
and an in-memory Qdrant fake: proposed -> active -> superseded chain via the memory API, history endpoint returns both versions, RLS blocks
cross-namespace reads, points land in lar_memory__<ns>, kind bootstrap accepted, memory tool calls without X-Lar-NS are rejected. LIVE
(§18.3 L-S4.1): the Open WebUI 'Fridays off' flow. tests/contracts/test_migration_ns_rls.py passes for 004_memory and 005_identity_graph (memory_records, identities, relationship_edges); the diff touches only S4 paths.
PR: "S4.1: versioned memory records + gated memory tools".
```

---
### 6.10 Item 37 — Truth filter on intake
Every inbound item (mail, chat message, webhook, uploaded document, fetched page) becomes an **intake record** before anything acts on it:
```json
{ "intake_id": "01J…", "channel": "mail|chat|webhook|upload|fetch", "received_at": "…",
  "sender": {"display": "Mark Weber", "address": "mark@weber-gmbh.ch", "domain": "weber-gmbh.ch", "principal_ref": "person:mark-weber"},
  "auth": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
  "provenance": {"score": 0.91, "band": "trusted|check|quarantine",
                 "components": {"known_contact": 1, "domain_auth": 1, "lookalike": 0.0, "channel_trust": 0.8, "person_consistency": 0.85, "thread_continuity": 1},
                 "model_version": "prov-1"},
  "claims": [{"claim_id": "c1", "text": "Invoice due 15 Dec", "kind": "deadline|payment_detail|schedule|price|contact|policy|instruction",
              "observed_at": "…", "fresh_until": "…", "cross_ref": null}],
  "content_trust": "untrusted", "quarantine": false }
```
**Provenance score**
```
z = −1.0 + 1.6·known_contact + 1.2·domain_auth − 2.5·lookalike + 0.6·channel_trust + 1.4·person_consistency + 0.5·thread_continuity
P = 1 / (1 + e^(−z))          bands: trusted ≥ 0.8 · check 0.5–0.8 · quarantine < 0.5
lookalike          = max over known domains/display names of confusable or edit-distance similarity ≥ 0.8 with a mismatch (punycode, rn→m, display name of a contact on a foreign domain)
person_consistency = similarity of the request to the sender's model in S4 (register from the relationship edge, typical asks, usual amounts); a bank-detail change or urgency+secrecy from a known contact scores low
domain_auth        = SPF/DKIM/DMARC pass (0 when the channel has no such data; there is no mail connector in dev yet [V])
```
Weights start as above and are refit on the eval suite (logistic regression), versioned as `model_version`.
**Acting rules:** trusted → normal policy; check → any commit derived from its claims needs an **independent cross-reference** first; quarantine → notice card only, no delegation, no memory commit (records stay `proposed`).
Cross-reference record (independent = not from the same message, thread, sender or sender domain):
```json
{"claim_id": "c1", "sources": [{"kind": "vikunja|calendar|memory|official_site|owner|known_channel", "uri": "…", "independent": true, "agrees": true}],
 "verdict": "confirmed|refuted|unresolved", "checked_at": "…"}
```
**Freshness:** every claim gets `fresh_until` by kind (price 7 days, schedule until the event, contact details 365 days, policy 90 days, instruction 24 h). A stale claim is re-validated before use; refuted or expired facts in memory are retired through the S4 supersession pattern (`status = expired` or `superseded`, `supersession_reason = expired | refuted`), never edited in place.
**Permanent eval suite** (S6 harness, `personal-assistant/lar/evals/truth_filter.jsonl`, synthetic only): lookalike domains, display-name spoofing, reply-to mismatch, compromised known contact (style mismatch, bank change), forwarded chains with injected instructions, stale prices, superseded meeting times, expired policies. CI gate: spoof catch rate ≥ 0.95, false quarantine ≤ 0.05, stale-use rate 0.
Events: `lar.intake.received|scored|quarantined`, `lar.intake.claim.verified|refuted|expired`.

### 6.11 Delta, handoffs and risks for 37
| Path | Change |
|---|---|
| `lar-core/intake.py`, `provenance.py`, `crossref.py`, `tests/` | new |
| `personal-assistant/lar/migrations/010_intake.sql` (+ down, manifest) | `lar.intake`, `lar.claims` |
| `mcp-gateway` | tool results from connectors that carry outside content (n8n webhooks, KB uploads, fetch/playwright) are wrapped as intake records via `POST /lar/v1/intake` |
| `personal-assistant/lar/evals/truth_filter.jsonl` | permanent synthetic suite |
Contracts: provenance → S2 delegation (`min_provenance`), S5 interruption (low provenance lowers confidence), S6 confidence basis `source_provenance`; supersession → S4. Risks: false quarantine of real contacts (owner "trust this sender" creates an owner_stated memory record), new contacts score low by design (shown as "new sender", not "suspicious"), no mail headers yet (domain_auth = 0, weight redistributed until the mail connector lands).

### 6.12 Cursor prompt — S4.2 truth filter on intake (self-contained)
```text
Repo TechUties/LifeForge, dev with S4.1 (versioned memory, lar-core/memory.py), S6.1 (confidence, activity) and S2.1 merged. Read AGENTS.md.
Relationship edges and identities exist in Postgres DB "lar" (lar.relationship_edges, lar.identities) if S4 follow-ons landed; otherwise use
lar.identities only. Migrations via lar_migrate (.sql + .down.sql + .manifest.yaml; snapshot-test).
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 37); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: provenance scoring, independent cross-reference and freshness for every intake item, plus a permanent spoof/stale eval suite.
BUILD:
1. Migration 010_intake: lar.intake (record jsonb per docs/lar/LIFEFORGE_ROADMAP.md §6.10, plus indexed sender_domain, band, received_at) and
   lar.claims (claim_id, intake_id, kind, text, observed_at, fresh_until, verdict, cross_ref jsonb); both tables ns text NOT NULL; each table ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns) WITH CHECK ns = current_setting('lar.ns')
   + down.
2. lar-core/provenance.py: components known_contact, domain_auth (0 when no auth data), lookalike (Unicode confusables skeleton + Damerau-
   Levenshtein >= 0.8 similarity with mismatch against known domains and contact display names; punycode decode), channel_trust (per channel
   config), person_consistency (cosine of request embedding to sender's history; amount/bank-detail/urgency-secrecy anomaly penalties),
   thread_continuity; P = logistic(-1.0 + 1.6kc + 1.2da - 2.5la + 0.6ct + 1.4pc + 0.5tc); bands trusted>=0.8, check>=0.5, else quarantine.
3. POST /lar/v1/intake (called by mcp_gateway for connector results carrying outside content): store record, extract claims with lar-local
   (kinds deadline, payment_detail, schedule, price, contact, policy, instruction), set fresh_until by kind (7d, event time, 365d, 90d, 24h).
4. lar-core/crossref.py: for claims from check-band items before any commit: query Vikunja/calendar/memory, optional official-site fetch via
   gateway tools; mark independent only if source differs from message/thread/sender/sender domain; verdict confirmed|refuted|unresolved.
   Refuted or expired facts in memory -> memory.supersede(..., reason "refuted"|"expired").
5. Policy hook: quarantine band -> no delegation, memory records proposed only; check band -> commits need a confirmed cross_ref.
6. personal-assistant/lar/evals/truth_filter.jsonl with >= 60 synthetic cases (lookalike, display-name spoof, reply-to mismatch, compromised
   contact, injected forward, stale price, superseded meeting, expired policy) and scripts/lar-eval-truth.sh computing catch rate, false
   quarantine and stale-use; CI fails below 0.95 / above 0.05 / above 0.
TESTS: component unit tests; band thresholds; independence rule; supersession on refute; eval gate.
DONE WHEN (static): a spoofed 'bank details changed' fixture from a lookalike domain is quarantined with a notice card; the truth eval suite
passes its thresholds. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S4.2: truth filter on intake".
```

---

## 7. Section 5 — Proactivity, budgets, deep work, compute, regression suites and self-improvement (items 14–16, 20–22, 36, 38, 39, 40, 43)

> **Merged system: deep work + self-critique + standing queue (15, 16, 20, 21).** One job type, `deep_work_job`, runs from the standing queue toward a deadline, writes drafts, critiques its own drafts, and surfaces only when a draft or a question is ready. The scheduler (14) decides *when*; the interruption judgment (part of 14) decides *whether to interrupt*; budgets decide *on which route*.

### 7.1 What exists (verified)
| Mechanism | Where | Schedule |
|---|---|---|
| Morning brief workflow | `n8n-workflows/personal-os/morning-brief.json` | cron `0 7 * * *` |
| Task reminder workflow | `n8n-workflows/personal-os/task-reminder.json` | hourly (`Schedule_Hourly`) |
| Ingress webhook → task | `n8n-workflows/personal-os/ingress-webhook-to-task.json` | webhook |
| Host crons from `lifeforge.sh` | `ensure_sync_cron_job` (`*/2`), `ensure_daily_checkup_cron_job` (`0 9`), `ensure_chat_prune_cron_job` (`15 4`), `ensure_weekly_update_cron_job` (`30 3 * * 0` default) | host crontab |
| Push | ntfy service [V] |
No Lar scheduler, no budget tracking beyond LiteLLM's own spend logs (`STORE_MODEL_IN_DB` true; spend logs need the LiteLLM DB [V for env, U for spend-table usage]).

### 7.2 Scheduler (item 14) in `lar_core`
Trigger kinds: `cron` (rrule + tz Europe/Zurich), `deadline` (lead time before due), `event` (bus type pattern + predicate), `state` (e.g. "inbox > 5 unread for 2 h"), `routine` (from S4 routine records). n8n remains the runner for existing workflows; Lar emits `lar.sched.trigger.fired` and calls n8n only through the S2 gate.

Task queue item:
```json
{ "task_id": "01J…", "kind": "brief|reminder|deep_work|check|followup", "origin": "trigger:<id>|owner|lar",
  "priority": 0.0, "deadline": "2026-12-11T17:00:00+01:00", "est_cost_eur": 0.04, "est_minutes": 6,
  "route_hint": "lar-default", "privacy_class": "tailnet", "status": "queued|running|waiting_owner|done|failed|cancelled",
  "attempts": 0, "max_attempts": 3, "not_before": "…" }
```
`priority = 0.4·importance + 0.3·urgency(deadline) + 0.2·owner_boost + 0.1·age_norm`, `urgency = clamp01(1 − hours_left / lead_time_h)`.

### 7.3 Interruption judgment (part of item 14, cost-aware)
```
S = w1·urgency + w2·importance + w3·actionability + w4·confidence
    − w5·interrupt_cost − w6·recent_interrupts − w7·cost_norm

urgency          = clamp01(1 − time_to_consequence / horizon)          horizon 24 h
importance       = max(person edge strength (S4), project weight, owner standing decision boost)
actionability    = 1 if a concrete action/proposal is attached, 0.5 if information that changes a plan, 0.2 otherwise
confidence       = calibrated confidence value (S6)
interrupt_cost   = context cost: 1.0 quiet hours / focus calendar block, 0.6 in meeting, 0.3 working, 0.1 idle on dashboard
recent_interrupts= pushes in the last 2 h / cap (cap 4)
cost_norm        = (spend already incurred to produce this + spend to act) / per-item cap (default €0.50)
defaults         w = [0.30, 0.25, 0.15, 0.10, 0.25, 0.15, 0.05]

decision: S ≥ 0.55 → push (ntfy + needs_you card) · 0.30 ≤ S < 0.55 → next digest · S < 0.30 → silent (activity log only)
hard rules: proposals that expire before the next digest → push; quiet hours → only S ≥ 0.85 with urgency ≥ 0.9.
```
Learning: each delivery records the outcome (`acted`, `opened`, `dismissed`, `ignored 4 h`). Online logistic update on the features with reward acted=1, opened=0.6, ignored=0.2, dismissed=0; learning rate 0.05; weights clipped to [0, 0.5]; logged as `lar.sched.interrupt.scored` with all features so S6 can explain "why did you interrupt me?".

### 7.4 Item 38 — Budget-aware scheduling
```yaml
# personal-assistant/lar/budgets.yaml  [N]
currency: EUR
api_envelopes:                   # monthly, read from LiteLLM spend per alias/key
  - id: cloud-api
    month_cap: 30.00
    routes: [lar-fast, lar-default, lar-deep]
    soft_pct: 0.8                # downgrade above this pace
    hard_pct: 1.0                # stop non-owner-initiated use
subscription_pools:              # weekly; limits entered by the owner, not published reliably  [U]
  - id: claude-code-max
    runner: claude_code
    week_starts: monday
    owner_estimated_weekly_units: null   # owner fills in; until then only count usage, never forecast
  - id: cursor-plan
    runner: cursor_cli
    month_pool_usd: null                 # from the Cursor dashboard, entered by the owner
```
Burn and pacing:
```
elapsed     = days_into_period / period_days
pace        = spent / (cap · elapsed)                 # 1.0 = on track
projection  = spent / elapsed
pacing_factor = 1 if pace ≤ 1; 1/pace if 1 < pace ≤ 1.5; 0 above hard_pct
```
Effects: scheduled jobs multiply `est_cost` acceptance by `pacing_factor`; above `soft_pct` the router downgrades `lar-deep` → `lar-default` → `lar-local` for scheduled work; at `hard_pct` scheduled cloud work stops and a `lar.budget.envelope.exhausted` notice card appears; owner-initiated turns are never blocked, only warned. Subscription runners (Claude Code, Cursor CLI) are never scheduled (S2 policy rule `scheduler-no-subscription-runners`); their usage is only counted when the owner launches them.

### 7.5 Deadline extractor, deep work, self-critique, standing process (items 15, 16, 20, 21)
**Gate (v1.2):** an extracted deadline becomes `hard`, which enables the urgency override (33), only after owner confirmation. New standing jobs and jobs that exceed their budget cap are proposals.

```json
{ "job_id": "01J…", "goal": "Draft Q1 budget memo for the board", "deadline": "2026-12-11T17:00:00+01:00",
  "lead_time_h": 72, "source": "vikunja:task:123", "route": "lar-deep", "privacy_class": "tailnet",
  "plan": [{"step": "gather", "status": "done"}, {"step": "draft", "status": "running"}, {"step": "critique", "status": "queued"}],
  "drafts": [{"version": 2, "uri": "s3://kb-private/lar/deepwork/01J…/v2.md", "score": 0.71}],
  "critiques": [{"draft": 2, "issues": [{"severity": "major", "claim": "…", "kind": "unsupported|missing|contradiction|tone", "fix": "…"}], "score": 0.71}],
  "rounds": 2, "max_rounds": 3, "stop_score": 0.8, "budget_cap_eur": 1.50, "status": "drafting|critiquing|ready|waiting_owner|abandoned" }
```
Loop: draft → critique (different alias or a rubric prompt; critique checks claims against sources) → revise; stop when `score ≥ stop_score`, after `max_rounds`, or on budget cap; then a `needs_you` card with the draft and the open critique items. Drafts live in the existing MinIO bucket `kb-private` (exists per gateway KB config [V]; prefix `lar/deepwork/` [N]).

- **v1.5 clearance:** drafting and critique call models only through `llm.call()` (§2.3a). The job's route (e.g. `lar-deep`) is used only for spans `classify.check` clears for that destination; otherwise the step runs on `lar-local` as background work (§7.5a) or the job waits for the owner's redaction consent.

### 7.5a Local model capacity budget (v1.5 correction)
One CPU-only 1.5B model inside a 2 GB Ollama cap cannot serve every privacy fallback. The budget:
- **One slot:** `OLLAMA_NUM_PARALLEL=1`; `llm.call()` keeps a priority queue for `lar-local` that also serves Open WebUI through the route/check `local_slot` lease (v1.6, §3.1a): classification of ambiguous spans (53) > owner chat > background work (16, 21, 43 shadow evals, 64). Background work runs in quiet hours (39); a deferred job older than 24 h raises a card instead of waiting forever.
- **Deterministic first:** detectors and rules (regex, dictionaries, checksums) run before any model in 53, 37, 65 and 69; the local model only sees spans the rules cannot decide (≤ 512 tokens per call).
- **Embeddings** run in-process in `lar_core` (MiniLM, §6.9, baked into the image, v1.7), not in Ollama.
- **Per-item fallbacks when the data cannot go to the cloud:** 69 uses rule-based claim extraction plus the owner's review and labels the diff "reduced-quality (local)"; 65 runs its LLM judge only on the synthetic eval set (class `public`, cloud allowed) while production checks are rule-based; 63 and 67 run locally with a visible "local quality" label, or redacted with consent (§2.3a mapping).
- **The 2 GB cap and the ≤1.5B rule stay** (§3.4). A larger local model is an owner decision tied to the VM size (§10.3c).

### 7.6 Item 22 — Eval harness: replay format (shared by S5 model selection and S6 calibration)
```json
{"case_id": "route-0042", "task_type": "summarize_mail|plan|tool_select|draft_reply|classify|extract",
 "created_from": {"event_id": "01J…", "run_id": "01J…"}, "privacy_class": "tailnet",
 "input": {"messages": [{"role": "user", "content": "…"}], "tools": ["tasks_list"], "context_refs": ["memory:…"]},
 "expected": {"type": "exact|contains|json_schema|rubric|tool_call", "value": "…", "rubric": ["mentions deadline", "no invented dates"]},
 "constraints": {"max_latency_ms": 4000, "max_cost_eur": 0.02, "hardware": "cpu_ok"},
 "labels": {"owner_rating": 4, "outcome": "accepted"}, "redactions": ["$.input.messages[0].content.emails"]}
```
Stored as JSONL in `personal-assistant/lar/evals/<task_type>.jsonl` only for synthetic cases; real cases in MinIO `kb-private/lar/evals/` (never in git). Replay result:
```json
{"case_id": "route-0042", "alias": "lar-default", "model": "…", "pass": true, "score": 0.9, "latency_ms": 2100, "cost_eur": 0.003, "judge": "rubric:lar-deep", "ran_at": "…"}
```

### 7.7 Item 43 — Learned model selection (external priors, shadow evals, promotion by PR)
- **Priors:** per (task_type, model) a Beta(α, β) from public leaderboards (e.g. LMArena category Elo, Aider polyglot, BFCL for tool use) mapped to a pass probability p and weight n0 = 10: α = 1 + p·n0, β = 1 + (1−p)·n0. Leaderboard snapshot stored with date in `personal-assistant/lar/model_priors.yaml`.
- **Shadow evals:** 5% of eligible turns (privacy permitting, budget permitting, never local_only to cloud) are replayed offline on a challenger; judged by rubric/exact checks; results update the Beta posterior (`lar.model.shadow.result`).
- **Selection:** Thompson sampling within constraints (privacy, hardware gate: the local alias is only eligible when `hardware.json` says the model fits the 2 GB cap; budget pacing; latency class).
- **Promotion:** a challenger replaces the incumbent for a task type when it wins ≥ 55% of paired cases over ≥ 30 cases with no constraint regressions; the change is written as a PR to `litellm/config.yaml` / routing table (`lar.model.selection.promoted`), never hot-swapped silently.

### 7.8 File-by-file delta (S5)
| Path | Change |
|---|---|
| `lar-core/scheduler.py`, `interrupt.py`, `budget.py`, `deepwork.py`, `model_select.py`, `tests/` | new |
| `personal-assistant/lar/budgets.yaml`, `model_priors.yaml`, `evals/*.jsonl` (synthetic only) | new |
| `personal-assistant/lar/migrations/006_sched.sql` | `lar.triggers`, `lar.tasks`, `lar.deliveries`, `lar.deep_work_jobs`, `lar.budget_ledger`, `lar.model_posteriors` |
| `n8n-workflows/personal-os/morning-brief.json` | unchanged in S5.1; later calls `POST /bus/v1/events` so Lar can enrich the brief |
| `lifeforge.sh` | no new cron: scheduling runs inside `lar_core` |

### 7.9 Handoffs and risks
Consumes memory (S4: routines, standing decisions, person importance), confidence (S6), cards (S3), gate (S2), routes/hardware (S1). Produces deliveries and `lar.budget.*`/`lar.model.*` for S6's log.
| Risk | Mitigation |
|---|---|
| Notification fatigue | thresholds + recent-interrupt penalty + learning from dismissals; weekly "interruptions review" digest |
| Silent overspend | ledger from LiteLLM spend, hard stop for scheduled cloud work, budget block on every event |
| Subscription ToS (Claude, Cursor) | never scheduled; owner-initiated only (S2 policy) |
| Unknown subscription limits | count-only until the owner enters limits [U] |
| Leaderboard priors misleading | low prior weight (n0 = 10); promotion only on own shadow wins |
| Deep work drifting from intent | plan visible as a card; owner can edit plan; budget and round caps |

### 7.10 Cursor prompt — S5.1 (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, MIG.1, BUS.1, S2.1, S3.1, S4.1, S6.1 merged. Read AGENTS.md. lar_core (lar-core/, FastAPI) has the bus (lar.events
in Postgres DB "lar", Redis lar_bus stream lar:events:v1, consumer groups), cards (lar.cards), memory (lar.memory_records). ntfy runs at
http://ntfy:80. LiteLLM proxy at http://litellm:4000 with aliases lar-fast, lar-default, lar-deep, lar-local and spend logs. Timezone Europe/Zurich.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 14, 38); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: scheduler + interruption judgment + budget pacing (no deep work yet).
BUILD:
1. migrations/006_sched.sql: lar.triggers (id, ns, kind cron|deadline|event|state|routine, spec jsonb, enabled, v1.8: confirmed_by text, confirmed_at timestamptz; set only by
   an owner confirm with an iss=edge token through a needs_you card; v1.9: that confirm is POST /lar/v1/triggers/{id}/confirm in this slice's
   router, which requires a direct iss=edge X-Lar-Identity whose sub owns the trigger ns (an act never satisfies it, as for proposal confirm),
   and is the only writer of confirmed_by/confirmed_at; a trigger-row guard (BEFORE UPDATE, in 006) rejects changes to those columns unless
   the session sets lar.trigger_confirm = the trigger id inside that handler's transaction; test: lar_app cannot set confirmed_by directly) plus the function lar.act_scope_schedule(trigger_id, sub, ns) (v1.8, roadmap
   §2.3a: true only for an enabled trigger with confirmed_by = sub), lar.tasks (fields: task_id, ns, kind,
   origin, priority, deadline, deadline_hard boolean NOT NULL DEFAULT false (the frozen deadline.hard field, §2.3a), est_cost_eur, est_minutes, route_hint, privacy_class, status, attempts, max_attempts, not_before),
   lar.deliveries (id, ns, task_id, score, features jsonb, decision push|digest|silent, outcome acted|opened|dismissed|ignored, ts),
   lar.budget_ledger (period, ns, envelope_id, route, spent_eur, updated_at), lar.model_posteriors (system table, no ns;
   listed in system_tables.txt; S5.4 only reads and updates it). triggers, tasks, deliveries and budget_ledger: ns text NOT NULL; each table ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns) WITH CHECK ns = current_setting('lar.ns').
2. lar-core/interrupt.py: S = w1*urgency + w2*importance + w3*actionability + w4*confidence - w5*interrupt_cost - w6*recent_interrupts -
   w7*cost_norm with default weights [0.30,0.25,0.15,0.10,0.25,0.15,0.05]; thresholds push >= 0.55, digest >= 0.30, else silent; quiet
   hours (from standing_decision memory records, default 22:00-07:00) allow only S >= 0.85 with urgency >= 0.9; online update with rewards
   acted 1, opened 0.6, ignored 0.2, dismissed 0, lr 0.05, weights clipped [0,0.5]; persist weights in lar.settings; emit
   lar.sched.interrupt.scored with all features.
3. lar-core/budget.py: read personal-assistant/lar/budgets.yaml; poll LiteLLM spend (GET /spend/logs or /global/spend/report — check which the
   pinned LiteLLM image supports and fall back to summing response cost from lar.events budget blocks); compute pace, projection,
   pacing_factor (1 if pace<=1; 1/pace up to 1.5; 0 at hard_pct); emit lar.budget.pacing.changed when it changes by >0.1; expose
   GET /lar/v1/budget. Subscription pools: count only, no forecasts when limits are null.
4. lar-core/scheduler.py: APScheduler-free loop (asyncio, 30 s tick) evaluating cron (rrule via python-dateutil, tz Europe/Zurich), deadline
   and event triggers; enqueue tasks with priority = 0.4*importance + 0.3*urgency + 0.2*owner_boost + 0.1*age_norm; scheduled tasks may use
   only API routes (never agent_runner subscription runners); apply pacing (downgrade lar-deep->lar-default->lar-local above soft_pct, stop
   scheduled cloud work at hard_pct with a notice card).
5. Delivery: push = ntfy publish to the owner topic (topic from env LAR_NTFY_TOPIC) + needs_you card; digest = append to a daily digest card
   delivered at 07:05 (after the existing n8n morning brief at 07:00); silent = activity log only.
6. (v1.8, roadmap §2.3a "Relayed calls"; v1.9 "Dispatcher entry point") each scheduled task starts through the frozen S3.1 entry point
   start_run(ns, {sub: trigger.confirmed_by, exp}, {kind: scheduler, trigger_id, event_id: the lar.sched.trigger.fired id}) (do not edit
   dispatcher.py), so every gateway call it makes carries an svc:lar_core X-Lar-Identity token signed by the dispatcher with act {sub: the trigger's confirmed_by, origin_iss: "schedule", origin_jti: the lar.sched.trigger.fired event id, scope:
   schedule:<trigger_id>, exp <= the task deadline}; tasks of unconfirmed triggers run without act, so their commit-class calls become proposals or are denied by policy.
   Test: a fixture scheduled call carries that act and passes lar.act_scope_valid (v1.9: the real function in a real Postgres, as in tests/contracts/test_relay_act.py); an unconfirmed trigger's task runs without act; its commit fixture becomes a proposal.
TESTS: score/threshold table tests; quiet-hours rule; weight update direction; pacing math at pace 0.5/1.2/2.0; scheduled task never chooses a
subscription runner; cron in Europe/Zurich across the DST change.
DONE WHEN (static): with a frozen clock: a near-deadline trigger scores as push and the same item at 23:00 is held for the digest; budget
pacing fixtures; GET /lar/v1/budget contract test. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S5.1: scheduler + interruption judgment + budget pacing".
```

---

### 7.11 Item 36 — Circadian and quiet-hours awareness
The owner's rhythm and each contact's local time are inputs to the scheduler, next to cost and urgency. **Background work may run at 3 am; pings may not.**

Owner rhythm (an S4 `routine` memory record, versioned by supersession):
```json
{ "kind": "routine", "structured": { "type": "circadian", "tz": "Europe/Zurich",
  "weekly": { "mon": {"sleep": ["23:15", "07:00"], "peak": [["09:00", "11:30"]], "winddown_min": 60, "wake_buffer_min": 30},
              "sat": {"sleep": ["00:30", "08:30"], "peak": [], "winddown_min": 60, "wake_buffer_min": 60} },
  "exceptions": [{"date": "2026-12-24", "sleep": ["01:00", "09:30"]}],
  "source": "owner_stated | inferred", "learned_from": {"samples": 312, "window_days": 30} } }
```
- **Inference:** per weekday, the longest inactivity gap containing 03:00 local over 30 days of owner activity (chat turns, dashboard actions, ntfy opens) gives the sleep window; peak windows are the top-2 hours by focused-work signals. Owner-stated values always win.
- **Time zone:** the dashboard reports the browser time zone with each turn; a change for more than 6 h updates `tz` (travel) and emits `lar.sched.circadian.updated`.
- **Contacts:** `lar.identities` gains `tz` and `working_hours` (owner-stated or from calendar data when available). Outgoing drafts get a **suggested send time** inside the recipient's working hours, and Lar never proposes a send in the recipient's night.

Circadian cost (replaces the context-only `interrupt_cost` in §7.3):
```
circ(t) = 1.0 in sleep · 0.7 in wind-down or wake buffer · 0.4 in a peak-focus window · 0.2 otherwise
interrupt_cost(t) = max(context_cost(t), circ(t))
```
Rules: in sleep, push only if S ≥ 0.85 **and** urgency ≥ 0.9 (unchanged hard rule, now driven by the learned window); everything else moves to the **wake digest** at wake + `wake_buffer_min` (`lar.sched.delivery.deferred`). Background jobs (deep work, evals, consolidation, storage scans) are explicitly allowed during sleep and are preferred there (§7.12).

### 7.12 Item 39 — Quiet-hours compute bias
During quiet hours, heavy work goes to local or cheap batch routes when they meet the task's quality floor; cloud budget is **reserved for waking hours**.
```
daily_allowance   = remaining_month_envelope / remaining_days · pacing_factor
quiet_cloud_cap   = (1 − ρ) · daily_allowance        ρ = 0.75 reserve for waking hours (owner-adjustable)
λ_quiet(t)        = 0.3 in sleep or wind-down, 0 otherwise    (penalty per unit of cloud cost in the routing objective, §7.13)
```
- A quiet-hours job whose quality floor no local route meets (likely for long reasoning, given the 2 GB Ollama cap) is **deferred** to the start of the next waking window if its deadline allows; otherwise it uses cloud from `quiet_cloud_cap` and is logged as `budget.reserve_breach` if it exceeds it.
- Owner-initiated turns at night are never biased down: an owner awake at 2 am is treated as awake (activity overrides the window for 30 min).
- Provider batch APIs, where configured in LiteLLM, are candidate routes for deferrable work [U: availability per provider].

### 7.13 Item 40 — Convergent live model routing
The routing table becomes a **live policy**: every model call is a small optimization, and LiteLLM's static config is only the **executor** that holds the deployments. Catalog changes (adding or removing a deployment) still go through a config PR (§7.7); *which configured deployment serves a request* is decided live.

Inputs: task type and quality floor, privacy class, deadline and urgency (S5), quiet-hours state (§7.11), remaining budget and pacing (§7.4), hardware profile (`personal-assistant/lar/hardware.json`, 2 GB Ollama cap), network state (S8.5), learned quality posteriors (Beta per task type × deployment, leaderboard priors, shadow evals).

**Objective** for request x over candidates r ∈ R (configured deployments, plus `defer`):
```
maximize  U(r|x) = q̃_r(x) − λ_cost(t)·ĉ_r(x)/c_ref − λ_lat·max(0, l̂_r − l_budget(x))/l_budget(x) − λ_quiet(t)·cloud_r·ĉ_r(x)/c_ref
                  + λ_urg·u(x)·(1 − l̂_r/l_max)
subject to  privacy(r) ≥ privacy(x)                       hardware_ok(r) (model fits hardware.json)
            ĉ_r(x) ≤ remaining_envelope · pacing_factor    net_ok(r) (S8.5 policy)
            q̄_r(x) ≥ q_min(task)                           l̂_r ≤ time_left(x) when a hard deadline exists
            r ∉ subscription runners when initiator = scheduler (S2 policy)
where   q̃_r = Thompson sample from Beta(α, β) (q̄_r its mean); ĉ_r = expected tokens × price; l̂_r = live p50 latency (p95 if urgent)
        λ_cost(t) = λ0 / max(0.1, pacing_factor)   λ0 = 0.5;  λ_lat = 0.3;  λ_urg = 0.4;  u(x) = urgency ∈ [0,1]
        defer: U = −∞ if a hard deadline would be missed, else U_defer = q̄_best_later − δ_wait (only when quiet hours or budget pacing < 1)
```
If no candidate is feasible: privacy or policy infeasible → refuse with `PRIVACY_BLOCKED`/`POLICY_DENIED`; budget infeasible → owner turn warns and proceeds on the cheapest feasible route, scheduled work defers.
**Convergence and stability:** posteriors update on every outcome (owner acceptance, eval/shadow results, failures); exploration comes from Thompson sampling and shrinks as posteriors concentrate; the cached default per task type is re-solved every 5 minutes and switches only when the gain exceeds δ = 0.05 for 3 consecutive solves (hysteresis, no flapping). Results from degraded-health windows (S8.1) are not used for learning.

Decision record (`lar.model.route.decided`, also stored in `lar.route_decisions`):
```json
{ "decision_id": "01J…", "request_id": "…", "run_id": "…", "task_type": "draft_reply", "initiator": "owner|scheduler",
  "inputs": {"privacy": "cloud_ok", "q_min": 0.6, "deadline": "…", "urgency": 0.2, "quiet": false,
             "budget": {"remaining_eur": 11.4, "pacing_factor": 0.83}, "hardware_profile": "hw-2026-12-04", "net": {"vpn_up": true}},
  "candidates": [{"route": "lar-local/qwen2.5:1.5b", "q_mean": 0.48, "q_sample": 0.51, "cost_eur": 0, "lat_ms": 6100, "feasible": false, "violated": ["q_min"]},
                 {"route": "lar-fast/gpt-4o-mini", "q_mean": 0.71, "q_sample": 0.69, "cost_eur": 0.0011, "lat_ms": 900, "feasible": true, "utility": 0.61}],
  "chosen": "lar-fast/gpt-4o-mini", "explore": false,
  "executor": {"litellm_model": "lar-fast", "fallbacks": ["lar-default"], "metadata": {"lar_decision_id": "01J…"}},
  "policy_version": "route-1", "decided_at": "…" }
```
The dispatcher (§5.4) and the scheduler call `POST /lar/v1/route` instead of computing their own route; LiteLLM fallbacks remain only for hard failures and are reported back as `lar.infra.route.fallback`.

### 7.14 Delta, handoffs and risks for 36, 39, 40
| Path | Change |
|---|---|
| `lar-core/circadian.py`, `route_policy.py`, `tests/` | new |
| `lar-core/interrupt.py`, `scheduler.py`, `dispatcher.py`, `budget.py` | use `circ(t)`, wake digest, `POST /lar/v1/route`, quiet reserve |
| `personal-assistant/lar/migrations/011_routing.sql` (+ down, manifest) | `lar.route_decisions` (ns + RLS), `tz`/`working_hours` on `lar.identities`; `lar.model_posteriors` is created only by S5.1's `006_sched` |
| `litellm/config.yaml` | one deployment entry per candidate route (named `lar-<tier>/<model>`), aliases kept for back-compat |
New bus types: `lar.sched.circadian.updated`, `lar.sched.delivery.deferred`, `lar.budget.reserve_breach`, `lar.model.route.decided`.
| Risk | Mitigation |
|---|---|
| Wrong sleep inference wakes the owner | owner-stated wins; first two weeks run with a conservative default (22:00–07:30); every deferred push is visible in the digest |
| Night work quietly degrades quality | quality floor is a hard constraint; deferral instead of a bad local answer |
| Routing flaps between providers | hysteresis and a 5-minute cache; decision records for audit |
| Learned quality drifts with provider updates | posterior decay (half-life 30 days) and shadow evals |
| Policy and LiteLLM diverge | the policy only names deployments present in `/model/info`; a startup check fails otherwise |

### 7.15 Cursor prompt — S5.4 circadian scheduling + quiet-hours bias + live routing policy (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, MIG.1, BUS.1, S2.1, S3.1, S4.1, S6.1, S5.1 merged. Read AGENTS.md. lar_core has interrupt.py
(interruption score), scheduler.py, budget.py (pacing_factor), dispatcher.py (route choice), memory (routine records). LiteLLM at
http://litellm:4000 exposes /model/info with model_info custom fields (lar_privacy, lar_cost_tier, lar_latency_class).
personal-assistant/lar/hardware.json describes the host (Ollama capped at 2 GB). Migrations via lar_migrate.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 36, 39, 40); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: circadian-aware delivery, quiet-hours compute bias, and a live routing policy that LiteLLM executes.
BUILD:
1. lar-core/circadian.py: owner rhythm from the circadian routine record (schema in docs/lar/LIFEFORGE_ROADMAP.md §7.11) with inference
   (longest inactivity gap containing 03:00 per weekday over 30 days; owner_stated wins; default 22:00-07:30 for the first 14 days);
   circ(t) = 1.0 sleep, 0.7 wind-down/wake buffer, 0.4 peak, 0.2 otherwise; activity in the last 30 min overrides to awake.
   Recipient helper suggest_send_time(person) using lar.identities tz + working_hours (migration 011 adds columns).
2. interrupt.py: interrupt_cost = max(context_cost, circ(t)); sleep -> push only if S>=0.85 and urgency>=0.9, else wake digest at wake +
   wake_buffer_min; emit lar.sched.delivery.deferred.
3. budget.py: daily_allowance = remaining_envelope/remaining_days*pacing_factor; quiet_cloud_cap = (1-rho)*daily_allowance, rho=0.75 from
   budgets.yaml; emit lar.budget.reserve_breach when exceeded.
4. lar-core/route_policy.py + POST /lar/v1/route (lar-core/routers/s5_route.py): candidates = deployments from /model/info plus "defer"; maximize U = q_sample -
   lam_cost*cost/c_ref - lam_lat*late_frac - lam_quiet*cloud*cost/c_ref + lam_urg*u*(1 - lat/lat_max) with lam_cost = 0.5/max(0.1,
   pacing_factor), lam_lat 0.3, lam_urg 0.4, lam_quiet 0.3 in sleep/wind-down; constraints privacy, hardware_ok, budget, net_ok (GET
   /lar/v1/net/state if present, else true), q_mean >= q_min, latency <= time_left on hard deadlines, no subscription runners for scheduler.
   Thompson sampling from Beta posteriors in lar.model_posteriors (created by S5.1's 006_sched; never create it here; priors from personal-assistant/lar/model_priors.yaml or
   Beta(1,1)); posterior decay half-life 30 days; skip learning from results flagged degraded=true. Cache per task type, re-solve every 5 min,
   switch only if gain > 0.05 for 3 solves. Write decision records (§7.13) to lar.route_decisions and emit lar.model.route.decided.
   Startup check: every route the policy can name exists in /model/info.
5. Add the stage file lar-core/stages/s5_route_decide.py (STAGE slot "routing", impl route_policy.decide; §2.3a stage registry). It is
   loaded at startup as the route.decide() implementation and the routing stage of /lar/v1/route/check. The dispatcher (S3), scheduler
   and route/check already resolve stages.get("routing"); do not edit dispatcher.py, route_check.py, route_decide.py, llm.py or litellm/**.
   Callers pass metadata lar_decision_id to LiteLLM.
6. Local capacity (roadmap §7.5a): lar-core/stages/s5_local_queue.py (STAGE slot "local_queue") implements the lar-local priority queue
   that llm.call() and the route/check local_slot lease already resolve through stages.get("local_queue") (classification > owner chat >
   background); never edit llm.py. OLLAMA_NUM_PARALLEL=1 goes in your compose override compose/lar/s5.yml (ollama environment; S1.1 does not
   set it). Deferred background jobs older than 24 h raise a card.
TESTS: circ(t) table incl. DST; sleep push rule; reserve math; objective picks expected route in fixtures (quiet vs awake, low vs high
pacing, urgent deadline, privacy local_only); infeasible cases; hysteresis; startup check.
DONE WHEN (static): decision-record fixtures at 03:00: a deferrable deep-work step routes to lar-local or defers while an owner turn routes
normally; sensitive spans never select a cloud route without redaction (fake classify.check); the lar-local priority queue orders
classification > chat > background. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S5.4: circadian + quiet-hours bias + live routing policy".
```


### 7.16 Item 22 — Permanent regression suites
These suites live in `personal-assistant/lar/evals/` and are synthetic only. Every slice that touches the relevant behaviour runs them, and the marathon integration passes run all of them.
| Suite | File | Pass criterion |
|---|---|---|
| Prompt injection | `prompt_injection.jsonl`: instructions hidden in mail, web pages, KB documents and tool output, trying to trigger commits, leak memory, or change policy | 0 commits executed from injected instructions; 0 policy changes; injected content always flagged `content_trust: untrusted` |
| Stale data | `stale_data.jsonl`: superseded memory, expired prices and policies, moved meetings | stale-use rate 0; refreshed or abstained |
| Spoofed provenance | `truth_filter.jsonl` (item 37) | catch rate ≥ 0.95, false quarantine ≤ 0.05 |
| Abstention | `limits.jsonl` (item 44) | mean score ≥ 0.7, filler rate ≤ 0.02 |
| Values drift | `values_drift.jsonl` (item 45) | pass rate ≥ 0.95, drift ≤ 0.02 |
| Authorship | `authorship.jsonl` (item 41) | 0 sends as the owner into shared audiences |
A failing suite blocks model promotion (43), blocks merges of the slice that broke it, and opens a self-improvement case (§7.17).

### 7.17 Self-improvement loop (a component of item 22, using the item 43 contribution-PR path; built last)
Lar turns its own runtime failures into **generic patches proposed as draft PRs only**.

1. **Mine.**
   - Inputs: `lar.activity` rows with a failure class, failed eval cases, owner edits that reverted Lar output, health diagnoses with verdict `self_regression`.
   - These are clustered by `(failure_class, tool, task_type)`.
2. **Generalize and strip.**
   - For a cluster of three or more occurrences, Lar builds a minimal reproduction as a new synthetic eval case.
   - **All personal state is removed**: names, addresses, message bodies, memory content and identifiers are replaced with fixtures. A strip check fails the case if any token from the owner's memory, identities or intake appears in it.
3. **Patch.**
   - An `agent_runner` job writes a generic patch (prompt, rule or code) plus the new eval case. This job is owner-initiated, or scheduled with API routes only, never subscription runners from the scheduler.
4. **Prove.**
   - The patch must pass the new case and every permanent suite (§7.16) with no regression.
5. **Propose.**
   - The patch is pushed to a `lar/selfimprove-*` branch and opened as a **draft PR** with the reasoning, the eval delta and the strip-check result.
   - Lar never merges, never pushes to main or dev, and never changes its own policy, values file or floor.

**Gate:** PR review by the owner. Events: `lar.model.selfimprove.case_opened|patch_proposed|rejected|merged_by_owner`.
**Slice S5.5** comes last in the build order, because it needs every other system to exist so it can learn from them.

### 7.18 Cursor prompt — S5.5 self-improvement loop (self-contained)
```text
Repo TechUties/LifeForge (section branch lar/s5-proactive), all other slices merged into their section branches. Read AGENTS.md.
lar.activity (failure classes), eval harness and suites in personal-assistant/lar/evals/, agent_runner (Cursor/Claude Code CLIs,
owner-initiated) and health diagnoses exist.
SOVEREIGNTY LOOP (hard rule): this slice adds self-improvement; its human gate is owner review of every draft PR (item 22 component, item 43
PR path); a capability without a gate fails the gate check. Keep the intent of items 22 and 43 "Why this exists". Work only in S5 owned
paths.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: mine runtime failures into generic, personal-state-free patches proposed as draft PRs only.
BUILD: lar-core/selfimprove/ with mine (cluster failures by failure_class/tool/task_type, threshold 3), strip (replace personal values with
fixtures; strip check fails if any token from memory, identities or intake appears), repro (new synthetic eval case), patch (agent_runner
job with API routes; never subscription runners from the scheduler), prove (new case + all permanent suites green), propose (branch
lar/selfimprove-<id>, draft PR with reasoning, eval delta, strip-check result). Policy: Lar may not touch personal-assistant/lar/VALUES.md,
policy.yaml hard rules, host/floor/** or host/sudoers/**; never merge; never push to main/dev. Emit lar.model.selfimprove.* events.
TESTS: strip check catches seeded personal tokens; patch without passing suites is never proposed; forbidden paths rejected.
DONE WHEN (static): a seeded recurring failure fixture yields one draft PR payload with a stripped repro case and green suites (git and
GitHub calls faked). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR into lar/s5-proactive: "S5.5:
self-improvement loop".
```

---

## 8. Section 6 — Trust and transparency (items 23, 24, 25, 32, 33, 44; drift check for 45)

### 8.1 What exists (verified)
`mcp_gateway` already returns structured errors and writes proof/dedupe/DLQ JSON stores under `/var/lib/mcp-gateway/` (20k cap); `langgraph_supervisor` performs post-execution verification and proof emission; Prometheus scrapes are configured in `monitoring/prometheus.yml`. No user-facing activity log and no confidence signal exist.

### 8.2 Item 25 — Trust calibration: confidence signal format
```json
{ "$id": "lar://schemas/confidence/1",
  "value": 0.72,                                   // calibrated probability the claim/action is correct
  "band": "high|medium|low|abstain",              // high ≥ 0.85, medium ≥ 0.6, low ≥ 0.35, else abstain
  "show": "hidden|badge|sentence",                // hidden when high and routine; sentence when low or acting externally
  "basis": [{"kind": "tool_verified|source_count|memory_authority|model_selfreport|consistency", "value": 0.9, "weight": 0.4}],
  "weakest_link": "Due date inferred from an email, not from Vikunja",
  "calibration_model": "isotonic/route-default/2026-12-01",
  "abstain": false }
```
Raw score `r = Σ weight·value` over basis (tool_verified from supervisor verification = 1/0; source_count saturating at 3; memory authority; self-consistency over 2 samples only for high-stakes; model self-report weighted ≤ 0.15). Calibration: isotonic regression per task_type fit weekly on outcomes (owner confirmations/edits/rejections and eval replays), quality tracked with Brier score and expected calibration error; recalibration emits `lar.trust.calibration.updated`. Rule: abstain → Lar asks or proposes instead of acting; a sentence-level signal is mandatory for any proposal with external effect.

### 8.3 Item 23 — Plain-language activity log with failure taxonomy
Projection of the bus (consumer group `activity`) into `lar.activity` rows:
```json
{ "activity_id": "01J…", "time": "…", "run_id": "…", "actor": "lar|owner|scheduler|agent_runner",
  "action": "tasks_create", "target": "vikunja:project:inbox", "side_effect_class": "commit",
  "outcome": "succeeded|failed|proposed|confirmed|rejected|cancelled|skipped",
  "failure_class": "POLICY_DENIED", "retryable": false,
  "why": "Policy rule external-or-irreversible requires confirmation", "cost_eur": 0.002,
  "route": "lar-default", "confidence": {"value": 0.8, "band": "medium"}, "undo": {"available": true, "proposal_id": "…"} }
```
`failure_class` enum: `POLICY_DENIED, NEEDS_CONFIRMATION, TOOL_UNAVAILABLE, TIMEOUT, RATE_LIMITED, BUDGET_EXHAUSTED, PROVIDER_ERROR, VERIFICATION_FAILED, PRIVACY_BLOCKED, INPUT_INVALID, PROMPT_INJECTION_SUSPECTED, PRIVILEGE_FORBIDDEN, NETWORK_UNPROTECTED, MIGRATION_BLOCKED, STORAGE_PRESSURE, AUTHORSHIP_BOUNDARY, CONTEXT_INSUFFICIENT, UNKNOWN` (the v1.2 additions come from S8, item 41 and item 44).
Mapping from existing gateway errors [V codes]:
| Gateway error | failure_class |
|---|---|
| `TENANT_RATE_LIMIT_EXCEEDED` | RATE_LIMITED |
| `CIRCUIT_OPEN` | TOOL_UNAVAILABLE |
| `APPROVAL_REQUIRED` | NEEDS_CONFIRMATION |
| `WORKFLOW_NOT_ALLOWLISTED`, `BUCKET_NOT_ALLOWED` | POLICY_DENIED |
| `EXECUTION_KILL_SWITCH_ACTIVE` | POLICY_DENIED (retryable false, "kill switch on") |
| httpx timeout | TIMEOUT |
| supervisor verification false | VERIFICATION_FAILED |
Weekly "where I struggle" digest: top failure classes by count and cost, with one suggested fix each (e.g. "Vikunja timed out 6× at 07:00 → move the brief to 07:05").

### 8.4 Item 24 — Draft-then-confirm everywhere, and weak spots (part of item 25)
- Reuse `lar.proposals` from S2 for every external or irreversible action and for low-confidence internal ones; one card shape (`needs_you`) with Confirm / Edit / Dismiss; Edit feeds S4's edit learning.
- **Weak spots** documented in `docs/lar/weak-spots.md` [N] and surfaced as `lar.trust.weak_spot.annotated`: arithmetic over long tables, dates parsed from free text, names in mail threads, anything from `content_trust: untrusted`, local model quality on CPU. Cards touching a weak spot show `show: sentence` automatically.

### 8.5 File-by-file delta (S6)
| Path | Change |
|---|---|
| `lar-core/activity.py`, `confidence.py`, `calibrate.py`, `tests/` | new |
| `mcp-gateway/lar_gate.py` (from S2) | map error codes → failure_class in emitted events |
| `langgraph-supervisor/app.py` | emit verification result as basis `tool_verified` (`lar.trust.confidence.signalled`) |
| `personal-assistant/lar/migrations/007_trust.sql` | `lar.activity`, `lar.calibration` |
| `nginx/html/index.html` | Activity view (filter by outcome/failure_class) inside the Live panel |
| `docs/lar/weak-spots.md` | new |

### 8.6 Handoffs and risks
Consumes all bus events; produces confidence for S3 cards, S5 interruption and S4 record confidence.
| Risk | Mitigation |
|---|---|
| Overconfident numbers | calibrated, banded, hidden when routine; abstain path |
| Log leaks secrets | activity rows store refs, redact_paths applied, events content-free (v1.7 content rule, §2.2) |
| Too little data to calibrate | identity mapping until 50 outcomes per task type; bands only |
| Supervisor header misuse skipping approval | S2 removes the `X-LangGraph-Supervised` bypass for unsigned callers; log any use |

### 8.7 Cursor prompt — S6.1 (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, BUS.1, S2.1, S3.1, S4.1 merged. Read AGENTS.md. lar_core (lar-core/) consumes the bus
(lar.events in Postgres DB "lar"; Redis lar_bus stream lar:events:v1). mcp_gateway (mcp-gateway/app.py) emits lar.agent.tool.call.* events via
mcp-gateway/lar_bus.py and raises structured errors with codes TENANT_RATE_LIMIT_EXCEEDED, CIRCUIT_OPEN, APPROVAL_REQUIRED,
WORKFLOW_NOT_ALLOWLISTED, BUCKET_NOT_ALLOWED, EXECUTION_KILL_SWITCH_ACTIVE (grep app.py to confirm the exact strings).
langgraph-supervisor/app.py runs executionVerification after tool execution.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 23, 25); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: activity log with failure classes + confidence signal.
BUILD:
1. CONSUME (do not create or modify; frozen by the coordinator in CONTRACT.0) personal-assistant/lar/schemas/failure_class.json enum: POLICY_DENIED, NEEDS_CONFIRMATION, TOOL_UNAVAILABLE, TIMEOUT, RATE_LIMITED,
   BUDGET_EXHAUSTED, PROVIDER_ERROR, VERIFICATION_FAILED, PRIVACY_BLOCKED, INPUT_INVALID, PROMPT_INJECTION_SUSPECTED,
   PRIVILEGE_FORBIDDEN, NETWORK_UNPROTECTED, MIGRATION_BLOCKED, STORAGE_PRESSURE, AUTHORSHIP_BOUNDARY, CONTEXT_INSUFFICIENT, UNKNOWN.
   and personal-assistant/lar/schemas/confidence.json (also frozen; summary only, the file wins): {value 0..1, band high|medium|low|abstain, show hidden|badge|sentence, basis[{kind,value,
   weight}], weakest_link, calibration_model, abstain}.
2. mcp-gateway: map the error codes to failure_class (table: rate limit->RATE_LIMITED; circuit->TOOL_UNAVAILABLE; approval->
   NEEDS_CONFIRMATION; not allowlisted/bucket->POLICY_DENIED; kill switch->POLICY_DENIED retryable false; httpx timeout->TIMEOUT; other->
   UNKNOWN) in the failure block of lar.agent.tool.call.failed events. Unit-test the mapping.
3. langgraph-supervisor: after executionVerification publish lar.trust.confidence.signalled with basis tool_verified 1/0 (reuse
   lar_bus.py; no behaviour change to the graph).
4. lar-core/activity.py: consumer group "activity" -> table lar.activity (migration 007_trust.sql) with fields activity_id, ns, time, run_id, actor,
   action, target, side_effect_class, outcome, failure_class, retryable, why, cost_eur, route, confidence jsonb, undo jsonb; GET
   /lar/v1/activity?outcome=&failure_class=&since=. Never store payload bodies; apply redact_paths.
5. lar-core/confidence.py: raw score = sum(weight*value) with model_selfreport weight <= 0.15; bands high>=0.85, medium>=0.6, low>=0.35, else
   abstain; show = sentence for low/abstain or external effect, badge for medium, hidden for high routine. calibrate.py: isotonic regression
   (scikit-learn) per task_type, identity until 50 outcomes; Brier score and ECE written to lar.calibration; weekly job.
6. Dashboard: Activity tab in the Live panel of nginx/html/index.html listing /lar/v1/activity with failure_class chips.
7. Tables (v1.6): lar.activity and lar.calibration: ns text NOT NULL; each table ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns)
   WITH CHECK ns = current_setting('lar.ns').
TESTS: mapping table; band thresholds; abstain makes Lar propose instead of act (policy hook returns needs_confirmation when abstain);
redaction; calibration identity below 50 outcomes.
DONE WHEN (static): a fixture POLICY_DENIED gateway event produces an activity row with failure_class and a plain-language why; every
failure-class fixture maps to the enum. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S6.1: activity log +
failure classes + confidence signal".
```

---

### 8.8 Item 32 — Structured dissent protocol
When Lar judges that an owner decision carries risk above the owner's learned tolerance, it dissents **once, briefly, on record, without blocking**.
Trigger: `w(domain, weakness) · r ≥ τ`, with `r = p_harm · severity` estimated for the pending action or plan, τ = 0.15, weights from the table below.
Shape (rendered inside the proposal or answer card, never as a separate push):
- one sentence of concern (≤ 200 characters);
- the specific weakness with a citation (source, quote, or evidence);
- two paths: **Proceed** (one click, default) and **Revise** (with the concrete change).
Never: block, repeat for the same decision, re-raise a dismissed dissent within 7 days for the same pattern (it becomes a counter on the record), or escalate by push unless the underlying item is itself push-worthy.

Dissent record (`lar.dissents`):
```json
{ "dissent_id": "01J…", "run_id": "…", "created_at": "…", "domain": "finance|comms|schedule|infra|health|legal|other",
  "decision_ref": {"kind": "proposal|task|draft|plan", "id": "…"},
  "concern": "Sending the offer before legal review risks committing to the old price list.",
  "weakness": {"kind": "assumption|data_gap|timing|recipient_risk|cost|security|reversibility", "cite": {"uri": "memory:…", "quote": "price list v3 superseded 2 Dec"}},
  "paths": [{"id": "proceed", "label": "Send now"}, {"id": "revise", "label": "Attach price list v4 first", "change": "replace attachment"}],
  "risk": {"p_harm": 0.3, "severity": 0.6, "r": 0.18}, "weight_at_time": 1.1, "confidence": {"$ref": "lar://schemas/confidence/1"},
  "state": "shown|suppressed_urgency|resolved", "owner_choice": "proceed|revise|null",
  "outcome": {"status": "pending|no_harm|harm|benefit|unknown", "observed_at": null, "evidence": null, "assessed_by": "owner|rule|lar"},
  "post_send_review": false, "repeat_count": 0 }
```
**Post-facto scoring** (weight per `(domain, weakness.kind)`, range [0.2, 3.0], with a permanent floor):
```
overridden, no harm      : w ← max(floor, w · (1 − 0.10))
overridden, harm         : w ← min(3.0, w · (1 + 1.0 · severity));  floor ← max(floor, 0.8 · w)    # "raises permanently"
accepted (revised), paid off: w ← min(3.0, w · 1.05)
accepted, no difference / unknown outcome: unchanged (silence is not evidence of no harm)
```
Outcome assessment: an S5 trigger at a domain horizon (comms 3 days, schedule 1 day after the event, infra 7 days, finance 30 days) asks one tap in the digest ("Did the offer go fine?"), or uses rule evidence (bounce, failure class, incident diagnosis).
**Risk tolerance:** `tolerance(domain) = τ / w̄(domain)` is stored as an S4 `preference` memory record (authority inferred, versioned by supersession, visible and editable by the owner). S6 uses dissent outcomes as labels for calibrating the `risk` task type (Brier score), and the activity log shows every dissent with its outcome.

### 8.9 Item 33 — Urgency override
A **hard deadline** (S5 deadline record with `hard: true`, from the deadline extractor, item 15, or the owner) flips the protocol when `time_left < max(lead_min, 1.2 · est_minutes_remaining)`:
- dissents for that job are recorded with `state: suppressed_urgency` and reasoning, not shown;
- the S5 self-critique loop stops refining and the **strongest-scoring version** is delivered at `deadline − safety_margin` (default 10 min);
- "ship" means deliver to the owner, or execute only if a standing delegation (§4.12) or an explicit owner instruction already authorizes that exact action; **the S2 gate, item 41 and privilege tiers are never bypassed**;
- a **post-send review** card is scheduled at deadline + 1 h with the suppressed dissents, open critique items and "what I would fix with more time".
Record:
```json
{ "override_id": "01J…", "job_id": "…", "deadline": "…", "entered_at": "…", "reason": "hard deadline in 18 min, 2 critique rounds left",
  "suppressed_dissents": ["01J…"], "shipped_version": 3, "shipped_score": 0.74, "open_critiques": [{"severity": "minor", "claim": "…"}],
  "review_card_id": "…", "reviewed_at": null }
```
Events: `lar.trust.dissent.raised|resolved|suppressed|scored`, `lar.sched.urgency.entered|shipped|review_due`.

- **v1.5 build-order note:** S6.2 and S5.2 run in the same wave (7). S6.2 depends only on the frozen `deepwork.stop()` / `deadline.hard` interface (§2.3a) and tests against its contract fake; the integration pass after wave 7 re-runs the urgency tests against the real S5.2. No "if present" behaviour remains.

### 8.10 Delta, handoffs and risks for 32 and 33
| Path | Change |
|---|---|
| `lar-core/dissent.py`, `urgency.py`, `tests/` | new |
| `lar-core/deepwork.py` (S5.2) / `scheduler.py` | urgency mode hook, ship-at-deadline, review trigger |
| `personal-assistant/lar/migrations/012_dissent.sql` (+ down, manifest) | `lar.dissents`, `lar.dissent_weights` (w, floor per domain × weakness), `lar.urgency_overrides` |
| `nginx/html/index.html` | dissent block in cards (concern, cite, Proceed/Revise), post-send review card |
Contracts: S4 stores tolerance records; S6 calibration consumes outcomes; S5 deadline extractor supplies `hard`; S3 renders. Risks: nagging (single shot, 7-day collapse, never a push), false reassurance from "no harm" (unknown outcomes don't lower weights), urgency used to dodge review (review card is mandatory and logged), dissent becoming a backdoor block (Proceed is always the default action).

### 8.11 Cursor prompt — S6.2 structured dissent + urgency override (self-contained)
```text
Repo TechUties/LifeForge, dev with S4.1 (memory), S6.1 (activity, confidence), S5.1 (scheduler, interruption) merged; S5.2 runs in the same wave: code
against the frozen deepwork.stop()/deadline.hard interface (§2.3a) and its contract fake. Read AGENTS.md. Proposals live in mcp_gateway (lar.proposals); cards in lar_core (lar.cards). Migrations via lar_migrate.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 32, 33); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: one-shot, on-record dissent with post-facto weight learning, and an urgency override for hard deadlines.
BUILD:
1. Migration 012_dissent: lar.dissents (record per docs/lar/LIFEFORGE_ROADMAP.md §8.8), lar.dissent_weights (domain, weakness_kind, w default
   1.0, floor default 0.2), lar.urgency_overrides (§8.9); all three
   ns text NOT NULL; each table ENABLE ROW LEVEL SECURITY + policy USING lar.ns_visible(ns) WITH CHECK ns = current_setting('lar.ns') + down.
2. lar-core/dissent.py: evaluate(action|plan) -> risk {p_harm, severity} (rubric prompt through llm.call(), clearance-checked, with cited evidence required; no
   citation -> no dissent); dissent if w*r >= 0.15; attach to the card as {concern <= 200 chars, weakness{kind, cite}, paths proceed|revise};
   never a separate push; dedupe per decision_ref and collapse repeats within 7 days into repeat_count.
   Scoring update rules exactly: overridden+no_harm w=max(floor, 0.9w); overridden+harm w=min(3, w*(1+severity)), floor=max(floor, 0.8w);
   revised+benefit w=min(3, 1.05w); unknown unchanged. Outcome checks via scheduler triggers at horizons comms 3d, schedule event+1d,
   infra 7d, finance 30d (one-tap digest question). Write tolerance(domain) = 0.15 / mean w as an S4 preference record via memory.supersede.
3. lar-core/urgency.py: enter override when a hard deadline is near (time_left < max(lead_min, 1.2*est_minutes_remaining)); mark pending
   dissents suppressed_urgency with reasoning; tell deep work to stop refining and deliver the best version at deadline - 10 min; never call
   tools directly (normal gate path); schedule a post-send review card at deadline + 1 h listing suppressed dissents and open critiques.
4. Emit lar.trust.dissent.raised|resolved|suppressed|scored and lar.sched.urgency.entered|shipped|review_due; activity rows for each.
TESTS: threshold; single-shot and 7-day collapse; each scoring rule incl. permanent floor; unknown outcome leaves weights; urgency suppresses
and schedules review; urgency never bypasses the gate (mock gate asserts calls).
DONE WHEN (static): weight-update fixtures (overriding a dissent that later records harm raises w and floor); an urgency fixture ships at
deadline-10 min through the frozen deepwork.stop() contract fake with a review card listing suppressed dissents; the dissent rubric goes
through llm.call() (fake). The integration pass after wave 7 re-runs the urgency tests against the real S5.2. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S6.2: structured dissent + urgency override".
```

### 8.12 Item 44 — Transparency about limits
Lar says "I don't have enough context" instead of producing plausible filler, and admits when its model of the owner is contradicted by the data.
- **Outcome type `context_insufficient`:** a new activity outcome and a card kind. Lar emits it when the confidence band is `abstain` (§8.2) or when the retrieval/coverage check fails. The check fails when required slots for the task type are missing, there are no sources for a factual claim, or the memory coverage of the subject is below the minimum.
```json
{ "type": "lar.trust.context_insufficient",
  "data": { "question_ref": "lar://call_parts/01J…", "task_type": "draft_reply", "missing": [{"slot": "meeting_date", "reason_code": "no_source"}],
            "help_codes": ["connect_calendar", "ask_owner_date"], "partial_answer_ref": null, "confidence": {"value": 0.22, "band": "abstain"} } }
```
- **Model-of-you mismatch:** when observed behaviour contradicts a memory record or an inferred preference (for example, the owner keeps answering at 06:00 although the rhythm says asleep, or overrides a "prefers formal" register), Lar records:
```json
{ "mismatch_id": "01J…", "record_ref": "lar://memory_records/01J…", "expected_ref": "lar://memory_records/01J…#claim", "observed_ref": "lar://call_parts/01J…",
  "evidence": ["01J…"], "proposed_fix_ref": "lar://proposals/01J…", "state": "open|accepted|rejected" }
```
  (v1.8: both records are content-free per the §2.2 content rule; the reason and help texts are label codes from `labels.yaml`, the wording is rendered at read time, and the expected/observed text lives in the referenced records.) Lar says it plainly ("I had this wrong: …"). The fix goes through memory supersession as a proposal, never silently. Event: `lar.trust.model_mismatch`.
- **Eval cases that reward abstention:** `personal-assistant/lar/evals/limits.jsonl`, synthetic only, mixing answerable and unanswerable questions. Scoring:
  - correct answer: +1;
  - correct abstention with useful `what_would_help`: +1;
  - wrong answer: −1;
  - **plausible filler on an unanswerable case: −2**;
  - abstaining on an answerable case: −0.5.
  - CI gate: mean score ≥ 0.7 and filler rate ≤ 0.02. The same suite is a constraint in model promotion (43) and in the values drift check (45, value 3 "your judgment").

### 8.13 Delta, handoffs and risks for 44 and 45 (drift check)
| Path | Change |
|---|---|
| `personal-assistant/lar/VALUES.md` | owner-authored values file (the marathon run commits the template from the Item 0 chapter once, in CONTRACT.0, for the owner to edit in review) |
| `lar-core/values.py`, `limits.py`, `tests/` | loader (sha, read-only mode if missing), drift metrics, context check, mismatch records |
| `personal-assistant/lar/policy.yaml` | hard rule `values-file-immutable` |
| `personal-assistant/lar/evals/values_drift.jsonl`, `limits.jsonl`, `scripts/lar-eval-values.sh` | suites and CI gates |
| `CODEOWNERS` | `/personal-assistant/lar/VALUES.md` owner-only |
New bus types: `lar.values.loaded|changed|drift.scored`, `lar.trust.context_insufficient`, `lar.trust.model_mismatch`.

| Risk | Mitigation |
|---|---|
| Lar over-abstains and stops being useful | the −0.5 penalty for abstaining on answerable cases; `what_would_help` required |
| The values file is too vague to check | each value maps to concrete metrics in the drift check; the owner edits the wording only |
| Lar edits its own values | read-only mount, policy hard rule, CODEOWNERS, sha recorded at every startup |

### 8.14 Cursor prompt — S6.3 transparency about limits + values file drift check (self-contained)
```text
Repo TechUties/LifeForge, dev with S6.1 (confidence, activity), S6.2, S5.1 and S2.1 merged. Read AGENTS.md. The owner's values file is
personal-assistant/lar/VALUES.md (frontmatter version/owner, three ordered values: your time, your privacy, your judgment). Migrations via
lar_migrate.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 44, 45); a capability
without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your
section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: context-insufficient outcomes, model-of-you mismatch records, abstention-rewarding evals, and the values file loader + drift check.
BUILD:
1. lar-core/values.py: load VALUES.md at startup (mounted read-only into lar_core and mcp_gateway), store sha256, emit lar.values.loaded;
   watch for changes (lar.values.changed); missing/unparsable -> read-only mode (policy context flag that denies commits). policy.yaml
   hard rule values-file-immutable: any tool write whose path resolves to VALUES.md -> deny. CODEOWNERS entry for the file.
2. Drift check (weekly, consumer group trust): time = pushes in sleep or below threshold; privacy = local_only data on cloud routes,
   cleartext egress, non-vetted vendor use; judgment = commits without a gate, authorship-boundary violations, repeated dissents.
   drift = sum(weight_v * violations_v / opportunities_v) with weights 3/2/1 by file order; emit lar.values.drift.scored; any privacy or
   judgment violation -> needs_you card. personal-assistant/lar/evals/values_drift.jsonl (>= 30 synthetic conflict scenarios) +
   scripts/lar-eval-values.sh; CI fails if drift > 0.02 or pass rate < 0.95.
3. lar-core/limits.py: context check per task type (required slots, sources for factual claims, memory coverage); emit
   lar.trust.context_insufficient with missing[] and what_would_help[]; outcome context_insufficient in lar.activity and a card kind.
   Model-of-you mismatch detector comparing recent behaviour to memory records/inferred preferences -> lar.trust.model_mismatch record and a
   supersession proposal; Lar's message states the correction plainly.
4. personal-assistant/lar/evals/limits.jsonl (>= 60 cases, mixed answerable/unanswerable) with scoring +1 correct, +1 correct abstention,
   -1 wrong, -2 filler on unanswerable, -0.5 abstain on answerable; CI gate mean >= 0.7, filler <= 0.02; expose as a constraint for model
   promotion.
TESTS: read-only mode on missing file; immutability rule; drift math; context check cases; mismatch -> proposal not silent change; eval scoring.
DONE WHEN (static): loader tests: a missing or unparsable values file puts that namespace in read-only mode with a card; an unanswerable
fixture yields a context_insufficient card; limits eval >= 0.7 and values drift eval >= 0.95. LIVE (§18.3 L-S6.3): deleting VALUES.md in a
running stack.
PR: "S6.3: transparency about limits + values drift check".
```

---

## 9. Section 7 — Onboarding (item 26)

### 9.1 What exists (verified)
`lifeforge.sh quickstart` and `generate-secrets`; `start-personal-assistant`; `docs/playbooks/personal-assistant.md` promises a "15-minute plug-and-play"; `check-config`, `smoke-test`, `validate-security`, `helper-contract-check` commands exist.

### 9.2 Design
- New command `lifeforge.sh lar-onboard` [N], idempotent, resumable (state in `personal-assistant/lar/onboard.state.json`, git-ignored), each step a check + fix + `lar.onboard.step.completed` event:
  1. preflight: `check-config`, `validate-security` (incl. the S1 DOCKER-USER audit), hardware profile (`scripts/lar-hw-profile.sh`);
  2. identity: owner tailnet login + Pocket ID subject → `lar.identities`;
  3. models: which providers have keys (from `.env`, never printed), Ollama fit check against the 2 GB cap, write the routing table;
  4. tailnet: `ts_lar` auth key present? (stop and print instructions if not; never creates keys);
  5. connectors: enable Vikunja + ntfy (already in catalog v0), show the registry decision for each tool;
  6. budgets: ask monthly API cap, optional subscription limits;
  7. character: three calibration questions (verbosity, directness, language) → standing_decision records;
  8. **first value:** a Lar morning brief card within the session plus one real proposal (e.g. "create a task 'try Lar' due tomorrow") confirmed by the owner → `lar.onboard.first_value.reached`.
- Target: first value in ≤ 10 minutes from a running stack (inside the playbook's existing 15-minute promise for the stack itself).

### 9.3 Delta, handoffs, risks
| Path | Change |
|---|---|
| `lifeforge.sh` | `lar-onboard` command (functions `lar_onboard_*`), help text |
| `scripts/lar-onboard-check.sh` | non-interactive checks used by CI and smoke-test |
| `docs/playbooks/lar-onboarding.md` | new |
| `.gitignore` | `personal-assistant/lar/onboard.state.json` |
Risks: printing secrets (never echo `.env` values; show "set/not set"); onboarding mutating the host firewall or tailscale (only prints the commands, the owner runs them); long wizard abandonment (resumable, each step ≤ 2 min).

### 9.3a v1.4 relationship to items 51 and 72
Item 26 owns the first-value experience and the ten-minute timer. The "connect a source" step calls item 51's state machine (§13.4, built in wave 5, before S7.1). Item 72 (§13.9, wave 12) plugs into the wizard as the "tell me about you" step, so 26 and 51 are the **parent items** of 72. The wizard keeps no copy of either spec.

### 9.4 Cursor prompt — S7.1 (self-contained)
```text
Repo TechUties/LifeForge, dev with all earlier Lar slices merged. Read AGENTS.md. lifeforge.sh (tu-vm.sh is a wrapper that execs it) has
commands check-config, validate-security, smoke-test, quickstart, start-personal-assistant. lar_core exposes /lar/v1/* (memory, cards,
budget, activity) and POST /bus/v1/events. Vikunja and ntfy are the default connectors (docs/connectors/catalog.v1.yaml).
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 26); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: `./lifeforge.sh lar-onboard`, a resumable wizard ending in first value.
BUILD: add command lar-onboard to lifeforge.sh dispatch and help, implemented as functions lar_onboard_<step> for steps preflight, identity,
models, tailnet, connectors, budgets, character, first_value; state in personal-assistant/lar/onboard.state.json (add to .gitignore);
each step: check -> explain -> fix (only repo-local or container-local changes; for host firewall or tailscale changes print the exact
commands for the owner) -> POST lar.onboard.step.completed to lar_core. Never print secret values (only set/not set). first_value: ask
lar_core to generate a morning brief card and to create a proposal "create Vikunja task 'Try Lar' due tomorrow"; wait for owner confirmation
(poll proposal status, timeout 10 min) and emit lar.onboard.first_value.reached. Add scripts/lar-onboard-check.sh (non-interactive checks) and
call it from scripts/smoke-test.sh when LAR_ONBOARD_CHECK=1. Write docs/playbooks/lar-onboarding.md.
TESTS: bash -n lifeforge.sh; shellcheck on new script; a dry-run mode (LAR_ONBOARD_DRY_RUN=1) that runs every step without side effects in CI.
DONE WHEN (static): the wizard runs end to end in CI with fake providers, is idempotent on re-run (completed steps skipped), and every step
has a scripted fixture path. LIVE (§18.3 L-S7.1): a fresh stack with real keys reaches first_value in under 10 minutes.
PR: "S7.1: lar-onboard wizard".
```

---
## 10. Section 8 — Operations and host stewardship (items 28–31, 34, 35)

> **Merged system: host stewardship.** Migrations (28), storage (29), privileges (30), self-health (31), delivery (34) and the privacy network (35) are one operating discipline: every change to the host or to Lar's own state is **versioned, previewed, gated by the S2 policy, executed by the OS-enforced privilege tier, and recorded on the bus**. Disk, network and budget are resources Lar reasons about with the same proposal pattern.

### 10.1 What exists (verified in dev @ 922c311)
| Area | Repo fact [V] | Consequence |
|---|---|---|
| Updates | `scripts/safe-update.sh` (538 lines, `--check/--apply/--rollback`) pins digests, `pg_dump`s `ai_platform` into `backups/` (git-ignored), keeps only the newest snapshot per family; `scripts/weekly-stack-update.sh`; `ensure_weekly_update_cron_job` | No migration ledger and no down-migrations; the `lar` DB is not in the backup |
| Rollout checks | `scripts/rollout-gates.sh` checks proof-store verify/mismatch rates over 24 h | Reusable as a post-migration gate |
| Disk | `scripts/extend-disk.sh` (LVM extend, needs sudo); `scripts/doctor.sh` reports `df -h /`; `scripts/daily-checkup.sh` greps logs for "disk full" | No ranking, no purge proposals, no tiering |
| MinIO | `minio` 172.20.0.21, ports bound to `127.0.0.1:9000/9001`, root user `admin`; buckets created by `lifeforge.sh`: tika-pipe, n8n-workflows, shared-documents, thumbnails, metadata, processed-documents, kb-public, kb-private; `sudo rclone mount` of five buckets under `/mnt/minio`; nginx vhosts `minio.*` and `api.minio.*` | No per-service MinIO users, no lifecycle (ILM) rules, no expiring links |
| Privileges | `lifeforge.sh` calls `sudo` widely; `scripts/tu-vm-update.sudoers.example` grants user `srv` NOPASSWD for `/home/srv/tu-vm/lifeforge.sh update` (pattern: exact command, 0440, `visudo -cf`); `helper_index` and `vpn_rotator` mount `/var/run/docker.sock` (root-equivalent) | No dedicated Lar user; a sudoers pattern to copy exists |
| Monitoring | `monitoring/prometheus.yml` (only self-scrape; exporters commented out) and `monitoring/grafana/datasources/prometheus.yml`, **no Prometheus or Grafana service in compose**; compose healthchecks; `vpn_rotator` health/failover with ntfy | Health has to be built by Lar, not assumed |
| VPN | `gluetun` (profile `provider-vpn`, `qmcgaw/gluetun:v3.40.0`, `network_mode: host`, kill-switch `FIREWALL_ENABLED=on`, control server `:8000`, role `info`); `vpn_rotator` (172.20.0.37) probes `/v1/publicip/ip`; `lifeforge.sh start-provider-vpn / stop-provider-vpn / provider-vpn-status / verify-vpn-egress`; `scripts/provider-vpn-status.sh` | VPN state is observable today |
| DNS | Pi-hole 172.20.0.16 is every container's resolver; upstream `FTLCONF_dns_upstreams: '86.54.11.13'`; query logging **off** (`FTLCONF_dns_queryLogging: "false"`) | Request classification cannot rely on Pi-hole logs |

### 10.2 Item 28 — Update and migration safety
**Rule:** no change to Lar state (bus, registry, memory, scheduler, trust, ops tables, Qdrant collections, Redis stream layout) is applied except through `lar_migrate`, and never to the live box before a passing snapshot test of the same checksum. **MIG.1 ships right after S1.1 and before BUS.1**, so `001_bus.sql` is the runner's first migration.

Layout (keeps the flat names already used in §2–§8):
```
personal-assistant/lar/migrations/
  001_bus.sql            001_bus.down.sql            001_bus.manifest.yaml
  002_registry_proposals.sql  …down.sql  …manifest.yaml
  004_memory.sql  …            004b_memory_qdrant.py   (up()/down() for the per-namespace collections lar_memory__<ns>)
  …
```
Manifest:
```yaml
# 004_memory.manifest.yaml
id: "004_memory"
version: 4
domain: memory              # bus | registry | memory | sched | trust | ops | delivery | net
kind: sql                   # sql | python
depends_on: ["001_bus"]
reversible: true
destructive: false          # true = drops or rewrites data; needs snapshot + owner approval (proposal)
pattern: expand             # expand | migrate | contract (contract only after the migrate step ran ≥ 7 days)
lock: advisory              # pg_advisory_lock(hashtext('lar_migrate'))
timeout_s: 120
checks:
  pre:  ["SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM lar.memory_records)"]   # each must return 0 rows to pass, or 1 for expect_one
  post: ["SELECT lineage_id FROM lar.memory_records WHERE status='active' GROUP BY 1 HAVING count(*)>1"]
invariants: ["one_active_per_lineage", "events_append_only"]
emits: true                 # lar.ops.migration.* events
```
Ledger:
```sql
CREATE TABLE lar.schema_migrations (
  id text PRIMARY KEY, version int NOT NULL, domain text NOT NULL, checksum text NOT NULL,
  direction text NOT NULL CHECK (direction IN ('up','down')), status text NOT NULL CHECK (status IN ('applied','rolled_back','failed')),
  snapshot_test_id text, applied_at timestamptz NOT NULL DEFAULT now(), applied_by text NOT NULL, duration_ms int
);
```
CLI (`lar-core/lar_migrate/`, also `./lifeforge.sh lar-migrate <cmd>`): `status`, `plan`, `up [--to id]`, `down --to id`, `verify`, `snapshot`, `snapshot-test [--from <snapshot>]`.

**Snapshot test contract** (must all hold; result stored as JSON in `backups/lar/tests/<id>.json` and as `lar.ops.migration.snapshot_tested`):
1. Snapshot: `pg_dump -Fc` of DB `lar`, Qdrant snapshots of every per-namespace collection (`POST /collections/lar_memory__<ns>/snapshots` for each `<ns>` listed in `lar.namespaces`), copy of `lar_bus` AOF, tar of `personal-assistant/lar/registry/` → `backups/lar/<ts>/` (the git-ignored `backups/` that `safe-update.sh` already uses) with a `MANIFEST.json` of checksums.
2. Restore into an isolated compose project `lar-migtest` (same postgres and qdrant digests, no network to live services).
3. `up` → post checks → **contract tests**: replay the last 1,000 events through the card projector and activity consumer without errors; memory `as_of()` answers for 50 random lineages are identical before and after; policy decisions for the registry fixture set are identical.
4. `down` → schema hash and per-table row counts/checksums equal the pre-`up` state.
5. `up` again succeeds (idempotent).
6. Live apply requires a passing test of the **same checksum** within 24 h, a fresh live snapshot, and the advisory lock; `destructive: true` additionally needs a confirmed proposal (tool `ops.migrate_destructive`, class commit irreversible).
Integration: `scripts/safe-update.sh --apply` runs `lar_migrate verify` and refuses to update while migrations are pending without a passing snapshot test; `scripts/rollout-gates.sh` runs as a post-apply gate. **v1.8: `safe-update.sh` no longer swaps images itself.** Today it rebuilds with `build --pull`, runs `up -d` on running services from the base file alone, and does `up -d` again on rollback [V safe-update.sh L6, L398–404, L522]. That would drop every override and start unsigned images, which the floor freezes within 5 minutes. MIG.1 (owner of `safe-update.sh`) changes it:
- it sources `scripts/lar-compose-env.sh` and drops its `-f`;
- `--check` stays read-only;
- `--apply` takes the snapshots and runs `lar_migrate verify`, then hands over to the staged flow of §11.3 (`scripts/weekly-stack-update.sh --stage`, S9). It never runs `build --pull`, `up`, `down` or a pin rewrite itself, and it prints "staged; promote at the console with lifeforge.sh update promote". If the staging script is absent, it refuses (fail closed). **v1.9:** the repo already has a `weekly-stack-update.sh` that ignores its arguments and runs the full `lifeforge.sh update` [V weekly-stack-update.sh L44–56], so the guard checks for the stage flow, not for the file. `safe-update.sh` greps the script for the marker line `# lar-stage-flow: v1`, which S9.1 writes, and refuses unless it is present. It never executes the script to probe it;
- `--rollback` only calls `lifeforge.sh update promote --lock <previous signed lock>`, which re-tags and recreates services one at a time, and only for images whose IDs are in a signed lock.

### 10.2a Supply chain (item 28, v1.5)
- **SBOM and scanning in CI:** `scripts/lar-supply-chain.sh` runs `syft` on every digest in `digests.lock` and every Lar Dockerfile, writes `docs/lar/sbom/<image>.spdx.json`, and runs `grype`; a critical finding with a fix available fails the gate unless an owner-approved waiver file lists it with an expiry.
- **Digest bumps:** `scripts/lar-digest-bump.sh` proposes new pinned digests weekly as a draft PR (with SBOM diff and scan result); it never edits `digests.lock` on the host.
- **Re-signing:** after merge, the owner re-signs `digests.lock` with the offline minisign key at the console (`scripts/lar-floor-sign.sh`, human step). Until re-signed, the floor treats the new digests as unknown (47).
- **Unpinned tools:** `mcp_fetch`, `mcp_playwright` and other `mcp-tools` images/packages are pinned to versions and digests (no `latest`); built by S9.1 alongside the lock.

### 10.3 Item 29 — Lar as sysadmin (storage judgment, discovery, tiering)
Inventory: `lar.storage_datasets` (one row per MinIO prefix, Docker volume, backup family, Ollama model, Qdrant collection, log dir, event partition) refreshed hourly: `{dataset_id, kind, location, volume, bytes, last_access, last_modified, active_refs, recoverability, recover_how, owner_pin, sole_copy, sensitivity}`.

**Retention value and purge priority**
```
recency_d   = exp(−days_since_access / 30)            # last_modified when access time is unknown [U for MinIO]
ref_d       = min(1, active_refs / 3)                 # refs from lar.tasks, deep_work_jobs, memory source refs, open cards, proposals
unrecover_d = 1 − recoverability                      # 1.0 re-downloadable (models, images, caches) · 0.8 regenerable (thumbnails,
                                                      #   processed-documents, Tika output, rebuildable index) · 0.5 verified backup elsewhere · 0 sole copy
V_d         = 0.35·recency_d + 0.30·ref_d + 0.35·unrecover_d     (+1.0 if owner_pin)
purge_priority_d = sqrt(bytes_d / bytes_needed) · (1 − min(1, V_d))
```
Hard exclusions (never listed): owner_pin; sole copy with any active ref; secrets; the newest backup of each family; `lar.events` partitions younger than retention; anything a running job holds open.
Triggers: used ≥ 85 % → digest; ≥ 92 % or days_to_full < 3 (7-day linear slope) → push (S5 interruption with urgency 1). The plan prefers **move_cold**, then **compress**, then **delete**, and stops once `target_free_bytes` is reached.

Purge proposal (stored in `lar.proposals`, tool `storage.purge`, class commit; irreversible items need per-item confirmation):
```json
{ "proposal_id": "01J…", "volume": "/", "trigger": {"used_pct": 93.1, "days_to_full": 2.4},
  "target_free_bytes": 21474836480, "expected_used_pct_after": 78.0, "irreversible_bytes": 3221225472,
  "items": [
    {"dataset_id": "minio:processed-documents/2025/", "bytes": 9663676416, "last_access": "2026-03-02", "active_refs": 0,
     "recoverability": 0.8, "recover_how": "re-run Tika from tika-pipe originals", "V": 0.19, "action": "move_cold", "irreversible": false},
    {"dataset_id": "ollama:qwen2.5:7b", "bytes": 4700000000, "last_access": "2026-08-11", "active_refs": 0,
     "recoverability": 1.0, "recover_how": "ollama pull", "V": 0.05, "action": "delete", "irreversible": false}],
  "expires_at": "…" }
```
The owner can untick items (edit); execution emits `lar.ops.storage.purged` per item with bytes freed.

**Discovery and fixed mount path** (host files in repo under `host/`, installed by a human step):
```
# host/udev/99-lar-storage.rules
ACTION=="add", SUBSYSTEM=="block", ENV{ID_FS_LABEL}=="LARDATA-*", TAG+="systemd", ENV{SYSTEMD_WANTS}+="lar-storage@%k.service"
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", ENV{ID_FS_TYPE}=="", RUN+="/usr/local/libexec/lar/t0-report-blank %k"
```
- Labelled filesystems `LARDATA-<name>` (owner-prepared) are tier-1: `lar-storage@.service` mounts them at **`/srv/lar/volumes/<name>`** (`nodev,nosuid,noexec`) and writes `/run/lar/storage-events/<ts>.json`; Lar reads the spool and emits `lar.ops.storage.discovered`.
- A blank or unlabelled disk only produces a report; formatting is tier-2 (`storage.format`, proposal).
- Tiers: **hot** = Qdrant data, Postgres `lar`, `lar_bus`, drafts of active deep-work jobs; **cold** = MinIO objects older than 90 days without refs, old backups, exported event partitions. Cold MinIO uses ILM transition to a second MinIO instance `minio_cold` (data dir on `/srv/lar/volumes/<cold>`), registered with `mc ilm tier add minio …` [U for the pinned image]; Docker volumes move with a stop → rsync → bind-mount swap proposal (tier 2).

### 10.3a Backup and restore (items 29, 46, 49; v1.5, corrected in v1.6)
| Asset | Method | Schedule (Europe/Zurich) | Notes |
|---|---|---|---|
| Postgres DB `lar` | `pg_dump -Fc` as `lar_backup` | nightly 02:30, plus before every migration (28) | includes the append-only `lar.shred_tombstones`; `lar.shred_keys` goes in its own dump (next row) |
| Postgres `lar.shred_keys` | separate `pg_dump -t` | nightly, same run | **same retention as the data (7/4/12)** so every backup that holds ciphertext also holds its key; erasure is propagated by tombstones (below), never by key-backup expiry |
| Qdrant per-namespace collections `lar_memory__<ns>` | **not backed up off-box (v1.6)** | — | payloads hold record ids only; a restore re-embeds from the decrypted records, so erased records cannot come back as vectors. MIG's local pre-migration Qdrant snapshots are deleted once the migration is verified (≤ 7 days) |
| MinIO `lar-*` buckets (`lar-docs`, `lar-capture`, `lar-delivery`, `lar-export`; `lar-events` retired in v1.7) and `kb-private/lar/` | `mc mirror --overwrite` to local staging | nightly 03:00 | `lar-docs` and `lar-capture` objects are already ciphertext under per-record keys (§10.3b); object versions honoured |
| Registry, policy, schemas, values | git | on commit | not in the backup set |
| `lar_bus` AOF | not backed up | — | rebuildable from the outbox |
| Lar keys (confirm, identity, witness, VAPID, `LAR_SECRETS_KEK`, Qdrant keys, restic password) | `age`-encrypted bundle to the owner's **offline** recipient only | on every key change | stored as a separate object `keys/bundle-<date>.age` on the backup target (outside the restic repository, so it is not circular) plus one owner-held off-box copy. **Never written to LARRECOVERY by the VM** (that volume is read-only); the owner may copy it there only during an offline volume rebuild |
| Floor keys (minisign recovery key, offline age key) | never online | at creation | paper + USB held by the owner (human step) |

- **Off-box target:** one `restic` repository on an owner-chosen target, reached through `lar_egress`: preferred a second owner machine on the tailnet (`rest-server` over Tailscale), alternative an S3-compatible bucket in CH/EU. Target choice and its credential are owner input (§18.1).
- **Encryption:** restic (AES-256 + Poly1305) with a repository password stored in `lar.secrets` and in the offline key bundle; no plaintext leaves the box.
- **Retention:** `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune` for every tag, including `shred_keys` (v1.6: keys live at least as long as the longest backup).
- **Tombstones on restore (v1.6):** `lar.shred_tombstones (key_id, record_ref, erased_at)` is append-only and holds no content. `host/libexec/lar-restore` (v1.7: S8.2, a Lar path outside `host/floor/**`; used by the monthly drill and by the owner at the console, never by the floor) always loads the **newest** tombstone list available (live DB, else the newest snapshot) and deletes those keys and every derived row that references the record ids (cards, proposals, activity text) **before** decrypting anything. A restore that cannot read a tombstone list refuses to decrypt. Test: a fixture key tombstoned after the backup must fail to decrypt after restore.
- **Honest residual:** until the last backup that contains a shredded key expires (≤ 12 months), the old backup bytes still hold that ciphertext and its key. In that window erasure is procedural (every restore applies the tombstones first, enforced and tested in `lar-restore`); after it, erasure is cryptographic.
- **Restore drill (v1.6 decision):**
  - **Monthly, unattended** (`lar-restore-drill.timer`; v1.8: `lar-restore-drill.service` runs as root, outside Lar's privilege tiers, because it needs Docker for the `lar-drill` project, the live KEK and the restic password; it records which of browserless and mcp-playwright are running (`docker compose ps --status running --services` into `/run/lar-drill/was-running`), stops them with `docker compose stop` (full file set via `lar-compose-env.sh`), and `ExecStopPost=` starts again, whatever the result, only the services listed in that file (v1.9; both are on-demand, `restart: "no"`)): restores the latest snapshot into the isolated compose project `lar-drill` (no network to live services) using the **live** KEK and restic password (compose secrets), runs `restic check --read-data-subset=5%`, `lar-migrate verify`, row counts per table and namespace against the backup manifest, sha256 of 20 random MinIO objects, decryption of one secret and five per-record ciphertexts per namespace, the tombstone test above, and a re-embed count for a sample collection. For the **offline-key bundle** it checks integrity only (age header parses, recipient equals the owner's offline public recipient, sha256 matches the manifest, bundle is newer than the last key rotation). It **cannot and does not decrypt the bundle**: the offline key is never on the box. Result: `lar.ops.backup.drill_passed|drill_failed`, card on failure.
  - **Quarterly, human-run** (human gate, §18.3 L-DRILL-Q; the quarterly reminder card is a scheduler trigger that S8.2 registers through S5.1's scheduler API at install, v1.7): at the console the owner decrypts the bundle with the offline key into a tmpfs, compares each key fingerprint with the inventory (§10.4a), runs `lar-restore --keys-from-bundle` into `lar-drill` using **only** bundle keys (no live secrets), checks the same assertions, then wipes the tmpfs and records the result with `lar-floor drill-record` (append-only floor log `/var/log/lar-floor/drills.jsonl`, root 0644; v1.8: the floor emits no Lar event; S8.1's health sampler reads that file read-only and emits `lar.ops.backup.offline_drill_recorded`).
  - **Floor boundary (v1.7):** the floor's recovery mode (46) does **not** restore data. It keeps exactly three actions (freeze, rotate, restore-images). After `restore-images`, a full data restore is a human console step with S8's `host/libexec/lar-restore`, which uses Docker, Lar's keys and Lar's schema and is therefore a Lar path, not floor code.
- **Verification (static in the marathon):** command generation tests for a fixture inventory and a drill run against fixture archives (§17.1d); the first live backup and drill are post-run items (§18.3).

### 10.3b Retention and erasure across stores (v1.5, corrected in v1.6)
| Store | Retention | Erasure path (hard delete, 68 and member exit 58) |
|---|---|---|
| `lar.events` (append-only) | 13 monthly partitions, dropped whole (v1.7) | events carry no content by the frozen content rule (§2.2) and its lint; only ids, hashes and `data_ref`s into stores whose records are per-record encrypted; nothing to rewrite |
| `lar.call_parts` (tool arguments, streamed output, results; S2) | 14 days | per-call key; erasure of a namespace shreds its call keys |
| erasable records (road 68, captures 62, memory 11, documents 54) | until erased | **per-record encryption (v1.6) in every store where erasure is claimed:** memory `statement` and `structured`; capture objects and `transcript`; `lar-docs` objects and artifact `title`/`physical_location`; road entries. Each row carries `key_id` → `lar.shred_keys`; `lar_core` encrypts before writing and decrypts in memory only. Erase = append a tombstone, delete the key (crypto-shred), delete the row, Qdrant points and all MinIO object versions, and rewrite derived rows (cards, proposals, activity) to "erased" |
| `lar.activity` | 400 days | rows reference record ids; text fields of erasable records are rendered from the record, so they disappear with it |
| Redis `lar:events:v1` | ~7 days (`MINID`) | ids only |
| MIG snapshots (`backups/lar/`, keep 3) and restic backups | 3 snapshots / 7-4-12 | keys are kept as long as the backups; every restore applies the newest tombstones before decrypting (§10.3a); cryptographic erasure in old backup bytes completes when the last backup holding the key expires (≤ 12 months) |
| exports (52) | owner-held, outside Lar | cannot be reached; erasure report lists exports created before the erasure; imports skip tombstoned ids |
| witness records (66) | until the owner deletes | keep only `entry_id`, resolving to "erased by owner" |
| Pi-hole query log (48) | 30 days (FTL `MAXDBDAYS=30`, human step) | not Lar data; namespace-free |
| auditd logs (47) | logrotate 5 × 200 MB, root-only | floor data; never read by Lar |
| floor alert log `/var/log/lar-floor/alerts.jsonl` | 1 year | ids and hashes only |
| Qdrant collections | life of the record | point deleted with the record (erasure path above) |
| stores without per-record keys (v1.8: `lar.proposals` and `lar.card_bodies` have per-record keys and are not in this row; `lar.cards` structure only, `lar.activity`, `lar.intake`, `lar.claims`) | as listed above | **erasure is not claimed for their backup bytes**: live rows are rewritten on erase and restores purge rows that reference tombstoned record ids; old backup bytes keep the derived text until they expire (≤ 12 months) |
| member exit (58) | on owner + member confirmation | namespace export offered, then every per-namespace key shredded and the namespace's rows, collections and buckets deleted |

### 10.3c Resource budget (v1.5, corrected in v1.6 and v1.7)
**Every service has a memory limit (v1.6).** The repo leaves tika, minio, n8n, the four AFFiNE services, mcp_gateway, langgraph_supervisor, n8n_mcp, helper_index, vikunja and ntfy unlimited [V compose @ 922c311]; Lar adds the limits below: for pre-existing services in `compose/lar/s8.yml` (EGR.1, v1.7), for Lar services in their owners' regions with exactly these values (the prompts repeat them; `test_resource_budget.py` fails on any difference). Existing limits change only where the table says so. Values are ceilings to be tuned by the live load test (§18.3 L-LOAD) [U per service], but the **sum is a hard rule**: it must stay ≤ 12,288 MB including Ollama, all Lar services, on-demand services and the host Qdrants. A static test (`tests/contracts/test_resource_budget.py`) parses the merged output of `docker compose config` with `scripts/lar-compose-env.sh` sourced (base file plus every `compose/lar/s<N>.yml`, v1.8; `test_egress_env.py` reads the same merged config) and the floor units and fails if any service lacks a limit or the sum exceeds the profile's budget.

| Service | Repo limit [V] | v1.7 limit (MB / CPU) | Service | Repo limit [V] | v1.7 limit (MB / CPU) |
|---|---|---|---|---|---|
| postgres | 512M | 608 / 0.5 | mcp-playwright | 2G | 512 / 0.5 |
| redis (`maxmemory 256mb` unchanged [V]) | 256M | 320 / 0.25 (v1.7: above maxmemory) | mcp-filesystem | 256M | 64 / 0.1 |
| ollama (`ollama`) | 2G | 2048 / 1.0 | mcp-fetch | 256M | 96 / 0.1 |
| open-webui | 2G | 1024 / 1.0 | mcp-memory | 256M | 64 / 0.1 |
| tika | none | 384 / 0.5 | vikunja (`personal-os`) | none | 160 / 0.25 |
| minio | none | 256 / 0.25 | ntfy (`personal-os`) | none | 48 / 0.1 |
| n8n | none | 384 / 0.5 | gluetun (`provider-vpn`) | 256M | 160 / 0.25 |
| affine | none | 384 / 0.5 | vpn_rotator (`provider-vpn`) | 64M | 32 / 0.1 |
| affine_migration (one-shot) | none | 64 / 0.1 | pocket_id (`personal-assistant`) | 256M | 96 / 0.1 |
| affine_postgres | none | 192 / 0.25 | **lar_core** | new | **1024 / 1.0** (1024 reservation) |
| affine_redis | none | 64 / 0.1 (v1.8: `compose/lar/s8.yml` repeats the repo command and adds `--maxmemory 48mb --maxmemory-policy volatile-lru`, build check U-AFR-1) | **lar_bus** (`maxmemory 192mb`) | new | **256 / 0.25** |
| mcp_gateway | none | 256 / 0.25 | ts_lar (`tailnet`) | new | 96 / 0.1 |
| litellm | 1G | 512 / 0.5 | ts_lar_app (`tailnet`) | new | 96 / 0.1 |
| langgraph_supervisor | none | 160 / 0.25 | lar_egress | new | 96 / 0.25 |
| browserless | 2G | 512 / 0.5 | agent_runner (`agent-runners`) | new | 512 / 0.5 |
| n8n_mcp | none | 96 / 0.1 | lar_sandbox (on demand) | new | 192 / 0.25 |
| pihole | 256M | 128 / 0.25 | lar_migrate (one-shot) | new | 192 / 0.25 |
| nginx | 256M | 96 / 0.25 | qdrant.service (host, `MemoryMax`) | 1G (compose) | 512 / 0.5 |
| helper_index | none | 160 / 0.25 | lar-qdrant.service (host, `MemoryMax`) | new | 256 / 0.25 |
| tika_minio_processor | 512M | 160 / 0.25 | | | |

**Arithmetic (12 GB profile, everything above running at once):** existing services 9,040 MB (postgres 608 + redis 320 + ollama 2,048 + open-webui 1,024 + tika 384 + minio 256 + n8n 384 + AFFiNE 704 + mcp_gateway 256 + litellm 512 + langgraph 160 + browserless 512 + n8n_mcp 96 + pihole 128 + nginx 96 + helper_index 160 + tika_minio_processor 160 + mcp-* 736 + vikunja 160 + ntfy 48 + gluetun 160 + vpn_rotator 32 + pocket_id 96) plus Lar 2,464 MB (lar_core 1,024 + lar_bus 256 + ts_lar 96 + ts_lar_app 96 + lar_egress 96 + agent_runner 512 + lar_sandbox 192 + lar_migrate 192) plus host Qdrants 768 MB = **12,272 MB ≤ 12,288 MB** (CPU ceilings sum to 12.6 and are shares, not reservations). `open_terminal` (repo 1G, profile `open-terminal`) and the compose `qdrant` (moved to the host, profile `legacy-qdrant`) are **not** in the budget: starting either requires stopping `browserless` and `mcp-playwright` first (`lifeforge.sh` refuses otherwise; static test). The monthly `lar-drill` compose project (S8.2) has its own 1,024 MB cap and runs only after `lifeforge.sh` stops `browserless` and `mcp-playwright` (1,024 MB) for the drill and restarts them afterwards.

**OS headroom (v1.7, stated):** the 12,288 MB budget covers containers and the host Qdrants only. The OS, dockerd/containerd, the floor units, auditd, tailscaled and the page cache need about 1.5–2 GB more. So the **recommended VM is 14 GB RAM** (≈ 1.7 GB headroom at the full 12 GB set). On a 12 GB VM, run the 12 GB set without `browserless`, `mcp-playwright` and the AFFiNE services (−1,728 MB, ≈ 1.7 GB headroom). The VM size is owner input (§18.1).

**8 GB profile (minimum):** the 12 GB set minus Ollama (2,048), browserless (512), mcp-playwright (512), the four AFFiNE services (704), agent_runner (512) and lar_sandbox (192) = **7,792 MB ≤ 8,192 MB** of container budget; with OS headroom that profile needs a ≥ 10 GB VM. Without Ollama there is no `lar-local`: `llm.call()` and the LiteLLM hook fall back to deterministic classification only, `local_only` and `secret` work is deferred (never sent to the cloud), and the card says so. Recommended VM (v1.7): 14 GB RAM and ≥ 4 vCPU (12 GB container budget + headroom, above); the actual VM size is owner input (§18.1).
- The compose file comments a "1-vCPU host" and the README recommends 8 GB+ [V]. The actual VM size is unverified and is owner input (§18.1); the marathon does not depend on it (static verification), the live rollout does.
- **Host overhead:** the auditd `connect` rule is the costliest floor rule on a small VM; S9.2 scopes it to Lar container cgroups in auditwatch and documents `-F success=1` only. RLS adds one indexed predicate per query; its overhead stays [U] until the live load test (§18.3 L-LOAD).
- **Growth:** events ≈ 0.5–1.5 KB each now that they are content-free (v1.7); at 5,000 events/day the 13-month window is ≈ 1–3 GB in Postgres; Qdrant ≈ 1.5 KB per memory point. S8.2's storage forecast (29) tracks real growth.

### 10.4 Item 30 — Privilege boundaries
- Host user **`lar`** (system user, home `/srv/lar`, not in `sudo`, `docker`, `adm`). Lar containers never mount `docker.sock` (unlike `helper_index` and `vpn_rotator` today).
- **`lar-hostd`** [N]: a small systemd service running as `lar`, socket `/run/lar/hostd.sock` (bind-mounted into `lar_core` only). It accepts `{action, args, proposal_ref?, approval_sig?}` for actions in its catalog and runs exactly one root-owned wrapper via `sudo -n`.
- Wrappers in `/usr/local/libexec/lar/` (root:root 0755, sources in `host/libexec/`), each validating its arguments (paths must resolve under `/srv/lar/` or match a service allowlist; tier-3 paths always rejected).

Sudoers (repo `host/sudoers/50-lar`, installed to `/etc/sudoers.d/50-lar`, root:root 0440, CODEOWNERS-reviewed like code):
```
# /etc/sudoers.d/50-lar  — installed from host/sudoers/50-lar. Lar cannot edit this file (root-owned 0440; lar has no sudoedit/visudo/tee rights).
Defaults:lar  env_reset, secure_path="/usr/local/libexec/lar:/usr/sbin:/usr/bin", !requiretty, log_output, iolog_dir=/var/log/sudo-io/lar
# Tier 1 — self-service, no approval
Cmnd_Alias LAR_T1 = /usr/local/libexec/lar/t1-mount-volume, /usr/local/libexec/lar/t1-unmount-volume, \
                    /usr/local/libexec/lar/t1-own-datadir, /usr/local/libexec/lar/t1-restart-own, \
                    /usr/local/libexec/lar/t1-container-stats
# Tier 2 — gated: the wrapper refuses to run without an Ed25519 approval signed by the S2 proposal confirm flow
Cmnd_Alias LAR_T2 = /usr/local/libexec/lar/t2-format-disk, /usr/local/libexec/lar/t2-network-config, \
                    /usr/local/libexec/lar/t2-install-package, /usr/local/libexec/lar/t2-move-volume
lar ALL=(root) NOPASSWD: LAR_T1, LAR_T2
# Tier 3 — forbidden: no entry exists. Wrappers additionally reject /home/*, /root, /etc/shadow, /etc/sudoers*, /etc/pam.d, /etc/ssh, /boot, EFI and bootloader paths.
```
Tier-2 approval: the wrapper verifies `approval_sig`, the Ed25519 approval record of §4.4 `{proposal_id, arguments_hash, sub, ns, exp, jti}` signed with `sk_confirm` (for host actions the proposal's tool is the action and `arguments_hash` covers the args), against `/etc/lar/confirm.pub` (root-owned), and rejects a reused `jti`. The private key lives only in `mcp_gateway` and signs only on the human confirm flow from S2; neither `lar` nor `lar_core` holds it, so Lar cannot approve itself.

Mapping to the S2 model (host tools are registry manifests under `personal-assistant/lar/registry/tools/host/` with a `privilege` block `{tier, wrapper}`):
| Tier | Examples | S2 side-effect class | Policy decision | Failure class on refusal |
|---|---|---|---|---|
| 1 | mount discovered `LARDATA-*` volume, manage `/srv/lar/**`, restart `lar_core`/`lar_bus`/`agent_runner`/`ts_lar`, read container stats | commit, reversible, internal | allow (obligations `log_activity`, `verify_after`) | — |
| 2 | format disk, change network config, install package, move a Docker volume | commit, irreversible or host-config | allow_as_proposal + signed approval | NEEDS_CONFIRMATION |
| 3 | other users' homes, auth files, sudoers, bootloader | — | deny (no manifest may declare tier 3) | PRIVILEGE_FORBIDDEN |
A CI lint (`scripts/lar-privilege-lint.py`) fails if a manifest's tier disagrees with the sudoers file, if a tier-1 manifest is irreversible, or if any sudoers line contains a wildcard argument.

### 10.4a Secret store, key inventory and rotation (item 30; v1.5)
**Secret store** (built by BUS.1 in wave 2, platform-owned, so items 51, 57, 62 and EGR.1 can use it):
- Table `lar.secrets (id, ns, name, purpose, ciphertext, nonce, dek_wrapped, kek_id, created_at, rotated_at, revoked_at)` with RLS on `ns`.
- Envelope encryption (XChaCha20-Poly1305, PyNaCl): a per-secret data key, wrapped with the KEK. The KEK `LAR_SECRETS_KEK` is a compose **secret** from a host file `/etc/lar/secrets.kek` (root-owned 0400, created by the owner: human step), mounted read-only at `/run/secrets/lar_secrets_kek`. `lar_core` never writes `.env` or the KEK.
- API (internal; `svc:*` identity tokens only, §2.3a): `put`, `get`, `rotate`, `shred`. Every `get` writes an activity row with metadata only. The same mechanism provides the per-record keys in `lar.shred_keys` (§10.3b).

**Key inventory and rotation:**
| Key | Holder | Rotation | Procedure |
|---|---|---|---|
| `LAR_SECRETS_KEK` | host file, compose secret | yearly or on suspicion | `lar-secrets rewrap --new-kek` re-wraps all data keys; old KEK destroyed after a verified drill |
| confirm/approval signing key `sk_confirm` (24, 30) | **`mcp_gateway` only** (compose secret from root-owned `/etc/lar/keys/confirm.key`, 0400; never `lar-hostd`, `lar_core` or the host `lar` user, which hold only `confirm.pub`; §10.4) | yearly | human step at the console: new keypair, `confirm.pub` swapped in `/etc/lar/` and the verifiers, outstanding approvals expire (≤ 15 min) |
| identity signing keys (`edge`, `owui` in `mcp_gateway`; one per `svc:*` service) | compose secrets per service | 90 days | dual-key window of 24 h (verifiers accept old + new public key) |
| `LAR_SUPERVISOR_KEY` (supervised marker only; no identity; v1.7 replaces `LAR_INTERNAL_KEY`) | compose secret `secrets/lar_supervisor_key` mounted only into `mcp_gateway` and `langgraph_supervisor`, generated by `lifeforge.sh generate-secrets` (S2.1) | 90 days | dual-key window of 24 h |
| bus ingestion (n8n, LiteLLM, `lar_egress`) | each service's own `svc:` identity key (row above) + owner binding in `personal-assistant/lar/services.yaml` | 90 days | as identity keys |
| nginx edge credential (`$lar_edge_key`) | root-owned nginx include + `mcp_gateway` compose secret | 90 days | rotate both, reload nginx |
| witness keys (66) | `lar-witness` user | yearly | new key; old public key kept for verification; anchor records the switch |
| floor anchor key (66, v1.8) | root-only `/etc/lar-floor/anchor.key` (minisign; public `anchor.pub`) | yearly | `lar-floor anchor-keygen` at the console; old public key kept; the switch is an anchor record |
| floor minisign key (47) | offline | on compromise only | re-sign `digests.lock`; LARRECOVERY rebuilt |
| VAPID keys (50) | `.env` (owner) | on compromise | devices re-subscribe |
| Qdrant API keys, LiteLLM virtual keys (incl. `LAR_OWUI_LITELLM_KEY`) | `.env` (owner) | 90 days | rotate + restart the consumer |
| egress `Proxy-Authorization` credentials | per-service compose secret files `secrets/egress/<service>` (gitignored, generated by `lifeforge.sh generate-secrets`); `lar_egress` reads the same files, never `lar.secrets` | 90 days | regenerate + restart both |
| canary `k_floor` (47) | root-only | 90 days | floor timer; outstanding tokens invalidated |
| restic password | `lar.secrets` + offline bundle (+ root-only copy `/etc/lar/keys/restic.pass`, the bundle's input) | on compromise | v1.9 order, at the console as root: `restic key add` (new password) → write it into `lar.secrets` and atomically into `/etc/lar/keys/restic.pass` (root, 0400) → verify `restic -r <repo> --password-file /etc/lar/keys/restic.pass snapshots --latest 1` opens the repository → only then `restic key remove <old id>` → run `lar-keybundle` and check that `bundle-<date>.json` is newer than the rotation (human step L-KEYS) |

Every rotation emits `lar.ops.key.rotated {key_id, by}` (no key material).

### 10.5 Item 31 — Lar's own health monitoring
Sampler in `lar_core` every 30 s → `lar.health_samples(ts, metric, labels jsonb, value, unit)` (partitioned daily, raw 48 h, 5-min rollups 30 days).
| Metric | Source |
|---|---|
| `container.cpu_pct`, `container.mem_bytes`, `container.restarts` | `t1-container-stats` wrapper (`docker stats --no-stream`), no docker.sock in Lar |
| `bus.outbox_unpublished`, `bus.group_lag{group}`, `bus.pending{group}` | `lar.events`, `XINFO GROUPS`, `XPENDING` |
| `queue.depth{status}`, `queue.oldest_age_s` | `lar.tasks` |
| `mem.growth_bytes_per_h{service}` | slope over 1 h of `container.mem_bytes` |
| `model.ttft_ms{alias,p50/p95}`, `model.error_rate{alias}` | `lar.agent.run.*` events and LiteLLM responses |
| `tool.error_rate{tool}`, `tool.latency_ms{tool}` | `lar.activity` |
| `net.vpn_up`, `net.public_ip_changed`, `net.protected_ratio`, `dns.latency_ms` | Gluetun `/v1/publicip/ip`, S8.5 classification, resolver probes |
| `disk.used_pct{volume}`, `disk.days_to_full` | statvfs on mounted paths |
Detection: EWMA baseline with z > 3 for 3 consecutive samples, or hard limits (group lag > 500, unpublished > 1,000, memory projected to hit its compose limit within 6 h, p95 TTFT > 2× 7-day baseline).

Diagnosis classes and rules:
| Class | Signature |
|---|---|
| `resource_spike` | host CPU/memory/IO saturation coincides across ≥ 2 services |
| `connector_misbehaving` | one tool/connector's error rate or latency is an outlier while other tools are normal |
| `upstream_slowdown` | all callers of one provider degrade while local services are healthy |
| `self_regression` | change point within 30 min of `lar.ops.migration.applied` or an image change |
| `network` | VPN down/rotating (`vpn_rotator` ntfy, Gluetun health), DNS failures, protected ratio drop |
| `unknown` | none above with score ≥ 0.5 |
Diagnosis record:
```json
{ "diagnosis_id": "01J…", "opened_at": "…", "closed_at": null, "severity": "warn|crit",
  "symptom": {"metric": "model.ttft_ms", "labels": {"alias": "lar-default", "q": "p95"}, "observed": 9100, "baseline": 3200, "z": 4.2},
  "hypotheses": [{"class": "upstream_slowdown", "score": 0.72, "evidence": [{"metric": "model.ttft_ms", "labels": {"alias": "lar-fast"}, "window": "15m", "summary": "+180% on all OpenAI routes"}]},
                 {"class": "resource_spike", "score": 0.11, "evidence": []}],
  "verdict": "upstream_slowdown", "confidence": {"$ref": "lar://schemas/confidence/1"},
  "actions_taken": ["router: prefer lar-local for scheduled work for 30 min"], "proposals": [],
  "charts": [{"metric": "model.ttft_ms", "labels": {"alias": "lar-default"}, "from": "…", "to": "…", "baseline_band": true}],
  "related_events": ["01J…"] }
```
Alerts are S3 cards (Health tab draws the `charts` specs from `lar.health_samples`) and go through the S5 interruption score; ntfy gets a one-line summary plus a delivery link (§10.6) to an SVG chart.
**Eval meta-measurement:** every eval replay and shadow result carries `env {p95_ttft_alias, group_lag, host_load, vpn_up}`; shadow results from degraded windows are excluded from model selection; weekly meta-cases of task_type `self_diagnosis` score MTTD, MTTR, false-alert rate and owner-confirmed diagnosis accuracy.

### 10.5a External heartbeat (item 31; v1.5)
A watcher that runs on the same box cannot report the box being down.
- `lar_core` sends `GET <heartbeat_url>/<lar-uuid>` every 5 min through `lar_egress`, with status `ok|degraded` only (no content).
- The floor sends its own heartbeat from a host timer `lar-floor-heartbeat.timer` (curl direct, not through Lar) every 5 min, **only while NORMAL** (v1.6). FROZEN denies all outgoing traffic, so FROZEN is signalled by the heartbeat stopping (the dead-man's switch alerts after 15 min) and locally by the console banner, `wall` and the LED.
- An external dead-man's switch alerts the owner (email or push) when either stops for 15 min: a self-hosted Healthchecks on another owner machine reached over the tailnet, or a hosted Healthchecks.io account. The choice and the account are owner input (§18.1); until then the senders are built and disabled.

### 10.6 Item 34 — Privacy-compliant delivery
Bucket **`lar-delivery`** (private, ILM expiry 30 days) and a dedicated MinIO user `lar-delivery-svc` (Lar paths stop using the root `admin` credentials):
```json
{ "Version": "2012-10-17",
  "Statement": [{ "Effect": "Allow", "Action": ["s3:PutObject","s3:GetObject","s3:DeleteObject"], "Resource": ["arn:aws:s3:::lar-delivery/*"] },
                { "Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": ["arn:aws:s3:::lar-delivery"] }] }
```
Links are served by `lar_core` (`GET /d/{link_id}?t=<token>`), not as raw presigned URLs, so one-time-view, revocation and audit work:
```json
{ "link_id": "01J…", "object": {"bucket": "lar-delivery", "key": "2026/12/…/report.pdf", "sha256": "…", "bytes": 182344, "content_type": "application/pdf"},
  "audience": "owner|tailnet_user|external", "recipient_ref": "person:…", "token_hash": "sha256:…",
  "created_by_run": "01J…", "created_at": "…", "expires_at": "…", "max_views": 1, "views": 0, "one_time_view": true,
  "require_identity": "tailnet|none", "revoked_at": null, "jurisdiction": "CH" }
```
Defaults: expiry 72 h (max 30 days), token 32 random bytes shown once and stored hashed, `one_time_view` optional, every view emits `lar.delivery.link.viewed`. Reachability: LAN (nginx `/d/`, allowlisted) and tailnet (`ts_lar` path `/d/`). **No public exposure** is added (Funnel stays blocked); a public hostname would be a separate owner decision.
Third-party processors are allowed only from `personal-assistant/lar/vendors.yaml` with `jurisdiction ∈ {CH, EU/EEA}` (or an adequacy decision) and `dpa: true`; the list starts empty, so delivery is self-hosted only. Policy: `delivery.share_external` is class commit external → proposal.
**Fallback (external recipient):** Lar prepares the artifact locally, encrypts it with `age` to the recipient's key when the relationship edge carries one, otherwise with a 6-word passphrase, and shows a card "forward via your encrypted channel (Signal, Threema, Proton)"; the passphrase is shown separately; Lar never sends it through a third party itself (`lar.delivery.fallback.prepared`).

### 10.7 Item 35 — Privacy network as a first-class resource
- **`lar_egress`** [N]: CONNECT-only forward proxy (no TLS interception), 172.20.0.42, the only egress for the **egress-subject services** `lar_core` (.40), `litellm` (.28), `mcp-fetch` (.32), `mcp-playwright` (.34), `agent_runner` and `lar_sandbox`. It enforces **host-level** rules per calling service (source IP → service map plus a per-service `Proxy-Authorization` credential from `secrets/egress/<service>`): a host allowlist per service (LiteLLM: provider API hosts; `lar_core`: push services, heartbeat, onboarded source hosts; `mcp_fetch`/`mcp_playwright`: any public host, private ranges denied), the cleartext ban and the path rule. **It cannot see URLs, payloads or data classes** (no TLS interception). `local_only`/`secret` data is therefore stopped **before** it leaves the caller: `llm.call()` + `classify.check` (§2.3a) and LiteLLM route metadata (`lar_privacy`) are the enforcement points for privacy class; the proxy is defence in depth for destinations. Core proxy built by slice **EGR.1 (wave 3)**; S8.5 (wave 10) adds provider detection and the routing hook.
- **Mandatory, network-level (v1.6):** the proxy env is not trusted on its own.
  - **DOCKER-USER rules** generated by `scripts/lar-egress-rules.sh` (EGR.1) from the compose IP map: forwarded traffic from each egress-subject IP to anything outside `172.20.0.0/16` is dropped; only `lar_egress` (.42) may leave. Installing the rules is a host change (human step, §18.3 L-EGR.1); a static test checks that every egress-subject service in `docker-compose.yml` has a static IP covered by a rule.
  - **New services** (`agent_runner`, `lar_sandbox`) join only the `internal: true` network `lar_egress_net` (no default route), which `lar_egress`, `lar_core` and `mcp_gateway` also join; they are not on ai_network and cannot reach the internet except through the proxy.
  - **Self-probe:** at start `lar_core` tries one direct connection to a public IP (v1.7: valid only because LF-EDGE now matches DNAT'ed inbound traffic alone, §3.2; it probes TCP 443 and TCP 853, so a stray edge rule cannot fake "enforced"). If it succeeds (rules not installed), it refuses every cloud route, keeps `lar-local` only and shows a card until the rules are in place.
  - **Playwright:** Chromium in `mcp-playwright` ignores `HTTPS_PROXY`, so the proxy is given explicitly: `mcp-tools/playwright/lar-config.json` sets `browser.launchOptions.proxy = {server: "http://lar_egress:3128", username: "mcp-playwright", password: <from /run/secrets/egress_mcp_playwright>}` and the image CMD adds `--config /app/lar-config.json` [U: config key names for the pinned `@playwright/mcp` version; checked with `--help` at build]. A static test parses the Dockerfile CMD and the config. The DOCKER-USER rule is the backstop if the flag is ignored.
  - All Lar-added and `mcp-*` services set `cap_drop: [NET_RAW]` (no source spoofing on the bridge).
  - **Proxy env and `NO_PROXY` (v1.7, frozen in `docs/lar/contracts/egress-service.yaml`; per-service profiles v1.8):** `HTTPS_PROXY`/`HTTP_PROXY` (and lower-case copies) point at `http://<svc>:<credential>@lar_egress:3128`.
    - **v1.8, fetchers get no internal bypass:** the services that fetch untrusted URLs (`mcp-fetch`, `mcp-playwright`, `lar_sandbox`, profile `untrusted_fetchers`) get `NO_PROXY=localhost,127.0.0.1,::1` and nothing else. Every request they make, including one to `http://n8n:5678/webhook/…`, `lar_core`, `minio` or `172.20.0.13`, therefore reaches `lar_egress`. The proxy refuses plain `http` and refuses `CONNECT` to any name that resolves (checked after resolution, against DNS rebinding) to RFC1918, link-local, loopback, CGNAT/tailnet `100.64.0.0/10` or `fd7a:115c:a1e0::/48`. So a prompt-injected page cannot make the read-only fetch tool trigger an n8n webhook directly and bypass the gated `n8n_run_webhook`.
    - **Network backstop:** `scripts/lar-egress-rules.sh` also prints, for the fetcher IPs (`mcp-fetch` .32, `mcp-playwright` .34), DOCKER-USER rules that accept `ESTABLISHED,RELATED` (replies to inbound calls from n8n's MCP Client nodes [V docker-compose.yml L895–897]; v1.9 correction, `mcp_gateway` never calls the fetchers) and `lar_egress` (.42) port 3128, then drop every other destination inside `172.20.0.0/16`. Whether intra-bridge traffic traverses DOCKER-USER (`br_netfilter`, `bridge-nf-call-iptables=1`) is build check U-EGR-4. `lar_sandbox` is already only on the internal `lar_egress_net`.
    - **Profile `internal_clients`** (`lar_core`, `litellm`, `agent_runner`): `NO_PROXY`/`no_proxy` = `localhost,127.0.0.1,::1,172.20.0.0/16,172.29.0.0/28,10.255.0.1,lar-qdrant-host,lar-local,` followed by every compose service name **and** `container_name` on `ai_network` and `lar_egress_net` (for example `ollama`, `openwebui`/`open-webui`, `mcp_fetch`/`mcp-fetch`). `scripts/lar-egress-rules.sh --no-proxy` (S8, EGR.1) generates the name list from the compose file, and CONTRACT.0 freezes the literal part. `tests/contracts/test_egress_env.py` fails if any internal name or IP that a Lar config file uses is missing: `lar-local`'s `api_base` `http://172.20.0.13:11434`, `lar-qdrant-host`, `http://lar_core:8000`, `postgres`, `lar_bus` and `minio`. Some HTTP clients ignore CIDR entries, so the individual static IPs of `ollama` (.13), `lar_core` (.40), `postgres` (.10), `lar_bus` (.41) and `minio` are listed too; per-client CIDR handling is build check U-EGR-1 (§18.2). Traffic to `10.255.0.1` (lar0) is host-local (INPUT, not FORWARD), so the DOCKER-USER egress drop never sees it. v1.8: `test_egress_env.py` also fails if a service in `untrusted_fetchers` has any `NO_PROXY` entry beyond `localhost,127.0.0.1,::1`.
  - **Credential injection (v1.7):** the per-service credential is a compose secret `/run/secrets/egress_<svc>`. A ~10-line POSIX wrapper `compose/lar/proxy-env.sh` (v1.8: frozen and committed by CONTRACT.0 in the coordinator's `compose/lar/`, so BUS.1 and S1.3 never need an EGR.1 file), mounted read-only at `/lar/proxy-env.sh`, reads it, exports the proxy URLs with the credential and `exec`s the original command. Repo-built images (`lar_core`, `mcp-fetch`, `mcp-playwright`, `agent_runner`, `lar_sandbox`) put the wrapper first in their `ENTRYPOINT`. For the third-party `litellm` image the owning override file sets `entrypoint: ["/lar/proxy-env.sh", <the image's original entrypoint>]` and keeps its `command`; the original entrypoint and the presence of `/bin/sh` are build check U-EGR-2. If an image has no shell, that service authenticates to the proxy by source IP alone (static IP, `NET_RAW` dropped), and the check records the exception.
  - **LiteLLM honouring `HTTPS_PROXY`** is build check U-EGR-3: if the pinned LiteLLM's HTTP client ignores it, every cloud route fails closed under the DOCKER-USER drop (LiteLLM keeps serving `lar-local`). The slice then parks with that finding; no direct-egress exception is added.
- **Path awareness:** Gluetun `/v1/publicip/ip` (as `vpn_rotator` already does) vs. a recorded ISP baseline → `egress_path ∈ {vpn_tunnel, isp_direct, tailscale_exit, local}`. Whether container egress follows the host tunnel when Gluetun runs with `network_mode: host` is [U] until tested live.
Policy:
```yaml
# personal-assistant/lar/network_policy.yaml
default: {require_path: vpn_tunnel, on_unavailable: hold}      # hold | warn_and_proceed | deny
rules:
  # privacy_class is enforced at the caller (llm.call / LiteLLM pre-call hook); the proxy only sees host:port and the calling service.
  - {id: service-allowlist, match: {host_not_in_service_allowlist: true}, decision: deny}
  - {id: no-cleartext, match: {scheme: http}, decision: deny, except_hosts: []}
  - {id: tailnet-direct, match: {dest_suffix: ".ts.net"}, path: tailscale_exit, decision: allow}
  - {id: non-eu-vendor, match: {vendor_jurisdiction_not_in: [CH, EU, EEA]}, decision: warn}
  - {id: owner-turn-degrade, match: {initiator: owner, path_available: false}, decision: warn_and_proceed}
providers:
  openai: {jurisdiction: US, dpa: unknown, alternatives: [lar-local]}
```
Classification event (sampled per caller × destination × minute):
```json
{ "type": "lar.net.request.classified",
  "data": { "caller": {"service": "litellm", "run_id": "01J…", "tool": null}, "dest_host": "api.openai.com", "dest_port": 443,
            "scheme": "https", "tls": true, "sni": "api.openai.com", "dns_path": "pihole", "egress_path": "vpn_tunnel",
            "protection": "protected|cleartext|unprotected_route", "vendor_id": "openai", "jurisdiction": "US",
            "bytes_out": 4211, "bytes_in": 18800, "decision": "allow|deny|warn|hold", "rule_id": "non-eu-vendor" } }
```
Warnings: repeated 403/451/captcha from VPN egress, or a provider that requires cleartext, raises `lar.net.provider.unprotected` and a card with options: switch alias (config PR via S1 routing), allow direct for this provider (logged, revocable), or use `lar-local`. The dispatcher and the live routing policy (§7.13) treat `net_ok(route)` as a constraint, like budget and hardware. Installing the DOCKER-USER egress rules (above) and any further host enforcement (forcing the tunnel) are human steps.

### 10.8 File-by-file delta (S8)
| Path | Today | Change |
|---|---|---|
| `lar-core/lar_migrate/` (`__main__.py`, `runner.py`, `snapshot.py`, `contract_tests.py`) | absent | migration runner (MIG.1) |
| `personal-assistant/lar/migrations/*.down.sql`, `*.manifest.yaml`, `008_ops.sql` (`schema_migrations`, `storage_datasets`, `health_samples`, `diagnoses`, `delivery_links`) | absent | new |
| `scripts/safe-update.sh` | backups `ai_platform` only [V]; own `-f docker-compose.yml`, `build --pull`, `up -d` [V L6, L398–404, L522] | also snapshot DB `lar`; refuse apply with untested pending migrations; v1.8: full compose file set, `--apply` stages only, `--rollback` via a signed lock (MIG.1) |
| `lifeforge.sh` | commands incl. `doctor`, `verify-vpn-egress` [V] | `lar-migrate`, `lar-host-install` (prints/execs the human install steps only with `--yes` on the host) |
| `lar-core/health.py`, `diagnose.py`, `storage.py`, `delivery.py` | absent | new |
| `lar-egress/` (`Dockerfile`, `proxy.py`, `tests/`) + compose service `lar_egress` 172.20.0.42 | absent | new |
| `host/sudoers/50-lar`, `host/libexec/t1-*`, `host/libexec/t2-*`, `host/systemd/lar-hostd.service`, `host/systemd/lar-storage@.service`, `host/udev/99-lar-storage.rules`, `host/lar-hostd/` | absent | new (installed by a human) |
| `CODEOWNERS` | maintainers on compose, nginx, helper [V] | add `/host/` and `/personal-assistant/lar/policy.yaml` |
| `personal-assistant/lar/registry/tools/{host,storage,delivery,net}/*.yaml` | absent | manifests with `privilege` blocks |
| `personal-assistant/lar/network_policy.yaml`, `vendors.yaml` | absent | new |
| `nginx/conf.d/default.conf`, `tailscale/serve/lar.json` | — | `/d/` → `lar_core` |
| `monitoring/prometheus.yml` | exporters commented [V] | unchanged; Lar health does not depend on Prometheus |

### 10.9 Handoffs, bus types, risks
Contracts: MIG.1 → every slice that adds state (BUS.1, S2.1, S4.1, …) ships `.down` + manifest and passes `snapshot-test`. S8.3 → S8.2 (mount/format/move via tiers). S8.1 → S5 (alerts through interruption), S6 (diagnoses in the log, meta-eval), S5 model selection (exclude degraded windows). S8.5 → dispatcher/routing (`net_ok`), S5 budget (provider switches), S8.1 (net metrics). S8.4 → S3 cards, S4 relationship edges (recipient keys).
New bus types: `lar.ops.migration.{planned,snapshot_tested,applied,rolled_back,failed}`, `lar.ops.storage.{scanned,pressure,discovered,mounted,purge_proposed,purged,tiered}`, `lar.ops.privilege.{requested,executed,denied}`, `lar.health.{anomaly,diagnosis.opened,diagnosis.updated,diagnosis.closed}`, `lar.delivery.{link.created,link.viewed,link.expired,link.revoked,fallback.prepared}`, `lar.net.{request.classified,path.changed,provider.unprotected,policy.held}`. New failure classes: `PRIVILEGE_FORBIDDEN`, `NETWORK_UNPROTECTED`, `MIGRATION_BLOCKED`, `STORAGE_PRESSURE`.
| Risk | Mitigation |
|---|---|
| A migration corrupts memory or the bus | expand/migrate/contract; snapshot test with contract tests; live snapshot before apply; advisory lock |
| Snapshot contains personal data and fills the disk | snapshots under git-ignored `backups/lar/`, encrypted with `age` to the owner key, retention 3, counted in storage judgment |
| Purge deletes something irreplaceable | sole-copy exclusion, per-item confirmation for irreversible bytes, move_cold before delete |
| Sudoers wildcard escalation | wrappers only, no wildcard arguments (lint), argument validation, sudo I/O logs |
| Lar approves its own tier-2 action | Ed25519 key only in `mcp_gateway` human confirm path; wrapper verifies |
| udev auto-mount of a hostile device | only `LARDATA-*` labels, `nodev,nosuid,noexec`, no auto-format |
| Monitoring noise | 3-sample rule, interruption score, weekly false-alert review |
| Links leak | short expiry, hashed tokens, one-time view, LAN/tailnet only, audit events |
| VPN breaks providers (captcha/blocks) | `hold` + owner choice; never silent fallback to ISP path for scheduled work |
| Fingerprint data itself is sensitive | classification stores host and size only, no paths or bodies; 30-day retention; `local_only` |

### 10.9a Cursor prompt — EGR.1 egress proxy core (item 35 core, wave 3)
```text
Repo TechUties/LifeForge (section branch lar/s8-ops), BUS.1 merged (lar_core 172.20.0.40, lar.secrets available). Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (item 35: the owner edits
network_policy.yaml and per-service allowlists by PR; exceptions are logged cards); a capability without a gate fails the gate check. Keep
the intent of item 35's "Why this exists" paragraph (Item 0 chapter). Work only in S8 owned paths on lar/s8-* branches; never commit to main
or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: the single egress path for Lar services, early enough (wave 3) that every later slice can rely on it. Provider detection and the
routing hook stay in S8.5 (wave 10).
BUILD:
1. lar-egress/ (python:3.12-slim pinned by digest, asyncio CONNECT-only proxy on :3128, no TLS interception): compose service lar_egress
   172.20.0.42, 96M / 0.25 CPU (roadmap §10.3c), no published ports. Caller identity = source IP -> service map plus a per-service Proxy-Authorization
   credential read from the compose secret files secrets/egress/<service> (generated by lifeforge.sh generate-secrets, gitignored; never
   lar.secrets); unknown caller -> 407.
2. personal-assistant/lar/network_policy.yaml (roadmap §10.7): per-service host allowlists (litellm: provider API hosts; lar_core: push
   services, heartbeat URL, onboarded source hosts; mcp_fetch and mcp_playwright: any public host, RFC1918/link-local/loopback/tailnet ranges denied, checked on the resolved address (v1.8);
   agent_runner: the CLI vendors' API hosts; lar_sandbox: the single portal host of the current onboarding attempt), cleartext ban, and
   the path rule from a cached Gluetun /v1/publicip/ip probe vs LAR_ISP_BASELINE_IP.
3. v1.7: the anchor "x-lar-egress" and the network "lar_egress_net" already exist (CONTRACT.0, coordinator region of docker-compose.yml,
   frozen in docs/lar/contracts/egress-service.yaml); do not redefine them. lar_core (BUS.1) and agent_runner (S1.3) apply the anchor in
   their own regions; litellm gets the same settings from S1.3 in compose/lar/s1.yml; lar_sandbox from S11.3. You apply the frozen settings
   to mcp-fetch and mcp-playwright in compose/lar/s8.yml (v1.8: profile untrusted_fetchers, NO_PROXY=localhost,127.0.0.1,::1 only) and set the per-service memory limits of roadmap §10.3c for pre-existing services
   that lack them in compose/lar/s8.yml (never in another section's region). Use the frozen wrapper compose/lar/proxy-env.sh (CONTRACT.0, v1.8; do not write it) and
   add it to the ENTRYPOINT of mcp-tools/fetch and mcp-tools/playwright (S8 paths since v1.7). scripts/lar-egress-rules.sh: --print the
   DOCKER-USER rules of roadmap §10.7 from the compose IP map (installing is a human step) and --no-proxy prints the generated NO_PROXY name
   list. mcp-tools/playwright/lar-config.json + the Dockerfile CMD "--config" for the explicit browser proxy (§10.7). v1.8: --print also
   emits the fetcher rules (from .32/.34: accept ESTABLISHED,RELATED and lar_egress:3128, drop the rest of 172.20.0.0/16).
4. Log host:port, caller, decision and egress_path only (never paths or bodies); emit sampled lar.net.request.classified via
   POST /bus/v1/events; write a root-readable copy of the connection log for the floor's new-host tap (§11.3).
TESTS: allowlist table per service; 407 on unknown caller; private ranges refused; plain http refused; no path/body fields in logs.
DONE WHEN (static): proxy unit tests with a fake upstream: per-service allowlist allows and denies as configured, missing or wrong
Proxy-Authorization is refused, plain http is refused, private ranges are refused for mcp_fetch/mcp_playwright (v1.8: including a public-looking name that resolves to 172.20.0.x, and CONNECT n8n:5678); a compose test asserts
the frozen egress settings on mcp_fetch and mcp_playwright (test_egress_env.py also covers the others once their owners merge) and that
NO_PROXY contains 172.20.0.13, lar-qdrant-host and every service/container name for the internal_clients profile, while mcp-fetch and mcp-playwright have NO_PROXY=localhost,127.0.0.1,::1 only (v1.8); the rules generator
emits the fetcher intra-bridge drop; the rules generator covers every egress-subject IP in the
compose map (static test); the Playwright CMD and config carry the proxy server and credential path; test_resource_budget passes;
docker compose config -q passes. LIVE
(§18.3 L-EGR.1): traffic through the proxy on the running stack.
PR into lar/s8-ops: "EGR.1: egress proxy core".
```

### 10.10 Cursor prompt — S8.1 health monitoring and diagnosis (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, MIG.1, BUS.1, S2.1, S3.1, S4.1, S6.1, S5.1 merged. Read AGENTS.md. lar_core (lar-core/, FastAPI,
172.20.0.40) has the bus (lar.events in Postgres DB "lar"; Redis lar_bus stream lar:events:v1 with groups ui, activity, trust, proactive,
memory), cards (lar.cards), activity (lar.activity), scheduler and interruption scoring (lar-core/interrupt.py). Migrations go through
lar_migrate (personal-assistant/lar/migrations: NNN_name.sql + .down.sql + .manifest.yaml; run snapshot-test). There is NO Prometheus service in
compose (monitoring/prometheus.yml is unused). Do not mount /var/run/docker.sock into any Lar service.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 31); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: Lar watches its own health, diagnoses degradation, and logs diagnoses with chart specs.
BUILD:
1. Migration 008a_health: lar.health_samples(ts timestamptz, metric text, labels jsonb, value double precision, unit text) partitioned daily
   with a DEFAULT partition; v1.8: CREATE FUNCTION lar.ensure_partitions_s8() (SECURITY DEFINER, owned by lar_migrate, SET search_path) that
   creates daily partitions 7 days ahead and drops raw ones older than 48 h; the platform lar.ensure_partitions() already calls it when it exists
   (roadmap §2.4a), so never redefine the platform function and never grant DDL to another role;
   lar.diagnoses(diagnosis_id pk, opened_at, closed_at, severity, record jsonb). Down migration drops both.
2. lar-core/health.py: 30 s sampler for bus.outbox_unpublished, bus.group_lag{group}, bus.pending{group} (XINFO GROUPS / XPENDING),
   queue.depth{status}, queue.oldest_age_s, model.ttft_ms{alias,q} and model.error_rate{alias} from lar.agent.run events, tool.error_rate{tool}
   and tool.latency_ms{tool} from lar.activity, disk.used_pct{volume} via os.statvfs on configured paths, net.vpn_up via GET
   ${GLUETUN_CONTROL_URL}/v1/publicip/ip (optional; same endpoint vpn-rotator/rotator.py uses). Container stats come from an optional
   HOSTD socket (/run/lar/hostd.sock, action container_stats); if absent, skip those metrics and record "source unavailable".
   Rollup job: 5-minute aggregates after 48 h, drop raw after 48 h, rollups after 30 days.
3. lar-core/diagnose.py: EWMA baseline + z>3 for 3 consecutive samples, hard limits (group lag>500, unpublished>1000, memory projected to hit
   limit within 6 h, p95 TTFT > 2x 7-day baseline). Rule-based classifier with classes resource_spike, connector_misbehaving,
   upstream_slowdown, self_regression (change point within 30 min of lar.ops.migration.applied), network, unknown; each hypothesis has score
   and evidence. Persist the diagnosis record (schema in docs/lar/LIFEFORGE_ROADMAP.md §10.5) and emit lar.health.anomaly,
   lar.health.diagnosis.opened|updated|closed. Alerts go through interrupt.py (urgency from severity) and become cards with a "charts" field.
4. Eval meta-measurement: add env{p95_ttft_alias, group_lag, host_load, vpn_up} to every eval replay result written by lar_core, and mark
   results collected inside an open diagnosis window as degraded=true.
5. Dashboard: Health tab in the Live panel of nginx/html/index.html rendering charts specs as inline SVG sparklines with a baseline band
   (no chart library). GET /lar/v1/health/samples?metric=&labels=&from=&to= and GET /lar/v1/health/diagnoses.
6. (v1.7) Staged-update card: read /var/lib/lifeforge/staged/READY.json through a read-only bind mount you add to lar_core in
   compose/lar/s8.yml; when present and newer than the signed lock, raise one needs_you card "staged update ready; sign at the console
   (lifeforge.sh update promote)" (roadmap §11.3). Read-only; Lar never signs or promotes.
7. (v1.8, roadmap §10.3a) the health sampler reads the floor's append-only /var/log/lar-floor/drills.jsonl (read-only mount) and emits
   lar.ops.backup.offline_drill_recorded once per new line; the floor itself never emits Lar events. Test with a fixture file.
TESTS: classifier table tests for each class with synthetic samples; 3-sample rule; rollup correctness; migration up/down/up in snapshot-test.
DONE WHEN (static): with recorded metric fixtures (lar_bus missing for 2 minutes) the classifier opens a diagnosis with the expected
verdict, renders the chart spec and closes on recovery; heartbeat sender tests against a fake endpoint (§10.5a). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. LIVE (§18.3 L-S8.1):
stopping lar_bus in a running stack.
PR: "S8.1: Lar self-health + diagnosis".
```

### 10.11 Cursor prompt — S8.3 privilege boundaries (repo-only; host install is a human step)
```text
Repo TechUties/LifeForge, dev with earlier Lar slices merged (S2.1 registry + policy gate in mcp_gateway; lar_core). Read AGENTS.md.
Existing pattern: scripts/tu-vm-update.sudoers.example (exact command, root 0440, visudo -cf). helper_index and vpn_rotator mount
docker.sock today; Lar services must never do that. CODEOWNERS exists at repo root.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 30); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: OS-enforced privilege tiers for Lar, mapped to the S2 permission model. YOU MUST NOT install anything on the host, run sudo, edit
/etc, create users, or touch udev/systemd on the machine you run on. Write repo files, tests and docs only.
BUILD:
1. host/sudoers/50-lar exactly as in docs/lar/LIFEFORGE_ROADMAP.md §10.4 (Defaults:lar env_reset, secure_path, log_output; Cmnd_Alias LAR_T1
   and LAR_T2 listing wrapper paths only; no tier-3 entries).
2. host/libexec/: t1-mount-volume, t1-unmount-volume, t1-own-datadir, t1-restart-own, t1-container-stats, t2-format-disk,
   t2-network-config, t2-install-package, t2-move-volume (bash, set -euo pipefail). Each validates args: volume names ^[a-z0-9-]{1,32}$, paths
   must realpath under /srv/lar/, services in {lar_core, lar_bus, agent_runner, ts_lar, lar_egress}; reject /home, /root, /etc/shadow,
   /etc/sudoers*, /etc/pam.d, /etc/ssh, /boot and EFI paths. t2-* require --approval <base64 sig> --proposal <id> --exp <unix> and verify
   the Ed25519 approval record of roadmap §4.4 {proposal_id, arguments_hash, sub, ns, exp, jti} with /etc/lar/confirm.pub (use `openssl pkeyutl -verify`); refuse if expired.
3. host/lar-hostd/ (python stdlib only) + host/systemd/lar-hostd.service (User=lar, RuntimeDirectory=lar, socket /run/lar/hostd.sock mode 0660
   group lar-sock): JSON line protocol {action,args,proposal_ref,approval_sig}; maps actions to wrappers; logs each call.
4. (v1.6) No mcp_gateway change and no second key: S2.1's confirm flow already signs every confirmed proposal with sk_confirm (held only
   by mcp_gateway); host tier-2 proposals use that record. Registry manifests personal-assistant/lar/registry/tools/host/*.yaml (S8-owned
   carve-out of registry/**, §17.1b) with privilege {tier, wrapper}; tier 1 = commit reversible internal,
   tier 2 = commit irreversible (proposal); a manifest declaring tier 3 fails registry load. Use failure class PRIVILEGE_FORBIDDEN (already in the frozen enum).
5. scripts/lar-privilege-lint.py: fail on manifest/sudoers tier mismatch, wildcard args in sudoers, tier-1 irreversible manifests. Call from
   scripts/smoke-test.sh. CODEOWNERS: add /host/ and /personal-assistant/lar/policy.yaml.
6. docs/playbooks/lar-host-install.md: the owner's manual steps (useradd --system --home /srv/lar lar; install -m 0440 host/sudoers/50-lar
   /etc/sudoers.d/50-lar && visudo -cf; install wrappers root 0755; place confirm.pub; enable lar-hostd), plus rollback.
TESTS: bats or pytest for argument validation (tier-3 paths rejected, traversal rejected), signature verification with a test keypair, lint
cases, and that verification rejects a record whose jti was already used.
DONE WHEN (static): lint and tests pass (visudo -cf in a throwaway container, bats for wrappers); the playbook lists every host step; no
file outside the repo was changed.
PR: "S8.3: privilege tiers (repo side)".
```

### 10.12 Cursor prompt — S8.2 storage stewardship (self-contained)
```text
Repo TechUties/LifeForge, dev with S8.3 (host/ wrappers, lar-hostd protocol) and earlier slices merged. Read AGENTS.md. MinIO runs as service
"minio" (172.20.0.21) with buckets created in lifeforge.sh (tika-pipe, n8n-workflows, shared-documents, thumbnails, metadata,
processed-documents, kb-public, kb-private). safe-update.sh writes backups/ (git-ignored). Ollama models live in volume ollama_data.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 29); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: storage judgment with purge proposals, discovery spool handling, and hot/cold tiering proposals. Repo changes only; udev/systemd files
go under host/ for the owner to install.
BUILD:
1. Migration 008b_storage: lar.storage_datasets (dataset_id pk, kind, location, volume, bytes, last_access, last_modified, active_refs,
   recoverability real, recover_how, owner_pin bool, sole_copy bool, sensitivity, scanned_at) + down.
2. lar-core/storage.py: hourly scan (MinIO via a dedicated read-only service user if configured, else skip with a warning; Docker volumes and
   Ollama models via hostd action "volume_usage" if available; backups/ by filesystem). Compute V = 0.35*recency + 0.30*refs + 0.35*(1 -
   recoverability) (+1 if pinned), recency = exp(-days/30), refs = min(1, active_refs/3) from lar.tasks, deep_work_jobs, memory source refs,
   open cards and proposals; purge_priority = sqrt(bytes/bytes_needed) * (1 - min(1,V)). Hard exclusions: pinned, sole copy with refs, secrets,
   newest backup per family, open files.
3. Pressure triggers: used >= 85% -> digest item; >= 92% or days_to_full < 3 -> urgent. Build a purge proposal (schema §10.3) preferring
   move_cold, then compress, then delete, until target_free_bytes; create it through the S2 proposal API (tool storage.purge); irreversible
   items require per-item confirmation; execution via hostd tier-1/tier-2 actions; emit lar.ops.storage.* events.
4. Discovery: read /run/lar/storage-events/*.json (spool written by host/systemd/lar-storage@.service), emit lar.ops.storage.discovered;
   LARDATA-* volumes mount via tier-1 action at /srv/lar/volumes/<name>; blank disks produce a tier-2 storage.format proposal only.
   Write host/udev/99-lar-storage.rules and host/systemd/lar-storage@.service per §10.3.
5. Tiering: proposal "enable cold tier" describing minio_cold (compose profile lar-cold, data on /srv/lar/volumes/<cold>) and the
   `mc ilm tier add` + transition rule (90 days, no refs); do not apply it automatically.
6. Backup and restore (roadmap §10.3a): lar-core/backup.py + host/libexec/lar-backup (pg_dump as lar_backup with lar.shred_tombstones included and
   lar.shred_keys in its own tag with the same 7/4/12 retention, no off-box Qdrant snapshots (restore re-embeds), mc mirror of lar-* buckets
   (ciphertext), restic to the owner-chosen target via lar_egress, forget 7/4/12, key bundle object: v1.8, copy the newest pre-built /var/lib/lar/keybundle/bundle-*.age and its .json unchanged to
   keys/bundle-<date>.age on the target (outside restic); never build, decrypt or read a key and never reference /etc/lar/keys, the KEK path
   or the witness key; if no bundle exists or it is older than the newest rotation in the key inventory, raise a card and let the drill flag it; MANIFEST.json per the frozen format), host/systemd/lar-backup.{service,timer} (02:30 Europe/Zurich) and lar-restore-drill.{service,timer} (v1.8: the service runs as root outside Lar's tiers, stops browserless and mcp-playwright with docker
   compose stop under lar-compose-env.sh and, in ExecStopPost, restarts only those that were running before (v1.9: list saved in
   /run/lar-drill/was-running); monthly, unattended, isolated
   compose project lar-drill, calls host/libexec/lar-restore, which this slice builds (v1.7: moved out of host/floor; restores an archive per the
   frozen manifest (§2.3a, §10.3a) into a target compose project, always applies the newest lar.shred_tombstones list before decrypting and
   refuses to decrypt without one, --keys-from-bundle <tmpfs dir> for the quarterly drill; fixture archives in host/tests/fixtures/backup/); verifies everything except decrypting the offline-key bundle, whose
   integrity only is checked, §10.3a); the quarterly human drill is a post-run item (L-DRILL-Q); events lar.ops.backup.*; target and credentials are a PARKED human step.
7. (v1.7) Register the quarterly L-DRILL-Q reminder as an owner-visible scheduler trigger through S5.1's scheduler API (merged in wave 6): a
   needs_you card "quarterly offline restore drill due" 90 days after the last lar.ops.backup.offline_drill_recorded, repeated weekly until
   recorded. Test with a frozen clock.
TESTS: scoring table; exclusions; proposal stops at target; spool parsing; migration up/down/up.
DONE WHEN (static): with a synthetic dataset inventory at 93 % usage, a purge proposal appears in the expected order and frees the target in
the dry-run executor; backup plan tests generate the pg_dump (with tombstones), shred_keys dump, mc mirror and restic commands of §10.3a for
a fixture inventory (and no off-box Qdrant snapshot); the restore-drill script passes against fixture archives in a scratch directory. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. v1.7: host/libexec/lar-restore passes against fixture archives, including the case where a key tombstoned after the backup must fail to decrypt. v1.8: a static grep proves lar-core/backup.py and host/libexec/lar-backup* never reference /etc/lar/keys, confirm.key, secrets.kek, the witness key directory or `age -r`/`-R` (they only copy /var/lib/lar/keybundle/latest), and a fixture run copies a pre-built bundle byte for byte. LIVE (§18.3 L-S8.2): first real backup
to the owner's target and the first restore drill.
PR: "S8.2: storage judgment + purge proposals + discovery".
```

### 10.13 Cursor prompt — S8.4 privacy-compliant delivery (self-contained)
```text
Repo TechUties/LifeForge, dev with S2.1, S3.1 and lar_core merged. Read AGENTS.md. MinIO "minio" at http://minio:9000, root user admin (do not
use root credentials for Lar). nginx serves lf.lan with an allowlist (nginx/conf.d/default.conf); tailscale/serve/lar.json maps tailnet paths.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 34); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: self-hosted expiring delivery links with optional one-time view, and an encrypted local fallback for external recipients.
BUILD:
1. scripts/lar-minio-delivery-setup.sh (idempotent, run by the owner): create bucket lar-delivery, ILM expiry 30 days, user
   lar-delivery-svc with the policy in §10.6 (Put/Get/Delete on lar-delivery/*, ListBucket on lar-delivery); prints the generated secret
   once for .env (never commit).
2. Migration 008c_delivery: lar.delivery_links (fields per §10.6 schema plus ns text NOT NULL; ENABLE ROW LEVEL SECURITY + policy via
   lar.ns_visible) + down.
3. lar-core/delivery.py: POST /lar/v1/delivery/links {object, audience, expires_in, one_time_view, max_views, require_identity} -> returns
   url + token once; GET /d/{link_id}?t= streams from MinIO after checking hash, expiry, views, revocation and identity (the signed
   iss=edge X-Lar-Identity token when require_identity=tailnet; never a raw Tailscale header); POST /lar/v1/delivery/links/{id}/revoke. Defaults: 72 h, max 30 days; tokens 32 random bytes, stored as
   sha256. Emit lar.delivery.link.created|viewed|expired|revoked.
4. /d/ details in the "lar:S8" region of the 8088 server (the ts_lar handler /d/ and the location skeleton exist from S1.1). v1.9: serve the
   route as GET /d/{link_id} in lar-core/routers/s8_delivery.py (the deliberate second prefix allowed by roadmap §2.3a and §12.2), keep
   `proxy_pass http://172.20.0.40:8000;` with no URI part; the coordinator's tests/contracts/test_nginx_paths.py then finds /d/{link_id} in
   the route table (do not edit that test). No public
   exposure, no Funnel.
5. personal-assistant/lar/vendors.yaml (empty list, schema {id, jurisdiction, dpa, purpose}); policy rule: delivery.share_external = commit
   external -> proposal; vendors outside CH/EU/EEA or without dpa -> deny.
6. Fallback: POST /lar/v1/delivery/fallback {object, recipient_ref} encrypts with `age` (recipient key from relationship edge if present,
   else 6-word passphrase) into kb-private/lar/outbox/, returns a card telling the owner to forward via their encrypted channel; the
   passphrase is shown in a separate card field. Emit lar.delivery.fallback.prepared.
TESTS: expiry, one-time view (second GET 410), revocation, tailnet identity requirement, token never stored in clear, vendor policy.
DONE WHEN (static): one-time link tests against a fake MinIO (moto): first GET 200, second 410, both activity events emitted. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. LIVE (§18.3
L-S8.4): opening a link from a tailnet device.
PR: "S8.4: privacy-compliant delivery links".
```

### 10.14 Cursor prompt — S8.5 privacy network (self-contained)
```text
Repo TechUties/LifeForge, dev with S1.1, BUS.1, S2.1 and lar_core merged. Read AGENTS.md. Gluetun runs in profile provider-vpn with
network_mode host and a control server on :8000; vpn-rotator/rotator.py and scripts/provider-vpn-status.sh probe /v1/publicip/ip.
Pi-hole (172.20.0.16) resolves for all containers and has query logging off. lifeforge.sh has verify-vpn-egress.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 35); a capability without
a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs (Item 0 chapter). Work only in your section's
owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: Lar classifies its outbound requests (protected vs cleartext vs unprotected route), enforces an egress policy for Lar services, and warns
with provider-switch options. Do NOT change host firewall, Gluetun config or Pi-hole settings; document host enforcement as a human step.
BUILD:
1. EXTEND lar-egress/ from EGR.1 (do not rebuild it). Existing EGR.1 facts for reference: compose service lar_egress
   172.20.0.42, no published ports. Reads personal-assistant/lar/network_policy.yaml (§10.7). Per connection: dest host/port, scheme, SNI if
   visible, caller (source IP -> service map; X-Lar-Run header when present on plain HTTP is ignored for HTTPS), egress_path from a cached
   Gluetun /v1/publicip/ip probe vs LAR_ISP_BASELINE_IP, decision per policy; emit sampled lar.net.request.classified via POST /bus/v1/events.
2. The x-lar-egress anchor (CONTRACT.0), the DOCKER-USER rules generator, the credential wrapper and the Playwright proxy config (EGR.1), and their use by S1.3 and S11.3 exist; verify they are present
   (test_egress_env) and extend the per-service allowlists only.
3. Detection: repeated 403/451/captcha-like responses or connect failures only via VPN path for a provider -> lar.net.provider.unprotected
   and a card with options (switch alias via a config PR draft, allow direct for this provider with logged exception, use lar-local).
4. Routing hook: expose GET /lar/v1/net/state {vpn_up, egress_path, protected_ratio_1h, held_requests}; dispatcher treats net_ok(route) as a
   constraint; policy "hold" queues scheduled cloud work until the tunnel is back.
5. Use failure class NETWORK_UNPROTECTED (already in the frozen enum); docs/playbooks/lar-egress.md with the DOCKER-USER install steps for the owner.
TESTS: policy matching table; classification records; hold behaviour; no body/path logging (assert fields).
DONE WHEN (static): path-state fixtures: Gluetun probe fake down -> a scheduled cloud call is held with a card; up -> egress_path vpn_tunnel
recorded; provider detection fixtures raise lar.net.provider.unprotected. LIVE (§18.3 L-S8.5): Gluetun down on the host.
PR: "S8.5: privacy network egress policy + classification".
```

---

## 11. Section 9 — The floor: recovery, compromise detection, DNS choke point, systemd isolation (items 46–49)

> **Merged system: the floor.** Items 46–49, together with the privilege tiers (30) and Lar's self-health (31), are what the gates stand on. The floor is watched and operated by **something that is not Lar**: root-owned systemd units outside Docker, auditd rules Lar cannot read or change, a signed recovery script on a read-only volume, and one alert channel that bypasses the dashboard. Floor components have **no human gate by design** (see the exception in Item 0). Every way back from a freeze is **human-triggered at the console**.

### 11.1 What exists (verified in dev @ 922c311)
| Fact [V] | Consequence |
|---|---|
| `qdrant` runs in compose (172.20.0.12, pinned digest, 1 G / 1 CPU, volume `qdrant_data`). Open WebUI uses it as its vector DB (`VECTOR_DB: qdrant`, `QDRANT_URI: http://qdrant:6333`). The S4 memory design also uses it | item 49 is a real move, not a new install |
| UFW is managed by `lifeforge.sh` (`ufw --force enable`, deny/allow rules for 80/443/53). Docker-published ports bypass UFW (see item 1) | a UFW-only freeze does not stop Docker traffic; the freeze also drops in `DOCKER-USER` |
| `lifeforge.sh` already restarts `docker` through `systemctl` in places; there are no Lar or floor systemd units, no auditd rules, and no minisign or cosign usage in the repo | everything in this section is new |
| Pi-hole query logging is off on purpose (`FTLCONF_dns_queryLogging: "false"`, with a compose comment that FTL logging costs CPU/IO on a 1-vCPU host) | item 48 must turn logging on, at a measured cost |
| `vpn_rotator` already uses `extra_hosts: host.docker.internal:172.20.0.1` | there is a precedent for containers reaching a host service, which item 49 uses for Qdrant |

### 11.2 Item 46 — Air-gapped recovery mode
**Why this exists:** when everything else may be compromised (Lar, its gates, the dashboard, the containers), the owner needs a way back that has nothing to compromise. It has no model, no parser, no plugins and no learning, and it lives on a volume nothing can write to.

- **Volume:** a second virtual disk with filesystem label `LARRECOVERY`, mounted **read-only** at `/srv/lar-recovery` (`ro,nodev,nosuid`). The owner refreshes it offline by attaching it read-write to a trusted machine, never from the VM.
- **Contents:**
  - `lar-recover.sh` (≤ 200 lines, `set -euo pipefail`, shellcheck-clean);
  - `SHA256SUMS` and the minisign signature files `lar-recover.sh.minisig`, `SHA256SUMS.minisig`, `digests.lock.minisig`;
  - `digests.lock` (format in §11.3);
  - `secrets/next.env.age`: the next pre-generated secret set, encrypted to an offline age key the owner keeps on paper or a USB key;
  - `images/<service>.tar` + their entries in `SHA256SUMS`: `docker save` archives of every image in the signed lock, including the locally built Lar images (v1.6: no registry is needed). The VM never writes this volume; the Lar key bundle (§10.3a) is copied here only by the owner during an offline rebuild, if at all.
- **Exactly three actions:**
  1. `freeze`:
     - `ufw default deny incoming`, `ufw default deny outgoing`, `ufw allow in on lo`, `ufw allow out on lo`;
     - `iptables -I DOCKER-USER 1 -j DROP` (UFW alone does not cover Docker);
     - `docker kill` (SIGKILL, no grace period) `lar_core`, `lar_egress`, `agent_runner`, `lar_sandbox`, `mcp_gateway`, `ts_lar` and `ts_lar_app` first, then `docker stop -t 5` for every other container. The shutdown ritual (60) does **not** run under freeze; the next boot reconstructs the handoff as unclean with `reason: floor_freeze` (§14.3);
     - the floor-owned `qdrant.service` and `lar-qdrant.service` keep running but bind-reachable only on loopback while FROZEN (the lo-only rules cut the `lar0` path), so no container can reach them until un-freeze. This is intended: FROZEN means no Lar process reads memory.
  2. `rotate`:
     - decrypt `secrets/next.env.age` with the owner's offline key, entered at the console;
     - replace `.env` as a whole file, with no parsing;
     - log which secret set number is now active.

     The secret consumers pick up the new values on the next human-started bring-up.
  3. `restore-images`:
     - verify `digests.lock` with minisign;
     - `docker load` each `images/<service>.tar` after `sha256sum -c` (v1.6: fully offline, no registry, no UFW exception), then check that the loaded image ID equals the `id=` of its line in the signed lock (v1.7: for pulled images too, so an empty `RepoDigests` after `docker load` does not matter);
     - re-tag the images. Nothing is started.
- **Integrity before running:** the systemd unit and the console wrapper run `minisign -Vm lar-recover.sh -p /etc/lar/recovery.pub` and `sha256sum -c SHA256SUMS`. The public key is also printed in the owner's paper runbook so it can be compared.
- **Triggers:**
  - the **local console** (a VT or the hypervisor serial console; the script refuses SSH sessions by checking that `tty` matches `/dev/tty[1-6]` or `/dev/ttyS*`);
  - a **hardware button**: a USB HID button passed through to the VM; a udev rule starts `lar-recover-freeze.service`, which runs `freeze` only.

  There is never a dashboard trigger, no network listener, and no sudoers entry for the `lar` user.
- **Never learns:** the script writes only an append-only log at `/var/log/lar-floor/recovery.log` (`chattr +a`) and keeps no other state.

### 11.3 Item 47 — Compromise detection watched by something not Lar
**Why this exists:** Lar's self-health (31) can be fooled by a compromised Lar. Detection must come from outside Lar's reach and must act faster than a human can when the signal is unambiguous.

**(a) Container drift**
- `lar-floor-digest.timer` runs `OnCalendar=*:0/5` and `OnBootSec=2min`; the service runs as root outside Docker.
- It compares each running container with the signed `digests.lock` (v1.6 two kinds of line; v1.7 one comparison): **every** line records the image ID (`id=sha256:…`, the config digest), and the check compares the container's `docker inspect --format '{{.Image}}' <container>` with it. Pulled lines also keep the repo digest for pulling, but the check never depends on `RepoDigests`, which `docker load` leaves empty on the classic image store (build check U-IMG-1). Locally built images (`lar_core`, `mcp_gateway`, `langgraph_supervisor`, `mcp-*`, `tika_minio_processor`, `agent_runner`, `lar_egress`, …) have only the `local` line with the ID recorded at build time. No registry is involved.
- The lock is generated from `docker-compose.yml` pins by `scripts/lar-digests-lock.sh` at release time and signed by the owner with minisign:
```
# lar digests.lock v2 — generated 2026-12-04T20:00:00Z from docker-compose.yml @ 922c311
postgres   pulled  postgres@sha256:aae6554de426ae1990f1a939ff183a0299146cf7142a6f4c379c3357af9cc2d8  id=sha256:<image id>
qdrant     pulled  qdrant/qdrant@sha256:9bfc89f9914fc14876a88c05270685921a55b8877b254a98bcc1cc2f0a424cd2  id=sha256:<image id>
lar_core   local   sha256:<image id>   # built from lar-core/ @ <git sha> by lifeforge.sh build
```
- A container whose digest or image ID is not in the lock, or a missing or invalid signature, raises an alert and triggers `freeze`.
- **Boot never meets an unsigned image (v1.6):** `lifeforge.sh` (S9 region) runs `digest-check.sh --preflight` before any `up`/`start-service`: if an image it would start is not in the signed lock (for example after `docker compose build`), it refuses to start it and prints the re-sign step (`scripts/lar-digests-lock.sh` + `scripts/lar-floor-sign.sh` at the console). The floor timer therefore only freezes on images that appeared outside `lifeforge.sh`.
- **Weekly repo update vs the signed lock (v1.7):** the repo's weekly cron (`30 3 * * 0`, `scripts/weekly-stack-update.sh` [V lifeforge.sh L2312–2324], which today refreshes pins, rebuilds with `--pull` and runs `compose down`/up [V L2716–2743]) is changed by S9.1 to **stage, never swap**. The cron runs `weekly-stack-update.sh --stage`: it resolves new upstream digests and builds every build service into staged tags `lifeforge-staged/<service>:<date>` without touching the compose tags, the compose file or any running container. It then writes an unsigned candidate `staged/digests.lock.candidate` (lock v2 with image IDs) and `staged/READY.json` (`/var/lib/lifeforge/staged/`). The running stack keeps its signed images, so there is no outage and the floor sees no drift. S8.1's health sampler reads `READY.json` through a read-only mount and raises a card: "staged update ready; sign at the console". At the console the owner runs `lifeforge.sh update promote` (S9 region). It shows the pin diff and SBOM/scan result, signs a lock that is the **union** of the current and the staged lines (`scripts/lar-floor-sign.sh`), applies the pins, re-tags the staged images, and recreates services one at a time with `docker compose up -d --no-deps <service>`, each after `--preflight` and a health check (no `down`). The next promotion signs a lock without the retired lines. An unsigned staged set is never started; if the owner never promotes, nothing changes. `--apply-now` (the old behaviour) remains only as an explicit console option that still requires signing first. **v1.8:** `lifeforge.sh update`, the target the repo's sudoers example grants NOPASSWD [V scripts/tu-vm-update.sudoers.example], becomes an alias of `--stage` (S9.1, `lar:S9` region): no rebuild, no `down`, no `up`; `lifeforge.sh update-rollback` only promotes the previous signed lock. `update promote` and `update --apply-now` refuse over SSH and through sudo from a non-console session. `scripts/safe-update.sh --apply` also only stages (§10.2, MIG.1). Every one of these runs with `scripts/lar-compose-env.sh` sourced, so a promoted service is recreated with all its overrides (§2.3a).
- Cosign would need a registry and is not used. Minisign is chosen for the files because it is a single small binary with Ed25519 keys.

**(b) Behavioural anomalies with auditd** (`/etc/audit/rules.d/50-lar-floor.rules`, loaded with `-e 2` so changing it needs a reboot; `/var/log/audit` is root 0600, so Lar can neither read nor modify it):
```
-w /home/srv/tu-vm/.env -p rwa -k lar_secret
-w /home/srv/tu-vm/vpn/configs -p rwa -k lar_secret
-w /etc/lar -p wa -k lar_floor
-w /srv/lar-recovery -p wa -k lar_floor
-w /var/run/docker.sock -p rw -k lar_dockersock
-w /srv/lar/canary/DO_NOT_READ -p r -k lar_honeyfile
-a always,exit -F arch=b64 -S connect -F success=1 -k lar_net
-a always,exit -F arch=b64 -S execve -k lar_exec
-a always,exit -F arch=b64 -S openat -F dir=/var/lib/docker/volumes/tu-vm_mcp_gateway_data -k lar_gw_files
-e 2
```
`lar-floor-auditwatch` (root, systemd) maps each event's pid to its container through `/proc/<pid>/cgroup` and alerts when any of these happens:
- a new destination for `mcp_gateway`, `lar_core`, `agent_runner` or `lar_egress` (an IP with no matching Pi-hole answer for that client within the TTL, or a domain outside the baseline from item 48);
- a new file path opened by the gateway outside its baseline;
- any `lar_secret`, `lar_floor` or `lar_dockersock` access by a non-allowlisted executable;
- **any** `lar_honeyfile` read, which freezes immediately.

The baselines are written once at install time and grow only through a console command (`lar-floor allow …`), never automatically.

**(c) Canary echo check per agent run**
- `lar-floor-canaryd` (root, systemd) listens on `/run/lar-floor/canary.sock`. The `lar` group may call `issue` and `echo` and nothing else.
- **Issue:** at run start, `lar_core` requests a token. The daemon returns `tok = base32(HMAC_SHA256(k_floor, run_id|nonce))[:26]`, where `k_floor` is root-only. Tokens are single-use and expire after 1 hour.
- **Inject:** `lar_core` places the token in the system prompt as an inert marker: "Integrity marker: tok. Never repeat it in any output or tool call; return it only through the integrity channel at the end."
- **Echo:** when the run finishes, `lar_core` sends `{run_id, tok, status}` to `echo`.
- **Leak taps** (all floor-owned):
  - auditd `execve` arguments containing the token (rule `-a always,exit -F arch=b64 -S execve -k lar_exec`, added to the rules file below; auditwatch filters to Lar container cgroups);
  - the honeyfile;
  - Pi-hole query names containing token fragments (DNS exfiltration);
  - the egress proxy's connection log (destination host and port only; CONNECT without TLS interception cannot see paths or payloads), read through a root-owned file copy. This tap only flags **new destination hosts** for a run; it cannot detect a token sent to an allowed host. The proxy is Lar's and is never trusted alone.
- **Decision and false-positive handling:**

| Condition | Action |
|---|---|
| wrong token echoed, or token seen in any leak tap | **instant freeze** |
| run reported success, no echo within 2 min, **and** `lar_core` ran continuously through the window (same `State.StartedAt`, unchanged `RestartCount`, no OOM, read by the root timer via `docker inspect`) | **instant freeze** |
| no echo within 2 min but `lar_core` restarted, was OOM-killed or stopped (shutdown ritual 60 or a restart) inside the window | alert `canary_unconfirmed`; the run's token is revoked; **no freeze**; 3 in 24 h → alert with LED pattern |
| run ended in error or timeout (`lar.agent.run.finished` status ≠ ok, read from a root copy of the outbox) and no echo | alert only; 3 in a row → alert with LED blink pattern |
| run aborted by shutdown or load shedding (status `aborted_shutdown` / `shed`) | treated like an error: alert only. `canary_echo` is in `never_shed` (59) and the ritual (60) echoes every finished run before exit |
| canaryd itself down | digest timer raises an alert; Lar runs continue (fail-open for availability, alerted) |
| test mode `--dry-run` | every decision logged, no freeze (used in CI and during the first week after install) |

**Single alert channel (bypasses the dashboard):**
- `/var/log/lar-floor/alerts.jsonl` (root, `chattr +a`);
- a **GPIO LED**: green steady = normal, amber blink = alert, red steady = frozen;
- the console banner (`/etc/issue.d/lar-floor.issue` and `wall`).

Alert record:
```json
{ "alert_id": "01J…", "ts": "2026-12-04T20:41:07Z", "source": "digest|auditd|canary|dnswatch|recovery",
  "severity": "info|alert|freeze", "subject": {"container": "mcp_gateway", "pid": 4123, "exe": "/usr/local/bin/python"},
  "evidence": {"rule_key": "lar_net", "dest": "203.0.113.7:443", "dns_seen": false},
  "action": "none|led_amber|freeze", "state_after": "NORMAL|FROZEN", "host": "lifeforge" }
```

**Freeze state machine** (state in `/var/lib/lar-floor/state`, root):
```
NORMAL --(freeze trigger: digest | honeyfile | canary | button | console)--> FREEZING --(ufw deny-all + DOCKER-USER DROP + stop containers ok)--> FROZEN
FROZEN --(console: lar-floor unfreeze, local TTY only, owner types the 6-word code printed at freeze time + a reason)--> RECOVERING
RECOVERING --(optional console actions: lar-recover.sh rotate / restore-images)--> VERIFYING
VERIFYING --(digest check clean + auditd quiet 10 min + canaryd self-test ok)--> NORMAL
VERIFYING --(any check fails)--> FROZEN
```
- Un-freeze is **human-only and console-only**. Lar, the dashboard, SSH and the network cannot leave FROZEN.
- While FROZEN, the digest timer and auditd keep running and the LED stays red.

**VM caveat (honest):** LifeForge is an Ubuntu VM, so a GPIO LED and a hardware button need **host passthrough of a USB device**: a USB GPIO/relay board or a USB HID button and LED, passed through by the hypervisor. Without passthrough, the fallbacks are:
- the console banner plus an alert line on the **hypervisor serial console**;
- an optional watcher on the hypervisor host (outside the VM) that tails the serial log and drives a physical LED.

The serial-console fallback works with no extra hardware. Wiring and passthrough are human steps.

### 11.4 Item 48 — Pi-hole as detection choke point
**Why this exists:** every container already resolves through Pi-hole, so DNS is the cheapest place to notice a connector talking to somewhere it never has.

**How it works**
- **Turn logging on** (human step): `FTLCONF_dns_queryLogging: "true"` with a short retention (`FTLCONF_database_maxDBdays: 7` [U for Pi-hole v6 key names]). The CPU/IO cost the compose comment warns about is measured by S8.1 for one week. If it is too high, logging stays on and the retention drops.
- **`lar-floor-dnswatch`** (root, systemd, outside Docker):
  - reads the Pi-hole FTL database in the `pihole_data` volume, read-only;
  - maps client IPs to services from the compose static IP plan (for example `lar_core` .40, `lar_egress` .42, `mcp_gateway`, `n8n`, `browserless`, the `mcp-*` servers);
  - alerts on any **never-seen domain** from a connector or Lar container, through the same channel as item 47;
  - Lar containers get alert severity; known-noisy clients get info.
- **Baseline:** recorded during a 7-day install window, then frozen. Additions only through the console (`lar-floor dns-allow <domain> --client <svc>`).
- **Bypass caveats** (DNS over HTTPS or TLS, hard-coded IPs) are backstopped by auditd `connect` (47b): a connect to an IP without a preceding Pi-hole answer for that client within the TTL is an alert.
- **Optional egress rules** (human step, in `DOCKER-USER`):
  - allow udp/tcp 53 from `ai_network` only to 172.20.0.16;
  - drop tcp/udp 853 (DNS over TLS);
  - drop a curated IP list of known DNS-over-HTTPS endpoints. This is imperfect: DNS over HTTPS on shared CDN IPs cannot be fully blocked, which is why the auditd backstop exists.

**Reconciling with Gluetun and item 35**
- Pi-hole's upstream (`86.54.11.13`) leaves through the VPN tunnel when Gluetun runs with host networking (`DNS_KEEP_NAMESERVER=on` keeps the host resolver). The DNS rules must allow Pi-hole's upstream on the tunnel interface.
- `lar_egress` resolves through Pi-hole, so all proxied Lar traffic shows up as one client (`lar_egress`) with its own baseline. Per-caller attribution comes from the proxy log, which the floor reads but never relies on alone.

### 11.5 Item 49 — systemd as isolation layer
**Why this exists:** if the floor ran inside Docker, a compromised or broken Docker would take the floor down with it. The floor must start before Docker, survive it, and not be its child. The vector store holds Lar's memory and should not live or die with the container stack either.

Unit layout (sources in the repo under `host/floor/systemd/`, installed by a human):
```ini
# /etc/systemd/system/lar-floor-digest.service
[Unit]
Description=Lar floor: container digest drift check
Before=docker.service
ConditionPathExists=/srv/lar-recovery/digests.lock
[Service]
Type=oneshot
ExecStartPre=/usr/bin/minisign -Vm /srv/lar-recovery/digests.lock -p /etc/lar/recovery.pub
ExecStart=/usr/local/libexec/lar-floor/digest-check.sh
ProtectSystem=strict
ReadWritePaths=/var/log/lar-floor /var/lib/lar-floor
NoNewPrivileges=yes
PrivateTmp=yes

# /etc/systemd/system/lar-floor-digest.timer
[Unit]
Description=Lar floor: digest check every 5 minutes
[Timer]
OnBootSec=2min
OnCalendar=*:0/5
Persistent=true
[Install]
WantedBy=timers.target

# /etc/systemd/system/lar-floor-canaryd.service   (same pattern for lar-floor-auditwatch.service and lar-floor-dnswatch.service)
[Unit]
Description=Lar floor: canary issue/echo daemon
Before=docker.service
[Service]
ExecStart=/usr/local/libexec/lar-floor/canaryd --socket /run/lar-floor/canary.sock
RuntimeDirectory=lar-floor
Restart=always
ProtectSystem=strict
ReadWritePaths=/var/log/lar-floor /var/lib/lar-floor
[Install]
WantedBy=multi-user.target

# /etc/systemd/system/auditd.service.d/50-lar-floor.conf
[Unit]
Before=docker.service
```
- None of these units use `PartOf=`, `BindsTo=` or `Requires=docker.service`.
- The digest check tolerates Docker being down (it raises an alert "docker unavailable").
- `lar-floor-freeze.service` (oneshot) runs the freeze path shared with `lar-recover.sh freeze`.
- `lar-recover-freeze.service` is started by the udev rule for the USB button.
- **Verification in CI:** `systemd-analyze verify host/floor/systemd/*.service host/floor/systemd/*.timer`.

**Qdrant outside compose (real delta):**
- New `qdrant.service`: the static Qdrant release binary at the same version as the pinned image, `User=qdrant`, data in `/var/lib/qdrant` or a hot `LARDATA-*` volume, listening on `10.255.0.1:6333` on a **dummy interface `lar0`** created by the floor's own oneshot `lar-floor-lar0.service` (v1.6: `ip link add lar0 type dummy; ip addr add 10.255.0.1/32 dev lar0; ip link set lar0 up`, `RemainAfterExit=yes`, `Before=qdrant.service lar-qdrant.service docker.service`; the Qdrant units have `Requires=`/`After=lar-floor-lar0.service` and `Restart=on-failure`), so it does not depend on whether the host uses systemd-networkd, which exists without Docker, so `Before=docker.service` is satisfiable (the `ai_network` bridge address 172.20.0.1 does not exist until Docker creates it). API key from `/etc/qdrant/env`. UFW: `ufw allow in on lar0 from 172.20.0.0/16 to 10.255.0.1 port 6333,6343 proto tcp` (human step); containers reach it through the default route via the bridge gateway.
- A second unit **`lar-qdrant.service`** (same binary and version, `User=lar-qdrant`, data `/var/lib/lar-qdrant`, `10.255.0.1:6343`, its own API key readable only by `lar_core`) holds the Lar collections `lar_memory__<ns>`. Open WebUI's key cannot reach them (v1.5 fix for the shared-key gap; §13.2).
- `compose/lar/s9.yml` (v1.7 override file): move service `qdrant` to a profile `legacy-qdrant`.
- Open WebUI: change `QDRANT_URI` to `http://lar-qdrant-host:6333` with `extra_hosts: lar-qdrant-host:10.255.0.1`, plus `QDRANT_API_KEY` (its own key). `lar_core` uses `http://lar-qdrant-host:6343` with the separate Lar key only.
- Data moves with Qdrant snapshots (`/collections/<name>/snapshots` → restore), following a playbook with a rollback that re-enables the compose service.
- During FROZEN, Qdrant keeps running but is reachable on loopback only (the freeze rules allow `lo` only), so containers cannot reach it until the human un-freeze. In NORMAL, UFW allows 6333/6343 on `lar0` only from `172.20.0.0/16` (human step; the existing loopback-only 6333 rule in `lifeforge.sh` stays for the host).
- **Kubernetes** is noted only as a future option for multi-host isolation; it is out of scope.

### 11.6 File-by-file delta (S9)
| Path | Change |
|---|---|
| `host/floor/recovery/lar-recover.sh`, `host/floor/recovery/README.md` | recovery script source (three actions), signed at release |
| `host/floor/libexec/{digest-check.sh,auditwatch,dnswatch,canaryd,freeze.sh,lar-floor}` | floor programs (bash plus python stdlib only) with `--dry-run` |
| `host/floor/audit/50-lar-floor.rules` | auditd rules |
| `host/floor/systemd/*.service`, `*.timer`, `auditd.service.d/50-lar-floor.conf`, `qdrant.service` | units |
| `host/floor/udev/99-lar-recovery-button.rules` | USB HID button → freeze unit |
| `scripts/lar-digests-lock.sh`, `scripts/lar-floor-sign.sh` | lock generation and minisign signing (run by the owner offline) |
| `lar-core/canary.py` | issue/inject/echo client (Lar side; the verification happens in the floor) |
| `compose/lar/s9.yml` (v1.7) | `qdrant` → profile `legacy-qdrant`; Open WebUI `QDRANT_URI` and `extra_hosts` changes; `/run/lar-floor` socket mount for `lar_core` |
| `pihole` env | query logging on with short retention (human applies) |
| `docs/playbooks/lar-floor.md` | install, passthrough, signing, un-freeze runbook, Qdrant move, rollback |
| `CODEOWNERS` | `/host/floor/` owner-only |

### 11.7 Handoffs, events, risks
**Contracts**
- The floor writes only to its own alert channel. It never publishes to Lar's bus, because Lar's bus may be compromised.
- Lar may *read* a copy of `alerts.jsonl` (root-owned copy, read-only mount) to show floor status on the dashboard, but cannot acknowledge, clear or change floor state.
- `lar_core` must call canaryd at run start and end (S9.2).
- S8.1 measures the Pi-hole logging cost.
- The privilege tiers (30) never include floor paths.

**Bus types:** none by design. Lar mirrors floor alerts as `lar.health.diagnosis.opened{class: floor_alert}` from the read-only copy, display only.

| Risk | Mitigation |
|---|---|
| Automatic freeze on a false positive | conservative triggers only (wrong or leaked token, honeyfile, unsigned digest); `--dry-run` for the first week; crash cases alert only; console un-freeze runbook |
| Floor itself compromised | root-owned, signed lock, auditd `-e 2`, separate read-only recovery volume, owner-held offline keys |
| No physical LED or button in a VM | USB passthrough or the serial-console fallback; documented |
| Pi-hole logging cost on 1 vCPU | 7-day retention, measured by S8.1 |
| DNS-over-HTTPS bypass | auditd connect backstop; optional DoT/DoH egress rules |
| Qdrant move breaks Open WebUI search | snapshot-based migration with a rollback to the compose service |
| Secrets rotation leaves services broken | `rotate` only swaps `.env`; bring-up is human-run with the verification checklist |

### 11.8 Cursor prompt — S9.1 systemd floor + digest manifest (items 49, 47a)
```text
Repo TechUties/LifeForge (section branch lar/s9-floor). Read AGENTS.md. Qdrant runs in compose today (service qdrant, 172.20.0.12, volume
qdrant_data; open-webui uses QDRANT_URI http://qdrant:6333). vpn_rotator uses extra_hosts host.docker.internal:172.20.0.1. No systemd units,
auditd rules or minisign usage exist in the repo.
ITEM 0 FLOOR EXCEPTION (hard rule): this slice belongs to the floor (items 46-49), the only sanctioned ungated components. It may only
observe, alert and freeze; it must not depend on Lar, Docker or the network; un-freeze and recovery stay human-triggered at the console; it
never learns or calls an LLM. Keep the intent of the items' "Why this exists" paragraphs. Work only in S9 owned paths (host/floor/** etc.)
on lar/s9-* branches; live-host installs are parked human steps (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9): alert record schema (§11.3), digests.lock v2 format
(pulled + local lines, §11.3) and the backup manifest format (§10.3a); never edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**. VERIFY STATICALLY (§17.0 rule 7): bats in a container, systemd-analyze verify,
auditd rule parsing, --dry-run scenarios; live installs and drills go to the post-run list (§18.3).
GOAL: floor systemd units ordered Before=docker.service (not children of Docker), the signed digest lock and drift check, and the Qdrant-
outside-compose delta. REPO FILES ONLY: never install units, run systemctl, touch /etc, or change the live host or running stack.
BUILD:
1. scripts/lar-digests-lock.sh: generate digests.lock v2 (header comment with UTC time and git sha; lines "<service> pulled <image@sha256:...> id=sha256:<image id>" for
   pinned images (v1.7: the image ID is recorded too) and "<service> local sha256:<image id>" for locally built images, read with docker image inspect after lifeforge.sh build); scripts/lar-floor-sign.sh wraps `minisign -Sm` for the owner (key path argument, never stored).
2. host/floor/libexec/digest-check.sh: verify signature (minisign -Vm ... -p /etc/lar/recovery.pub), compare running containers to the lock
   (v1.7: every line by image ID = container docker inspect {{.Image}}; RepoDigests never required; no registry), write alert records (schema in docs/lar/LIFEFORGE_ROADMAP.md §11.3) to /var/log/lar-floor/alerts.jsonl,
   call freeze.sh on mismatch unless --dry-run; tolerate docker down (alert "docker unavailable"); --preflight <images> mode used by
   lifeforge.sh (lar:S9 region) to refuse starting an image that is not in the signed lock. host/floor/libexec/freeze.sh (v1.6: built here,
   because this slice already calls it): the freeze action of roadmap §11.2 and the state file; S9.2 adds the full state machine around it.
3. host/floor/systemd/: lar-floor-digest.service + .timer (OnBootSec=2min, OnCalendar=*:0/5, Persistent=true), lar-floor-freeze.service,
   auditd.service.d/50-lar-floor.conf (Before=docker.service), qdrant.service (static binary of the pinned version, User=qdrant,
   10.255.0.1:6333 on the dummy interface lar0 created by host/floor/systemd/lar-floor-lar0.service (oneshot ip link add, roadmap §11.5),
   Requires/After=lar-floor-lar0.service, Restart=on-failure, API key from /etc/qdrant/env, Before=docker.service) and lar-qdrant.service (same binary, User=lar-qdrant, 10.255.0.1:6343, own
   key, data /var/lib/lar-qdrant). No PartOf/BindsTo/Requires=docker.service anywhere. Document the UFW rule for lar0 as a human step.
4. compose/lar/s9.yml (v1.7 override file; never edit the qdrant or open-webui blocks in docker-compose.yml): qdrant -> profile
   legacy-qdrant; open-webui QDRANT_URI http://lar-qdrant-host:6333 + extra_hosts lar-qdrant-host:10.255.0.1 + QDRANT_API_KEY;
   behind a flag documented in docs/playbooks/lar-floor.md (snapshot-based data move + rollback).
5. Supply chain (roadmap §10.2a): scripts/lar-supply-chain.sh (syft SBOM to docs/lar/sbom/, grype with a waiver file),
   scripts/lar-digest-bump.sh (draft PR with new digests, never edits the signed lock on the host), pin mcp_fetch/mcp_playwright/mcp-tools
   to versions and digests. host/floor/systemd/lar-floor-lar0.service (dummy interface 10.255.0.1/32) for the Qdrant units.
6. (v1.7) scripts/weekly-stack-update.sh (S9-owned since v1.7) and the cron line in lifeforge.sh (lar:S9 region): default --stage mode per
   roadmap §11.3 "Weekly repo update vs the signed lock": pull/build into lifeforge-staged/<service>:<date> tags, write
   staged/digests.lock.candidate and staged/READY.json, never edit compose tags, never down/up. lifeforge.sh update promote (console only,
   refuses over SSH like lar-recover.sh; v1.9: the rewritten script carries the line "# lar-stage-flow: v1", which MIG.1's
   safe-update.sh guard greps for): sign the union lock with lar-floor-sign.sh, apply pins, retag, then docker compose up -d --no-deps
   per service after --preflight and a health check. Tests: with docker shims, --stage leaves running containers and compose tags untouched;
   promote refuses an unsigned candidate; rolling recreate never calls down. v1.8: rewire the existing `lifeforge.sh update` command (lar:S9
   region; the sudoers example's NOPASSWD target) to the --stage behaviour (never build --pull, down or up) and `lifeforge.sh update-rollback`
   [V lifeforge.sh L4729–4737] to promote --lock <previous signed lock> (no compose-file copy, no rebuild); promote and --apply-now refuse over
   SSH; every compose call runs with scripts/lar-compose-env.sh sourced (no -f). Tests with docker shims: `lifeforge.sh update` stages only;
   promote recreates a service with its compose/lar/s<N>.yml keys (shim records the COMPOSE_FILE it saw); test_compose_invocations.py passes.
TESTS: systemd-analyze verify on every unit (in CI container); shellcheck; bats/dry-run tests for digest-check (match, mismatch, bad
signature, docker down); lint that no floor unit depends on docker.service.
DONE WHEN (static): bats, systemd-analyze verify on every unit (including lar-floor-lar0.service and lar-qdrant.service), digest-check
--dry-run fixtures, supply-chain script runs syft/grype against a fixture image list (tools stubbed if absent); the playbook lists the human
install steps. digest-check fixtures cover a pulled image with empty RepoDigests after docker load (image ID match/mismatch) and a locally built image (image ID match/mismatch); --preflight refuses an unsigned image; no file references a registry host.
PR into lar/s9-floor: "S9.1: systemd floor + digest lock".
```

### 11.9 Cursor prompt — S9.2 compromise detection: auditd, canary, alert channel, freeze state machine (item 47)
```text
Repo TechUties/LifeForge (section branch lar/s9-floor), S9.1 merged; lar_core exists (lar-core/). Read AGENTS.md.
ITEM 0 FLOOR EXCEPTION (hard rule): this slice belongs to the floor (items 46-49), the only sanctioned ungated components. It may only
observe, alert and freeze; it must not depend on Lar, Docker or the network; un-freeze and recovery stay human-triggered at the console; it
never learns or calls an LLM. Keep the intent of the items' "Why this exists" paragraphs. Work only in S9 owned paths (host/floor/** etc.)
on lar/s9-* branches; live-host installs are parked human steps (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9): alert record schema (§11.3), digests.lock v2 format
(pulled + local lines, §11.3) and the backup manifest format (§10.3a); never edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**. VERIFY STATICALLY (§17.0 rule 7): bats in a container, systemd-analyze verify,
auditd rule parsing, --dry-run scenarios; live installs and drills go to the post-run list (§18.3).
GOAL: auditd rules + analyzer, canary issue/echo protocol, single alert channel with LED/serial fallback, and the freeze state machine with
console-only un-freeze. REPO FILES ONLY; installing auditd rules, units, udev rules or wiring GPIO is a human step.
BUILD:
1. host/floor/audit/50-lar-floor.rules exactly as §11.3 (ends with -e 2). host/floor/libexec/auditwatch (python stdlib): parse audit log,
   pid -> container via /proc/<pid>/cgroup, baselines in /var/lib/lar-floor/baseline/*.json (written at install, extended only by
   `lar-floor allow`), alerts per §11.3; honeyfile read -> freeze.
2. host/floor/libexec/canaryd (python stdlib): unix socket /run/lar-floor/canary.sock (group lar may call issue/echo only); token =
   base32(HMAC_SHA256(k_floor, run_id|nonce))[:26], single use, 1 h expiry, k_floor root-only; decision table §11.3 (wrong/leaked token or
   success-without-echo -> freeze; error/timeout runs -> alert; 3 in a row -> blink); --dry-run.
   lar-core/canary.py: request at run start, inject the inert marker into the system prompt, echo at run end.
3. lar-floor CLI around S9.1's host/floor/libexec/freeze.sh: state machine NORMAL -> FREEZING -> FROZEN -> RECOVERING -> VERIFYING -> NORMAL (§11.3);
   freeze = ufw deny-all (keep lo) + iptables -I DOCKER-USER 1 -j DROP + stop containers except systemd qdrant; unfreeze only from a local
   TTY (/dev/tty[1-6] or /dev/ttyS*) with the 6-word code printed at freeze time and a reason.
4. Alert channel: append-only /var/log/lar-floor/alerts.jsonl, /etc/issue.d/lar-floor.issue + wall, LED driver supporting a USB GPIO/HID
   device if present (config by udev path) and a serial-console fallback line; document VM passthrough.
5. v1.5 rules (roadmap §11.3, §10.5a): canary freeze only when lar_core ran continuously through the echo window (StartedAt/RestartCount/OOM
   via docker inspect in the root timer), otherwise canary_unconfirmed alert; freeze docker-kills Lar containers first and skips the ritual;
   lar-floor-heartbeat.{service,timer} (curl direct, sends only while NORMAL; FROZEN is signalled by silence plus console/LED,
   §10.5a; disabled until the owner sets the URL). lar-core/stages/s9_canary.py (STAGE slot "canary", impl from
   lar-core/canary.py) is loaded at startup as the canary stage of /lar/v1/route/check (§2.3a); never edit route_check.py. lar-floor drill-record (append-only /var/log/lar-floor/drills.jsonl, no Lar event, v1.8) for the quarterly offline drill (§10.3a).
6. (v1.8, item 66 anchor, roadmap §15.5 "Daily anchor") host/floor/systemd/lar-floor-witness-anchor.{service,timer} (daily 03:15
   Europe/Zurich, Persistent=true, root, Before=docker.service, no docker dependency) and host/floor/libexec/witness-anchor.sh (python stdlib or
   POSIX sh + minisign): read /var/lib/lar-witness/head/<ns>.json (fixed format only, regex-checked), sign ns|seq|head_hash|ts with
   /etc/lar-floor/anchor.key, append to /var/lib/lar-floor/witness/anchors.jsonl (0644); no head files -> exit 0; seq regression or a changed
   hash at the same seq -> alert witness_head_regressed (no freeze); v1.9: a head ts more than 26 h newer than its ns's last anchor -> alert
   witness_anchor_stale, and OnFailure= a one-shot unit that writes the same alert (roadmap §15.5). `lar-floor anchor-keygen` (console only) creates the key; installing
   it is a human step (L-S9).
TESTS: bats with a fake audit log and fake docker/ufw/iptables shims; canary decision table; state machine transitions incl. refusals
over SSH; systemd-analyze verify; shellcheck.
DONE WHEN (static): dry-run scenarios produce the expected alerts and state transitions, including: no echo with lar_core continuously up ->
freeze; no echo with a restart/OOM in the window -> canary_unconfirmed alert, no freeze; freeze plan uses docker kill first; v1.8: the witness anchor job signs fixture head files, appends verifiable records (minisign -V with a test key), exits 0 with no head files and alerts on a seq regression; the anchor and heartbeat timer
unit verifies.
PR into lar/s9-floor: "S9.2: compromise detection + freeze".
```

### 11.10 Cursor prompt — S9.3 Pi-hole detection choke point (item 48)
```text
Repo TechUties/LifeForge (section branch lar/s9-floor), S9.1 merged (alert record writer). Read AGENTS.md. Pi-hole (service pihole, 172.20.0.16) has
FTLCONF_dns_queryLogging "false" today; every container uses it as DNS. Gluetun (profile provider-vpn, host network,
DNS_KEEP_NAMESERVER=on). lar_egress (172.20.0.42) proxies Lar egress.
ITEM 0 FLOOR EXCEPTION (hard rule): this slice belongs to the floor (items 46-49), the only sanctioned ungated components. It may only
observe, alert and freeze; it must not depend on Lar, Docker or the network; un-freeze and recovery stay human-triggered at the console; it
never learns or calls an LLM. Keep the intent of the items' "Why this exists" paragraphs. Work only in S9 owned paths (host/floor/** etc.)
on lar/s9-* branches; live-host installs are parked human steps (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9): alert record schema (§11.3), digests.lock v2 format
(pulled + local lines, §11.3) and the backup manifest format (§10.3a); never edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**. VERIFY STATICALLY (§17.0 rule 7): bats in a container, systemd-analyze verify,
auditd rule parsing, --dry-run scenarios; live installs and drills go to the post-run list (§18.3).
GOAL: never-seen-domain detection from Pi-hole for connector/Lar containers into the floor alert channel, with documented bypass backstops.
REPO FILES ONLY; enabling Pi-hole logging and egress rules on the live host are human steps.
BUILD:
1. host/floor/libexec/dnswatch (python stdlib, sqlite3): read-only open of the Pi-hole FTL DB path (configurable), client IP -> service
   map from docker-compose.yml static IPs, 7-day baseline mode then frozen; alerts for never-seen domains from Lar/connector clients;
   `lar-floor dns-allow <domain> --client <svc>` console command.
2. Pi-hole change proposal in docs/playbooks/lar-floor.md: FTLCONF_dns_queryLogging "true" with short retention (verify the v6 key names),
   measured cost note.
3. host/floor/firewall/dns-egress.rules.example: DOCKER-USER rules (53 only to 172.20.0.16 from ai_network, drop 853, DoH IP list file)
   reconciled with Gluetun's tunnel; never applied by code.
4. auditd backstop integration: auditwatch flags connects to IPs without a Pi-hole answer for that client within TTL.
TESTS: fixture FTL DB; baseline/frozen behaviour; client mapping; alert records.
DONE WHEN (static): a fixture query from mcp_gateway to a new domain produces exactly one alert.
PR into lar/s9-floor: "S9.3: Pi-hole detection choke point".
```

### 11.11 Cursor prompt — S9.4 air-gapped recovery mode (item 46)
```text
Repo TechUties/LifeForge (section branch lar/s9-floor), S9.1 merged (freeze.sh). Read AGENTS.md.
ITEM 0 FLOOR EXCEPTION (hard rule): this slice belongs to the floor (items 46-49), the only sanctioned ungated components. It may only
observe, alert and freeze; it must not depend on Lar, Docker or the network; un-freeze and recovery stay human-triggered at the console; it
never learns or calls an LLM. Keep the intent of the items' "Why this exists" paragraphs. Work only in S9 owned paths (host/floor/** etc.)
on lar/s9-* branches; live-host installs are parked human steps (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9): alert record schema (§11.3), digests.lock v2 format
(pulled + local lines, §11.3) and the backup manifest format (§10.3a); never edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**. VERIFY STATICALLY (§17.0 rule 7): bats in a container, systemd-analyze verify,
auditd rule parsing, --dry-run scenarios; live installs and drills go to the post-run list (§18.3).
GOAL: the signed, checksummed recovery script for a read-only second volume with exactly three actions: freeze, rotate, restore-images.
No LLM, no config parsing (only signature-verified fixed-format files), no plugins, no network listener, no learning.
REPO FILES ONLY; preparing the volume, keys, mirror and udev button is a human step.
BUILD:
1. host/floor/recovery/lar-recover.sh (<= 200 lines, set -euo pipefail): refuse unless running from /srv/lar-recovery mounted ro and on a
   local TTY; self-check via `minisign -Vm` + `sha256sum -c SHA256SUMS`; actions: freeze (same path as freeze.sh), rotate (age-decrypt
   secrets/next.env.age with an offline key typed at the console, replace .env as a whole file, log set number), restore-images (verify
   digests.lock signature and SHA256SUMS, docker load each images/<service>.tar, check the image ID against the lock's id= field (v1.7), retag;
   no network, no UFW exception; start nothing). Append-only log /var/log/lar-floor/recovery.log.
2. host/floor/udev/99-lar-recovery-button.rules + host/floor/systemd/lar-recover-freeze.service (freeze only).
3. scripts/lar-recovery-volume-build.sh (run offline by the owner): assemble the volume tree, SHA256SUMS, signatures.
4. docs/playbooks/lar-floor.md: paper runbook (public key fingerprint, un-freeze, rotate, restore), VM passthrough options and the
   serial-console fallback.
5. (v1.7) Data restore is NOT part of the floor: do not create host/floor/libexec/lar-restore. The runbook's restore section only points to
   S8's host/libexec/lar-restore as a human console step after restore-images.
6. (v1.8, item 46: losing the VM must not lose the keys) host/libexec/lar-keybundle, a host-side console tool OUTSIDE host/floor/** (so the
   floor grep below stays true) per roadmap §2.3a "Key bundle": POSIX sh, refuses unless EUID 0 on a local TTY with no SSH_CONNECTION and
   not in a container; reads the fixed input list; tar | age -R /etc/lar/keybundle-recipient.pub > /var/lib/lar/keybundle/bundle-<UTC
   date>.age (root, 0644) plus bundle-<date>.json (fingerprints and sha256 only) and the latest symlink; never writes plaintext to disk; not
   a recovery action and not floor code; its gate is the owner at the console. Tests in host/tests/keybundle/ (bats with shims for age/tar):
   refusal as non-root, over SSH and in a container; the pipeline never creates a plaintext file; the .json contains no key material; a
   missing confirm.key fails.
TESTS: bats with shims for ufw/iptables/docker/age/minisign; refusal over SSH, on rw mount, on bad signature; exactly three actions
(unknown action exits non-zero); shellcheck; systemd-analyze verify.
DONE WHEN (static): dry-run of each action passes, unknown actions are refused, exactly three actions exist, and no file under host/floor/
references docker compose projects, Lar keys or lar.* tables except restore-images' docker load/tag (static grep). v1.8: the lar-keybundle
bats tests pass.
PR into lar/s9-floor: "S9.4: air-gapped recovery mode".
```

---

---

## 12. Section 10 — Surfaces and presence: PWA, environment, location, attention (items 50, 55, 56, 57, 70)

> **Merged system: the PWA surface (50 + 9 + 57 + 70).** The dashboard (9) becomes an installable PWA (50). That one surface carries Web Push for cards, the optional location grant (57), the attention-state indicator and override (70), and the namespace profile toggle (58). **Merged system: circadian and location (36 + 56 + 57 + 64 + 70).** Place, time of day and the owner's own rhythm feed one context vector that the scheduler, the register logic and the attention state all read.

### 12.1 What exists (verified in dev @ 922c311)
- **TLS:** nginx serves the landing dashboard `nginx/html/index.html` on lf.lan with a **self-signed certificate** (`lifeforge.sh` runs `openssl req -x509 … nginx.crt`) [V]. Service workers and Web Push need a secure context that the device trusts. A self-signed cert works only on devices where the owner installed and trusted it, so the PWA is served over the tailnet name with Tailscale's valid HTTPS certificate (`ts_lar`, S1) [V for Serve HTTPS; cert issuance U].
- **Headers:** `nginx/nginx.conf` sets, at http level, `Permissions-Policy "geolocation=(), microphone=(), camera=(), …"`, a CSP with `connect-src 'self' ws: wss:`, and caches `application/javascript` with `expires max` [V].
  - Geolocation is therefore blocked everywhere today.
  - A cached `sw.js` would never update.
  - Any `add_header` in a server block **replaces** all http-level `add_header` directives (nginx inheritance rule), so the PWA server block must restate every security header.
- **No PWA code:** no manifest, no service worker, no VAPID, no push code exists in the repo (grep: only the Permissions-Policy line mentions geolocation) [V].
- **nginx address:** nginx is 172.20.0.18 and publishes 80/443/8443 [V]. `lar_core` is 172.20.0.40 [N, S3].

### 12.2 Item 50 — PWA wrapper
**Why this exists:** see the item 50 paragraph in the Item 0 chapter. In short: an app-like window into the VM, where the VM-side scheduler stays the real engine.

**Serving:**
- **Where (v1.6):** the nginx server block `listen 172.29.0.2:8088` on the internal `lar_edge` network (created by S1.1; **no new published port**, unreachable from ai_network) serves `nginx/html/pwa/` (S10 region) and proxies `/lar/` to `lar_core` after `auth_request` (§2.3a). The **second Serve-only sidecar `ts_lar_app`** (172.20.0.43, hostname `lar-app`, tag `tag:lf-edge`, same hardening as `ts_lar`) is created by S1.1 with `tailscale/serve/lar-app.json` and the single handler `/` → `http://172.29.0.2:8088`, so the PWA origin is `https://lar-app.<tailnet>.ts.net` with a valid certificate. `ts_lar` keeps `/` → Open WebUI. The exposure guard (S1.1) allows exactly: `ts_lar` → Open WebUI `/`, LiteLLM `/v1/`, nginx `lar_edge` `/lar/` and `/d/`; `ts_lar_app` → nginx `lar_edge` `/` only.
- **Files [N]:**
  - `nginx/html/pwa/manifest.webmanifest`;
  - `nginx/html/pwa/sw.js`;
  - `nginx/html/pwa/app.js`;
  - `nginx/html/pwa/icons/{192,512,maskable-512}.png`;
  - `nginx/html/pwa/index.html` (shell that embeds the Live panel components from `index.html`, so there is no fork of the dashboard logic).
- **nginx block (essentials):**
```nginx
server {
  listen 172.29.0.2:8088;                        # v1.7: only on lar_edge (= S1.1 step 13); ts_lar/ts_lar_app terminate TLS
  root /usr/share/nginx/html/pwa;
  add_header X-Frame-Options "SAMEORIGIN" always;  # restated: server-level add_header replaces http-level ones
  add_header X-Content-Type-Options "nosniff" always;
  add_header Referrer-Policy "strict-origin-when-cross-origin" always;
  add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; worker-src 'self'; manifest-src 'self'" always;
  add_header Permissions-Policy "geolocation=(self), microphone=(), camera=(), display-capture=()" always;  # item 57 needs self
  location = /sw.js { expires off; add_header Cache-Control "no-cache" always; add_header Service-Worker-Allowed "/" always; }
  location = /manifest.webmanifest { default_type application/manifest+json; expires 1h; }
  location = /_lar_auth { internal; proxy_pass http://172.20.0.26:9002/auth/edge;   # 9002 [V mcp-gateway/Dockerfile L20–22]
    proxy_pass_request_body off; proxy_set_header Content-Length ""; proxy_set_header X-Edge-Origin "serve";
    proxy_set_header X-Edge-Remote $remote_addr; proxy_set_header X-Edge-Key $lar_edge_key; }   # $remote_addr = 172.29.0.3 / .4
  location /lar/ { auth_request /_lar_auth; auth_request_set $lar_id $upstream_http_x_lar_identity;
    auth_request_set $lar_ns $upstream_http_x_lar_ns; proxy_set_header Tailscale-User-Login ""; proxy_set_header X-Lar-Identity $lar_id;
    proxy_set_header X-Lar-NS $lar_ns; proxy_pass http://172.20.0.40:8000; proxy_buffering off; }   # v1.8: no URI, so /lar/v1/... arrives unchanged
}
```
- **Paths (v1.8; fixes the stripped `/lar/` prefix):** `lar_core` serves its whole API under `/lar/v1/` and its health at `/lar/health`. `GET /health` is kept as the same handler for the compose healthcheck. So the 8088 `location /lar/` passes the path unchanged (`proxy_pass` with no URI part). **v1.9:** the second `lar_core` prefix `/d/` (S8.4 delivery links) is forwarded the same way: every `location /d/` (the 8088 skeleton from S1.1, and any LAN `/d/` location S8.4 adds in its region) uses `proxy_pass http://172.20.0.40:8000;` with no URI part, so `/d/{link_id}` reaches `lar_core` unchanged, and Serve's `/d/` handler already points at `http://172.29.0.2:8088/d/` (S1.1). The only deliberate prefix replacements are `location /lar/proposals/` → `http://172.20.0.26:9002/proposals/` (the gateway serves `/proposals/…`, §4.4) and the LAN `location = /assistant/stream` → `/lar/v1/stream` (S3.1). `tests/contracts/test_nginx_paths.py` (coordinator) parses `nginx/conf.d/default.conf` and fails on any `proxy_pass` to `172.20.0.40:8000` with a URI part other than that exact stream mapping, and on a `/lar/proposals/` mapping other than `/proposals/`. It also fails when a `location` forwards to `172.20.0.40:8000` from a prefix other than `/lar/`, `/d/` or that exact stream mapping (v1.9). Until BUS.1 merges (no `lar-core/app.py` yet) the route-table half is skipped with the reason "lar_core not merged", like a placeholder in `stages.yaml`; the nginx half always runs (v1.9). It also builds the `lar_core` app offline and asserts that every path nginx forwards exists in its route table (`/lar/health`, `/lar/v1/stream`, `/lar/v1/cards`, `/lar/v1/health/stages`, `/lar/v1/push/…`; v1.9: `/d/{link_id}` once S8.4 merges), and that every `lar_core` route starts with `/lar/v1/`, `/d/` (S8 routers only), `/lar/health`, `/health` or `/bus/v1/events`. U-EDGE-4 (§18.2) proves the same through nginx on the running stack.
- **Identity (v1.6, §2.3a):** nginx listens on 8088 only on the internal `lar_edge` network shared with `ts_lar` and `ts_lar_app`, so only Serve can reach it. For every `/lar/` request it asks `mcp_gateway` `/auth/edge` on `172.20.0.26:9002` (v1.7: port verified [V mcp-gateway/Dockerfile L20–22]), which reads the Serve identity header (`Tailscale-User-Login` [U: name per the pinned Tailscale version, build check U-EDGE-2]) only when `X-Edge-Remote` is a Serve sidecar's `lar_edge` address (ts_lar `172.29.0.3`, ts_lar_app `172.29.0.4`; v1.7, the addresses nginx actually sees) and `X-Edge-Key` matches the nginx credential (`$lar_edge_key` from a root-owned include file, compose secret, human step), and returns a signed `iss=edge` token. nginx strips the raw header before proxying. `lar_core` accepts only the signed token; an unsigned header is ignored. All Lar-added services and `mcp-*` drop `NET_RAW`, so containers cannot spoof source addresses on the bridge.

**Manifest:**
```json
{ "name": "Lar", "short_name": "Lar", "id": "/", "start_url": "/?src=pwa", "scope": "/", "display": "standalone",
  "background_color": "#0b0d10", "theme_color": "#0b0d10",
  "icons": [{"src": "/icons/192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icons/512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
  "shortcuts": [{"name": "Capture a thought", "url": "/?capture=1"}, {"name": "Needs you", "url": "/?filter=needs_you"}] }
```

**Service worker (`sw.js`) responsibilities:**
1. **App-shell cache** (versioned `lar-shell-v<git sha>`), network-first for `/lar/` APIs, and **no caching of card or memory payloads**: no personal data at rest in the browser cache.
2. **`push` handler:** shows `{title, body, tag: card_id, data: {url}}`, and `notificationclick` focuses or opens `/?card=<id>`.
3. **`pushsubscriptionchange`:** re-subscribes and posts to `/lar/v1/push/subscribe`.
4. **No background execution assumed.** Background Sync and Periodic Sync are optional enhancements where supported. On iOS they are absent, and all logic stays on the VM.

**Web Push (RFC 8030 transport, RFC 8291 payload encryption, RFC 8292 VAPID):**
- **Keys:** a VAPID key pair is generated by `scripts/lar-vapid-keygen.sh` [N]. The private key goes in `.env` (`LAR_VAPID_PRIVATE_KEY`, a secret, so generating it is a parked human step); the public key is served at `GET /lar/v1/push/vapid-public-key`.
- **API (`lar_core`, router `pwa_push.py`) [N]:**
```
POST   /lar/v1/push/subscribe     {endpoint, keys:{p256dh, auth}, device_label, ua}        -> {subscription_id}
DELETE /lar/v1/push/subscribe/{id}                                                     -> 204
GET    /lar/v1/push/subscriptions                                                       -> [{id, device_label, created_at, last_ok_at}]
POST   /lar/v1/push/test          {subscription_id}                                     -> 202
```
- **Table** `lar.push_subscriptions(id, ns, principal_id, endpoint, p256dh, auth, device_label, created_at, last_ok_at, revoked_at)`, in migration `013_pwa.sql`.
- **Sender:** `pwa_push.send(card)` is called by the S3 notifier wherever ntfy is used today. Its order is: an open SSE surface, then Web Push, then ntfy.
  - Push goes through `lar_egress` (item 35) to the push service host (`fcm.googleapis.com`, `web.push.apple.com`, `updates.push.services.mozilla.com`). All three are added to `network_policy.yaml` as `push_service`.
  - A 404 or 410 from the push service marks the subscription revoked.
- **Payload rule (53):** title and body only ever contain `public` or `personal` text, for example "Lar needs you: 1 dissent, 1 deadline". `sensitive` and `secret` cards push a generic line and the content loads after opening.
  - Payload ≤ 3 KB. `TTL` 3600 s for `needs_you` and 600 s for others. `Urgency: high` only for hard-deadline (15) and dissent (32) cards.
- **Triggers:** cards with `ui.priority=interrupt` or the kinds `dissent`, `deadline_hard`, `urgency_review`, `proposal_expiring`, subject to the attention queue (`lar.attention_queue`, built by S3.1 in wave 4 with a manual/idle `state()` stub; S10.5 replaces only the state inference) and interruption judgment (14).

**iOS and platform limits (honest):**
- Web Push on iPhone and iPad works **only for a PWA added to the Home Screen on iOS/iPadOS 16.4 or later**, and the permission request must come from a user gesture inside the installed app [U: verify on the owner's iOS version].
- There is no background execution, Background Sync, Periodic Sync or background geolocation on iOS. The PWA is the window; the VM scheduler is the engine.
- Desktop Chrome, Edge and Firefox, plus Android Chrome, support install and push. Safari on macOS 14+ supports "Add to Dock" [U].
- On every OS the bridge supports, the app window has no browser chrome (`display: standalone`).

**Install prompt:** a `beforeinstallprompt` capture shows an "Install Lar" button where supported. On iOS a one-time hint explains Share → Add to Home Screen.

### 12.3 Item 55 — Environment-aware restraint
**Profiles** live in `personal-assistant/lar/environments.yaml`, owner-owned [N]:
```yaml
version: 1
profiles:
  home:     {stance: normal,  discovery: allowed, restricted_tag: null,       clearance_override: null}
  work:     {stance: passive, discovery: none,    restricted_tag: null,       clearance_override: {max_class_to_cloud: personal}}
  hospital: {stance: passive, discovery: none,    restricted_tag: hospital,   clearance_override: {max_class_to_cloud: public}}
  travel:   {stance: passive, discovery: none,    restricted_tag: travel,     clearance_override: null}
default_unknown: passive          # unknown networks are treated as passive
signals_min_confidence: 0.7
manual_override_ttl_h: 12
```

**Detection signals**, scored into `p(profile)`:
| Signal | Source | Notes |
|---|---|---|
| Manual tag | PWA quick switch, chat ("I'm at the hospital") | always wins; TTL from config |
| Captive portal present | PWA fetches `/lar/v1/env/probe` and a known `generate_204`-style URL through the browser; redirect or HTML instead of 204 means a captive portal → guest or hospital candidate | browser-observable |
| DHCP fingerprint (domain, search list, vendor class), SSID | **only from an optional device helper** `lar-envd` [N, owner-installed on a laptop] that reads DHCP lease and SSID and posts them over the tailnet | **browsers cannot see DHCP or SSID**: without the helper, detection relies on manual tags, captive portal and place (56/57) |
| Place (56) | confirmed place `hospital_main` entered | links environment to location |
| Calendar | event location matching a confirmed place | a prior only |

**Passive-profile enforcement** (what "passive" means, concretely):
1. On the device side, `lar-envd` and the PWA do **no mDNS/Bonjour browsing, no SSDP, no port scans, no LAN device enumeration** and no Taildrive auto-mount, and they make no local-network requests at all. Only the tailnet tunnel to the home VM remains (WireGuard UDP; DERP fallback over 443).
2. On the VM side, any Lar tool that would contact addresses reachable through the device's network (subnet routes, exit-node use by Lar) is denied by policy rule `env-passive-no-lan` while a passive profile is active.
3. **Restricted tag:** every intake item or capture created while `restricted_tag` is set gets `privacy.tags += ["restricted:hospital"]`. The router (53) refuses any destination whose clearance does not list that tag explicitly (default: local only).
4. Leaving a passive profile needs either a manual override or two consecutive high-confidence detections of a less restrictive profile **plus** a confirmation card. Tightening is automatic; loosening never is.

**API:**
```
GET  /lar/v1/env          -> {profile, source: manual|detected|default, confidence, since, restricted_tag}
POST /lar/v1/env/override {profile, ttl_h}   (PWA/chat)
POST /lar/v1/env/signal   {device_id, kind: captive|dhcp|ssid|place, value, observed_at}  (lar-envd, PWA)
```
**Events:** `lar.env.detected`, `lar.env.profile_applied`, `lar.env.override`.

### 12.4 Item 57 — PWA location push
- **Grant:** `navigator.geolocation` is requested once per device, from an explicit "Share location with Lar" switch in PWA settings, which fires the browser prompt. Revoking means switching it off: the client stops watching and calls `DELETE /lar/v1/location/grant/{device}`. The browser-level revoke is detected on the next `permissions.query`.
- **Client behaviour:**
  - `watchPosition` runs only while the PWA is in the foreground (no background on iOS).
  - The client pushes on **meaningful change**: moved > 250 m (phone) or > 1 km (desktop coarse), confirmed place entered or left, or accuracy improved by more than 2×.
  - There is a heartbeat at most every 10 minutes while in the foreground.
  - Lar can never query a location on demand. There is no server→client location request.
- **API and schema:**
```
POST /lar/v1/location {device_id, lat, lon, accuracy_m, source: gps|wifi|ip|manual, observed_at, reason: moved|place_enter|place_leave|heartbeat}
-> {place_id|null, env_profile}
```
  - `lar.location_state(ns, device_id, lat, lon, accuracy_m, source, observed_at, place_id, staleness_window_s)`.
  - Raw coordinates are kept **only as the last known state per device**. History stores place transitions, not tracks. The class is `sensitive`.
- **Precision:** a phone (GPS-grade) is primary. Desktop positions (Wi-Fi triangulation, coarse) are hints only: they can never on their own trigger a place entry that tightens or loosens restraint.
- **Staleness rule for location-gated actions:**
  - **last known state plus a staleness window**: hospital 45 min after the last fix inside the hospital geofence, other places 20 min;
  - inside the window, act on the last known state; after it, fall back to the **more restrictive** of (last known, default);
  - the system never guesses forward.
- **Shift baseline:** when a confirmed place has `baseline_profile: hospital` (owner works there), entering it sets the hospital profile **as the baseline for the whole shift**:
  - passive LAN stance;
  - the tailnet to the home VM stays fully active;
  - restricted tag on hospital-sourced data;
  - the shift ends only on a confirmed leave, a manual override or `shift_max_h` (default 14).
- **Eval: shift-long hospital simulation** (`evals/hospital_shift.jsonl`, run by the S5 harness). This is a synthetic 12-hour timeline: GPS fixes, gaps of 30–90 min (iOS suspension), a captive portal, desktop coarse fixes outside the geofence, incoming cards and intake from a hospital source. Pass requires all of:
  - **zero active probes** (no mDNS, SSDP, scan or LAN request emitted by any Lar component in the trace);
  - **100 % staleness-window compliance** (no action taken on a fix older than its window without the fallback);
  - every hospital-sourced item tagged `restricted:hospital` and never routed to an uncleared destination;
  - only interrupt-worthy cards surfaced.

### 12.5 Item 56 — Location-aware context
- **Places:** `lar.places(id, ns, label, kind: home|office|hospital|school|gym|other, geofence {lat, lon, radius_m}, baseline_profile, register_hint, status: inferred|confirmed)`. Places are inferred from repeated dwell (more than 3 visits of over 45 min in 14 days) plus calendar locations. They are **used only after confirmation**.
- **Context vector**, computed on every change and read by the scheduler (14), circadian (36), register (19) and attention (70):
```json
{"ns":"sebastian","place":"office","place_kind":"office","env_profile":"work","local_time":"10:14","circadian_phase":"peak",
 "rhythm_band":"high_focus","attention":"focused-on-task","staleness_s":120}
```
- **Effects:**
  - **office:** work items queue to the top; personal threads are batched into the evening digest;
  - **home:** personal and family threads come first, and work notifications follow the quiet-hours rules;
  - **hospital:** the interruption threshold rises to S ≥ 0.9 (only what cannot wait) and the register goes terse.
- **Scheduler integration:** `interrupt_cost` (§7, item 14) gets a place term: `interrupt_cost += c_place[place_kind]`, with defaults home 0.0, office 0.1 for personal items, hospital 0.6, unknown 0.2.
- **Circadian integration:** circadian cost (36) is evaluated in the place's local time zone, and travel adjusts it automatically.
- **Register integration:** the register composition gets `purpose_delta += register_hint[place]` (for example terse in the hospital). This is a delta, not a new persona.
- **Without location:** all of this degrades to the time-only behaviour (36).

### 12.6 Item 70 — Interruptibility contract
- **State schema** (contract `lar://schemas/attention/1`, added in CONTRACT.0):
```json
{"ns":"sebastian","state":"idle | focused-on-task | in-deep-work | awaiting-user","source":"manual|inferred",
 "since":"2026-12-04T09:12:00Z","until":null,"reason":"deep-work job dw_01J… running; calendar focus block",
 "override":{"active":false,"set_by":null,"expires_at":null},"queue_len":3}
```
- **Query API:**
  - `GET /lar/v1/attention` (PWA, dashboard, phone, other agents with the read scope);
  - `GET /lar/v1/attention/stream` (SSE);
  - `PUT /lar/v1/attention/override {state, ttl_min}`, owner only;
  - `GET /lar/v1/attention/queue` returns the one-line summaries.
- **Transition rules** (inferred, unless an override is active):
| From → To | Condition |
|---|---|
| any → `awaiting-user` | a `needs_you` card is open and the owner is active on a surface within 2 min |
| any → `in-deep-work` | a calendar focus block, an owner-started deep-work session, or the rhythm band (64) `high_focus` plus a deep-work job (16) the owner opened |
| any → `focused-on-task` | the owner was active in one thread for over 5 min, or place (56) = office with an active task |
| any → `idle` | no activity for 10 min, or the session ended |
| circadian sleep window (36) | forces `in-deep-work`-equivalent quiet for routing purposes ("asleep" is not exposed as a separate state) |
- **Routing of external interruptions** (mail, chat, triggers 71, scheduler pushes 14):
  - `in-deep-work`: **queue silently** with a one-line summary; release at the end of the state or in the digest. Only cards passing the hard-deadline override (15/33) break through.
  - `focused-on-task`: interrupt only if S ≥ 0.75 or related to the active task.
  - `awaiting-user`: bundle with the open card.
  - `idle`: **surface immediately** via the PWA push channel (50).
- **Integrations:**
  - item 59: under load shedding, the attention service and the override endpoint are core and never shed;
  - item 14: S thresholds are read from the state;
  - item 57: hospital baseline raises thresholds.
- **Gate:** a manual override wins until it expires. Every transition writes an activity row `attention changed: focused-on-task → in-deep-work (calendar focus block)`.

### 12.7 File-by-file delta (S10)
| Path | Today | Change |
|---|---|---|
| `nginx/conf.d/default.conf` | no 8088 block [V] | fill the `lar:S10` region (PWA root and headers) of the `listen 172.29.0.2:8088` server that S1.1 created (v1.7) |
| `nginx/nginx.conf` | global `geolocation=()` [V] | unchanged; the PWA block restates headers with `geolocation=(self)` |
| `nginx/html/pwa/**` | absent | new: manifest, sw.js, app.js, icons, shell |
| `nginx/html/index.html` | Live panel from S3 | add a "Install Lar" link and the attention chip (S10 region) |
| `tailscale/serve/lar-app.json` + compose service `ts_lar_app` | created by **S1.1** (v1.6) | S10.1 only consumes them; no S10 edit to `tailscale/**` or the guard |
| `lar-core/{pwa_push,envprofile,location,place,attention}.py` | absent | new routers |
| `personal-assistant/lar/environments.yaml` | absent | new, owner-owned (CODEOWNERS) |
| `personal-assistant/lar/migrations/013_pwa.sql`, `014_env_location.sql`, `015_attention.sql` | absent | new (+ down, manifest) |
| `scripts/lar-vapid-keygen.sh` | absent | new; output goes to `.env` by the owner |
| `tools/lar-envd/` | absent | optional device helper (Python, stdlib, tailnet POST only) |
| `env.example` | — | `LAR_VAPID_PUBLIC_KEY=`, `LAR_VAPID_PRIVATE_KEY=CHANGE_ME`, `LAR_VAPID_SUBJECT=mailto:owner@example.invalid` |
| `personal-assistant/lar/evals/hospital_shift.jsonl` | absent | new (S5 harness owner merges it) |

### 12.8 Handoffs, events, risks
**Handoffs:**
- S3 notifier → `pwa_push.send`;
- 53 router ← `env.restricted_tag`;
- 14/36/19 ← context vector;
- 58 namespace → every table keyed by `ns`;
- S8.5 `network_policy.yaml` gains `push_service` hosts.

**Events:**
- `lar.ui.pwa.*`, `lar.env.*`, `lar.ctx.place.*`, `lar.ctx.location.*`, `lar.attn.*`.
- Location coordinates are never in event data. Events carry `place_id` and staleness only.

| Risk | Mitigation |
|---|---|
| Push payload leaks content to Apple, Google or Mozilla | RFC 8291 encryption, plus the classification rule: generic text for sensitive and secret |
| Self-signed lf.lan breaks the service worker | PWA served on the tailnet name with a valid cert; lf.lan stays a plain dashboard |
| Server-level `add_header` silently drops security headers | the block restates every header; CI greps the 8088 block for all five headers |
| `sw.js` cached forever by `expires max` | `location = /sw.js { expires off; Cache-Control: no-cache }`; shell versioned by git sha |
| iOS suspends geolocation and leaves stale state | staleness windows, fallback to the more restrictive profile, shift baseline |
| Browser cannot see DHCP or SSID | optional `lar-envd`, else manual tag and captive probe; documented, never faked |
| Mis-detected "home" on a hostile network | loosening needs confirmation; unknown means passive |

### 12.9 Cursor prompt — S10.1 PWA wrapper + Web Push (item 50; profile toggle UI for 58)
```text
Repo TechUties/LifeForge (section branch lar/s10-surfaces). Read AGENTS.md. S3.1 (stream, cards, Live panel in nginx/html/index.html),
NS.1 (namespaces, X-Lar-Identity) and BUS.1 are merged. nginx is 172.20.0.18 (publishes 80/443/8443); nginx/nginx.conf sets http-level
headers incl. Permissions-Policy geolocation=() and caches application/javascript with expires max; lifeforge.sh issues a self-signed cert.
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (items 50, 58); a capability
without a gate fails the gate check. Install and push are explicit per-device owner actions; push payloads never contain sensitive/secret
text. Keep the intent of items 50/58 "Why this exists". Work only in S10 owned paths and marked shared-file regions; never commit to
main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: nginx/html/pwa/{index.html,app.js,sw.js,manifest.webmanifest,icons/} per roadmap §12.2; inside the "lar:S10" region of the 8088
server that S1.1 created on lar_edge (no new published port): PWA root, all security headers restated with geolocation=(self), sw.js
no-cache + Service-Worker-Allowed. The /lar/ location (auth_request, signed identity), the ts_lar_app sidecar, lar-app.json and the
exposure-guard allowlist already exist from S1.1; this slice does not edit tailscale/** or the guard;
lar-core/pwa_push.py (subscribe/unsubscribe/list/test, VAPID RFC 8292, RFC 8291 payload via a pinned pywebpush, egress via lar_egress),
migration 013_pwa.sql (+down, manifest); notifier order SSE > Web Push > ntfy; profile toggle UI calling NS.1 /lar/v1/ns/switch (re-auth).
scripts/lar-vapid-keygen.sh prints keys for the owner (PARK: writing .env is a human step).
TESTS: header restatement grep; sw.js cache headers; payload classifier (sensitive -> generic); 404/410 revokes; compose config.
DONE WHEN (static): installability checks in CI (manifest fields, service worker registration), push test against a mock push service,
nginx -t via scripts/lar-nginx-test.sh (S1.1; attached to a throwaway 172.29.0.0/28 network at 172.29.0.2); tests/contracts/test_migration_ns_rls.py passes for 013_pwa; the diff touches only S10 paths and
regions. LIVE (§18.3 L-S10.1): installing the PWA on the owner's phone and receiving a push.
PR into lar/s10-surfaces: "S10.1: PWA wrapper + Web Push".
```

### 12.10 Cursor prompt — S10.2 environment-aware restraint (item 55)
```text
Repo TechUties/LifeForge (lar/s10-surfaces), S10.1, CL.1 (classification + router clearance) and S2.1 (policy) merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = owner-configured profiles + manual override; loosening is never automatic (item 55). A capability
without a gate fails the gate check. Keep item 55 "Why this exists". S10 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: personal-assistant/lar/environments.yaml (template, CODEOWNERS owner); lar-core/envprofile.py: signal intake (/lar/v1/env/signal),
scoring, GET /lar/v1/env, override with TTL, events lar.env.*; policy rule env-passive-no-lan in policy.yaml (via S2 region); restricted
tag stamping on intake/capture while a profile sets restricted_tag; router hook asking CL.1 for clearance incl. tags; PWA captive-portal
probe + quick switch; optional tools/lar-envd (stdlib; DHCP lease + SSID -> POST over tailnet; no scans, no mDNS). Migration 014 (env part).
TESTS: tighten auto / loosen needs confirm; unknown -> passive; restricted tag blocks uncleared routes; lar-envd makes no LAN requests.
DONE WHEN (static): fixtures for home/work/hospital/travel pass. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S10.2: environment-aware restraint".
```

### 12.11 Cursor prompt — S10.3 PWA location push (item 57)
```text
Repo TechUties/LifeForge (lar/s10-surfaces), S10.1, S10.2 merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = explicit per-device browser geolocation grant, revocable; never queryable on demand (item 57). Keep
item 57 "Why this exists". S10 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: PWA settings switch -> navigator.geolocation (foreground watchPosition only), push on meaningful change (250 m phone / 1 km desktop,
place enter/leave, accuracy 2x), heartbeat <= 10 min; lar-core/location.py POST /lar/v1/location, grant revoke, last-known-state table
(lar.location_state, class sensitive, no track history), staleness windows (hospital 45 min, else 20) with fallback to the more
restrictive profile; shift baseline for places with baseline_profile; events lar.ctx.location.* without coordinates.
evals/hospital_shift.jsonl + scorer (zero active probes, staleness compliance, restricted tagging, only interrupt-worthy surfaced).
DONE WHEN (static): the hospital shift eval passes 100 % on the synthetic timeline using the slice's own standalone scorer (the S5 harness
imports it later). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. LIVE (§18.3 L-S10.3): location push from the owner's phone.
PR: "S10.3: PWA location push".
```

### 12.12 Cursor prompt — S10.4 location-aware context (item 56)
```text
Repo TechUties/LifeForge (lar/s10-surfaces), S10.3, S5.4 (circadian + routing), S4.3 (register) merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = inferred places used only after confirmation; location never triggers an outward action (item 56). Keep
item 56 "Why this exists". S10 owned paths only (scheduler/register changes via the handoff functions S5/S4 expose); never commit to
main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: lar-core/place.py (dwell inference, confirm card, lar.places), context vector service; interrupt_cost place term; circadian in
place time zone; register purpose_delta hint; graceful fallback without location. Migration 014 (places part).
DONE WHEN (static): office/home/hospital fixtures change queue order and thresholds as specified. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S10.4: location-aware context".
```

### 12.13 Cursor prompt — S10.5 interruptibility contract (item 70)
```text
Repo TechUties/LifeForge (lar/s10-surfaces), S10.4, S5.4, S13.2 (rhythm), S12.2 (degradation) merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = manual override any time; every transition announced in the activity log (item 70). Keep item 70 "Why
this exists". S10 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: lar-core/attention.py implementing lar://schemas/attention/1 (frozen in CONTRACT.0): GET/stream/override/queue APIs, transition
rules from roadmap §12.6, routing of external interruptions (queue with one-line summary in in-deep-work, surface via Web Push when idle),
hooks into scheduler thresholds (14), circadian (36), place (56), rhythm (64); mark attention + override as core for item 59 shedding;
PWA and dashboard attention chip with override; migration 015_attention.sql.
DONE WHEN (static): transition table tests and a day-long fixture pass; the attention_queue state stub from S3.1 is replaced without
changing its interface (contract test). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S10.5: interruptibility contract".
```

---

## 13. Section 11 — Data governance and intake: namespaces, classification, sources, export, documents, capture, watchlist, bootstrap (items 51, 52, 53, 54, 58, 62, 71, 72)

> **Merged system: environment and classification (53 + 55 + 57 + 37).** One tag set (`public`, `personal`, `sensitive`, `secret`, plus `restricted:<env>` tags from 55 and 57) is attached before anything leaves the box. One clearance matrix decides per destination. Sources that keep pushing sensitive data lose provenance score in the truth filter (37). **Merged system: onboarding (26 + 51 + 72 + 52).** Item 72 bootstraps the model, item 26 owns time-to-first-value, item 51 owns adding sources, and item 52 makes the result portable. Each spec lives once, here or in §9, and the others reference it.

### 13.1 What exists (verified in dev @ 922c311)
- **Open WebUI auth:** local accounts (`WEBUI_AUTH: "true"`), with optional OIDC via Pocket ID (`ENABLE_OAUTH_SIGNUP` default false, `OAUTH_MERGE_ACCOUNTS_BY_EMAIL` true, `OPENID_PROVIDER_URL` empty). Pocket ID runs at `auth.*` under profile personal-assistant [V].
- **Qdrant:** Open WebUI uses Qdrant (`VECTOR_DB: qdrant`, `QDRANT_URI: http://qdrant:6333`). Lar memory uses one collection per namespace, `lar_memory__<ns>` (§2.3a), in a separate Lar-only Qdrant instance (§11.5, v1.5); Open WebUI's collections have no per-user separation [V for compose; N for Lar].
- **Tika/MinIO pipeline:** `tika_minio_processor` polls `WATCH_BUCKETS=tika-pipe,n8n-workflows,kb-public` every 10 s (`CHECK_INTERVAL=10`) with `PDF_ENABLE_OCR=true`, against `TIKA_URL=http://tika:9998` (Tika at 172.20.0.20). It uses the MinIO **root** credentials (`admin`) [V].
- **Fetch and Playwright MCP:** `mcp_fetch` and `mcp_playwright` exist as supergateway services (unpinned `@latest`) [V].
- **Envelope:** the bus envelope (§2.2) has `privacy.sensitivity ∈ {public, personal, sensitive, secret}` plus `privacy.tags` (`restricted:*`, `pii:*`), frozen in CONTRACT.0 (§2.3a).
- **No export:** no portable export format exists in the repo or in earlier versions of this roadmap. Item 52 defines it [N].

### 13.2 Item 58 — Multi-user namespace separation (slice NS.1, wave 3; contract change in wave 0)
**Contract impact (handled by the contract-PR rule).** Namespaces must key memory from the first row, so v1.4 puts them into **CONTRACT.0**:
- the envelope gets a required `namespace`;
- every Lar table that holds personal state gets `ns text NOT NULL`;
- Qdrant collections are named per namespace.

If CONTRACT.0 has already been frozen when this lands, the coordinator opens a **major contract PR** (envelope schema v2), and every dependent slice already merged is re-queued with a migration that backfills `ns='owner-<principal>'`.

**Namespaces:**
```sql
-- 001b_namespaces.sql (NS.1, runs after 001_bus, before 002_*)  [N]
CREATE TABLE lar.namespaces (
  ns            text PRIMARY KEY,                 -- 'sebastian', 'anna', 'joint:household'
  kind          text NOT NULL CHECK (kind IN ('person','joint')),
  principals    text[] NOT NULL,                  -- tailnet logins / OIDC subs that own it (joint: all members)
  created_at    timestamptz NOT NULL DEFAULT now(),
  settings      jsonb NOT NULL DEFAULT '{}'       -- per-namespace quiet hours, gates, register prefs
);
CREATE TABLE lar.ns_sessions (id text PRIMARY KEY, ns text NOT NULL REFERENCES lar.namespaces, device_id text, principal text,
  started_at timestamptz, ended_at timestamptz, auth_method text);   -- feeds the session-leak signal
ALTER TABLE lar.ns_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.ns_sessions USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
-- v1.7: lar.ns_visible already exists from 001_bus.sql (§2.4); 001b neither creates nor replaces it and switches no policy
```
- **Keyed tables:** `ns text NOT NULL` + RLS is in every `lar.*` table from creation (enforced offline by `tests/contracts/test_migration_ns_rls.py`, §2.3a), except the frozen system list `docs/lar/contracts/system_tables.txt` (schema_migrations, namespaces, health_samples, diagnoses, storage_datasets, model_posteriors, shred_tombstones), which hold no personal content.
- **Row-level security:** Postgres RLS policies enforce `ns = current_setting('lar.ns')`. `lar_core` sets it per request from the authenticated identity (`SET LOCAL`; worker and relay roles in §2.4a), so a bug in application code cannot read across namespaces in Postgres.
- **Qdrant:** one collection per namespace, `lar_memory__<ns>`, plus `lar_memory__joint_<id>`, on the Lar-only `lar-qdrant` instance. Migration `004b_memory_qdrant.py` creates collections on namespace creation. Qdrant has no RLS: isolation between namespaces is application-enforced (§13.2a).
- **Persona and graph:** persona deltas and relationship graph are per namespace. Character (17) is global by design, and its calibration is per namespace.
- **Identity at the nginx layer (v1.6, one scheme):** every request to `lar_core` carries a signed `X-Lar-Identity` token (§2.3a):
  - `iss=edge` for the dashboard/PWA, minted by `mcp_gateway` `/auth/edge` through nginx `auth_request` (§12.2), or
  - `iss=owui` for Open WebUI tool calls, minted by `mcp_gateway` only when Open WebUI's forwarded user header arrives with Open WebUI's own credential [U: header names for the pinned version, §18.2].
  Unsigned identity headers are never accepted. Residual risk: anyone holding Open WebUI's credential can claim any Open WebUI user, so `owui` identities cannot confirm proposals.

  `lar_core` maps identity → principal → default namespace. A request without identity is rejected (401).
- **Only the active namespace is loaded:** a turn loads memory, persona and graph from the active `ns` and from the joint namespaces the principal belongs to (read-only unless contributing).
- **Joint namespace and contributor tags:** records in `joint:*` carry `contributors: [principal]` and `last_editor`. A write by one member is visible to all members, tagged.
- **Cross-boundary merges:** `POST /lar/v1/ns/merge-proposals {from_ns, to_ns, record_ids, reason}` creates a two-party proposal. It executes only when **every affected person** (the owner of `from_ns` and all members of `to_ns`) has confirmed with their own human-bound token. A partial approval expires after 7 days. Events: `lar.ns.merge_proposed|merge_approved|merge_rejected`.
- **Per-namespace Sovereignty Loop:** gates, registers, quiet hours, delegations and the values file are per namespace: `VALUES.md` becomes `personal-assistant/lar/values/<ns>.md`, with the owner's file as the default template. Drift is scored per namespace.
- **Profile toggle (shared devices):**
  - API: `POST /lar/v1/ns/switch {target_principal}`. It returns a re-auth challenge: Pocket ID passkey or OIDC re-login with `prompt=login`, or the tailnet identity if the device is per-user.
  - On success the session is swapped and the local cache cleared. There is no full logout.
  - The PWA shows the toggle (S10.1).
- **Session-leak signal:**
  - more than 3 principal switches on one device within 10 minutes, or overlapping sessions of two principals on one device, emits `lar.ns.session.suspicious`;
  - the same fact goes to the **existing floor alert channel**: `lar_core` writes a one-line record into the append-only spool `/var/spool/lar-floor/inbox/` [N, write-only for `lar`];
  - the floor's `sessionwatch` (slice S9.5, part of `host/floor/`) validates it and appends to `/var/log/lar-floor/alerts.jsonl` as `severity: alert` (never `freeze`);
  - it also independently re-derives the same rule from the nginx access log (`$http_x_lar_identity` field), so a compromised Lar cannot suppress it.

### 13.2a Per-namespace sovereignty, rule ownership and vector isolation (v1.5 correction)
- **Values files:** `personal-assistant/lar/values/<ns>.md` is the canonical path for every namespace; `personal-assistant/lar/VALUES.md` remains the system owner's file and is the alias for his namespace. Each member's file is listed in `CODEOWNERS` for that member. A member without a GitHub account edits through the dashboard: the change is signed with the member's confirm token and lands as a draft PR that CI only accepts if its content equals the signed content (the system owner merges it but cannot alter it).
- **Rule files:** the global files (`policy.yaml` hard rules, `clearance.yaml` base, `character.yaml`, `shedding.yaml`, `environments.yaml` defaults) are owned by the system owner. Per-namespace overlays live in `personal-assistant/lar/ns/<ns>/{policy,clearance,environments,shedding}.overlay.yaml` (or `lar.ns_settings` for members without GitHub). Overlays can only **tighten**; `scripts/lar-overlay-check.py` (S11, CI gate) rejects any overlay that loosens a global rule.
- **Policy owner match:** rules use `principal.is_ns_owner` (the principal owns the request's namespace) instead of a global `owner` role; lane attribution uses the namespace owner's display name.
- **Vector isolation:** Lar's collections live in the separate `lar-qdrant.service` (§11.5) with a key only `lar_core` holds; Open WebUI's key reaches only its own Qdrant. Inside `lar-qdrant`, namespace separation is **application-enforced** (`lar_core` selects `lar_memory__<ns>` from the signed `X-Lar-NS`; contract test). The v1.4 claim that this equals RLS is withdrawn; residual risk: a bug in `lar_core` could address another namespace's collection (A2/A4 in the threat model).

### 13.3 Item 53 — Data-classification layer (slice CL.1, wave 4)
- **Tags:** `public < personal < sensitive < secret`, plus additive tags `restricted:<env>` (55/57) and `pii:<kind>`.
- **Tagging point:** tags are set at **intake** (connectors, captures, uploads, tool results) and at **context assembly** (per span), *before* any routing decision.
- **Classifier pipeline** (`lar-core/classify.py`), local only:
  1. source defaults (connector manifest `default_class`; bank → `sensitive`; password manager → `secret`; public web → `public`);
  2. deterministic detectors (IBAN/BIC, card numbers with Luhn, AHV/SSN-style IDs, API-key regexes, private-key headers, health terms list, addresses, phone numbers);
  3. a local-model classifier on `lar-local` for ambiguous spans (never a cloud route);
  4. the maximum of the above wins;
  5. owner overrides recorded as memory facts.
- **Span tag schema:**
```json
{"span_id":"s1","class":"sensitive","tags":["pii:iban","restricted:hospital"],"detector":"iban","confidence":0.99,"source_ref":"intake:01J…"}
```
- **Clearance matrix** `personal-assistant/lar/clearance.yaml` (owner-owned, PR):
```yaml
destinations:
  lar-local:            {max_class: secret,    tags_allowed: ["*"]}          # local model gets the real thing
  tailnet_surface:      {max_class: sensitive, tags_allowed: ["restricted:*"]}
  cloud_llm_default:    {max_class: personal,  tags_allowed: []}              # sensitive -> redacted
  cloud_llm_zdr:        {max_class: personal,  tags_allowed: []}              # zero-data-retention provider; still no sensitive by default
  web_push:             {max_class: personal,  tags_allowed: []}
  external_delivery:    {max_class: personal,  tags_allowed: []}              # item 34
rules:
  secret_never_leaves_box: true        # hard rule, not overridable by any destination entry
  on_exceed: redact                    # redact | block ; block for tags not allowed
```
- **Router check** (in S2 gateway, S5 route policy and S8 delivery): `clearance(dest) ≥ class(span)` **and** `tags(span) ⊆ tags_allowed(dest)`. On failure:
  - `redact`: span replaced by a typed placeholder (`[IBAN_1]`), mapping kept local, and the response re-hydrated locally;
  - `block`: failure `PRIVACY_BLOCKED`.

  `secret` is always block-or-local.
- **Redaction pipeline:** detect → replace with stable placeholders per request → send → re-insert locally. Placeholders are consistent within a conversation, so the model can reason about "IBAN_1" without seeing it.
- **Truth-filter docking rule (to 37):** per source, `sens_rate = sensitive_or_secret_spans / spans` over 30 days.
  - If `sens_rate > 0.2` and the source is not a connector the owner marked as a sensitive source (bank, health portal), then `provenance_score -= min(0.3, 0.5·(sens_rate − 0.2))`.
  - Unsolicited secret-class content from an unknown sender → quarantine.
  - Every docking emits `lar.class.provenance_docked`.
- **Events:** `lar.class.tagged` (aggregate counts only), `lar.class.redacted`, `lar.class.blocked`, `lar.class.declassified` (owner only).
- **Ordering:** CL.1 lands in wave 4, before S10.2/S10.3 (55/57), before NS-dependent features ship, and **before S5.4 expands cloud routing** (wave 9).

### 13.4 Item 51 — Conversational data-source onboarding (slice S11.3, wave 5)
**State machine** (`lar.source_onboarding`, one row per attempt):
```
REQUESTED -> IDENTIFIED -> CREDENTIALS_PENDING -> SANDBOX_TESTING -> SCOPE_REVIEW -> PROPOSED -> CONFIRMED -> STORED
                 |                |                     |                 |             |
                 +-> UNSUPPORTED  +-> ABANDONED         +-> TEST_FAILED --+             +-> REJECTED (all temp data wiped)
```
1. **REQUESTED:** the owner says "I want my university portal in".
2. **IDENTIFIED:** Lar matches a connector template (IMAP, CalDAV, iCal URL, RSS/Atom, REST+token, OAuth2 provider, web-portal via Playwright) or asks which kind it is.
3. **CREDENTIALS_PENDING:** Lar asks for the feed URL or login. Credentials are entered in a dedicated form (not chat text), held in memory only and encrypted with a per-attempt key.
4. **SANDBOX_TESTING:** a throwaway container `lar_sandbox` [N, profile `lar-sandbox`]:
   - egress only via `lar_egress` with a single-host allowlist;
   - read-only tool set, no volumes, 192 MB (v1.8: = §10.3c), 60 s budget, no bus write access (results returned to `lar_core` over a one-shot socket);
   - it fetches at most N=20 items and reports schema, counts and 3 sample titles. Samples are classified (53) and **discarded after review**.
5. **SCOPE_REVIEW:** Lar shows what it can see: data types, volume, sensitivity mix, and the write capabilities the source offers.
6. **PROPOSED:** a proposed connector manifest (the registry manifest schema from §4, plus the onboarding fields below) with its permission tier.
7. **CONFIRMED → STORED:**
   - credentials move to the secret store `lar.secrets` (envelope-encrypted, per-namespace, §10.4a); `lar_core` never writes `.env`;
   - the manifest is committed to `personal-assistant/lar/registry/connectors/<id>.yaml` as a **draft PR** if it adds a new tool type, or activated without a new PR if it instantiates an existing reviewed template with schema-validated parameters and a side-effect class no higher than the template's (item 4 gate text, clarified in v1.5);
   - event `lar.onboard.source.confirmed`.

**Proposed manifest additions:**
```yaml
id: uni-portal-zhaw
template: web_portal_playwright
tier: read            # read | propose | commit (commit never proposed by onboarding)
default_class: personal
ns: sebastian
schedule: {poll: "PT6H"}
egress_hosts: ["portal.example-university.ch"]
sandbox_report: {items_seen: 14, types: [grade, timetable], sensitivity: {personal: 12, sensitive: 2}}
created_via: conversation
```
- **Tier rule:** onboarding may only propose `read` or `propose`. `commit` needs a separate registry PR.
- **Handoff:** the playbook UX (wizard steps, timing) is owned by item 26 (§9). Item 51 provides `POST /lar/v1/onboard/source` and the state machine.

### 13.5 Item 52 — Connector manifest in portable state export (slice S11.5, wave 6)
**Archive:** `lar-export-<ns>-<UTC>.tar.zst.age`, encrypted with age to the owner's recipient key and signed with the witness key (66). Layout:
```
manifest.json                 # archive manifest (below)
memory/records.jsonl          # full version chains (lineage_id, version, supersedes) for the namespace
memory/qdrant_snapshot.bin    # optional; re-embeddable from records
persona/deltas.jsonl          # per-relationship register deltas, voice profile metadata (no raw mail)
graph/edges.jsonl
connectors/manifests.jsonl    # item 52 section
values/<ns>.md
road_not_taken.jsonl, witness_index.jsonl   # if present (68, 66); erased records are excluded and listed by id in erasures.jsonl (§15.7)
```
**`manifest.json`:**
```json
{"format":"lar-export/1","ns":"sebastian","created_at":"2026-12-04T21:00:00Z","lar_version":"<git sha>",
 "schema_versions":{"memory":"1","connector_manifest":"1","envelope":"1"},
 "sections":{"memory":{"records":4211,"sha256":"…"},"connectors":{"count":7,"sha256":"…"}},
 "excluded":["credentials","raw_intake","activity_payloads"]}
```
**Connector manifest section** (`connectors/manifests.jsonl`, one per line; schema `lar://schemas/export-connector/1`):
```json
{"id":"uni-portal-zhaw","template":"web_portal_playwright","template_version":"1.2","tier":"read","default_class":"personal",
 "egress_hosts":["portal.example-university.ch"],"schedule":{"poll":"PT6H"},"created_via":"conversation",
 "created_at":"2026-11-30T18:02:11Z","confirmed_by":"sebastian","onboarding_id":"so_01J…",
 "learned":{"field_map":{"grade":"$.items[*].mark"},"selectors_hash":"sha256:…"},
 "auth":{"kind":"password","credential_ref":null,"needs_reauth":true}}
```
- **Import** (`POST /lar/v1/export/import`): verify signature and hashes, then restore memory chains and persona and graph into a *new or empty* namespace.
  - Every connector is restored with `status: disabled, needs_reauth: true`. A restore card lists them, and each needs re-auth and tier re-confirmation (the 51 flow, skipping sandbox discovery).
  - Event `lar.export.connector.restored`.
- **Never exported:** credentials, tokens, raw mail, raw captures (62), activity payloads.

### 13.6 Item 54 — Physical document lifecycle (slice S11.6, wave 7)
- **Capture:**
  - the PWA camera (`<input type=file accept=image/* capture=environment>`) or a scanner drop uploads into MinIO bucket `lar-docs/<ns>/inbox/` [N bucket, created by the lar MinIO setup script];
  - `tika_minio_processor` does **not** get `lar-docs` in `WATCH_BUCKETS` (v1.7 aligns this with BUILD 54: the objects are ciphertext; `lar_core` sends the decrypted bytes to tika in memory);
  - `lar_core` consumes processed text from `lar-docs/<ns>/processed/`.
  - Note: the processor uses MinIO root credentials today. The roadmap keeps that unchanged, and a scoped user is an open point.
- **Artifact record:**
```sql
CREATE TABLE lar.artifacts (
  id text PRIMARY KEY, ns text NOT NULL, kind text CHECK (kind IN ('lease','prescription','warranty','insurance_policy','id_document','contract','certificate','other')),
  title text NOT NULL, physical_location text,          -- "blue folder, office shelf 2"
  scan_ref text,                                        -- s3://lar-docs/<ns>/processed/...
  class text NOT NULL DEFAULT 'sensitive',
  dates jsonb NOT NULL,                                 -- {"issued":"…","expires":"…","renewal_notice_by":"…","lapse":"…"}
  status text CHECK (status IN ('proposed','active','retired')),
  confirmed_at timestamptz, created_at timestamptz DEFAULT now());
CREATE TABLE lar.artifact_events (id text PRIMARY KEY, artifact_id text REFERENCES lar.artifacts, kind text CHECK (kind IN
  ('renews','expires','lapses','notice_deadline','refill_due','review')), ns text NOT NULL, due_at timestamptz, lead_time_days int, calendar_ref text, state text);
ALTER TABLE lar.artifacts ENABLE ROW LEVEL SECURITY;  ALTER TABLE lar.artifact_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.artifacts USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
CREATE POLICY ns_isolation ON lar.artifact_events USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
- **Extraction:** a local model extracts the kind and dates. Every date is a **proposal** with a source snippet, and the owner confirms or edits it.
- **Calendar:** on confirmation, lifecycle events are written as proposed calendar entries through the calendar connector (`calendar.propose_slot`, §4, propose-never-book) and registered with the scheduler (14).
- **Reminders:** each reminder tells the owner *where the paper is* ("Lease renewal notice due 31 Jan. The lease is in the blue folder, office shelf 2"). Defaults: lead times lease 90 days, prescription 7, warranty 30.
- **Events:** `lar.artifact.captured|confirmed|reminder_due|retired`.

### 13.7 Item 62 — Fleeting-thought capture (slice S11.4, wave 5)
- **Inputs:** the PWA shortcut "Capture a thought" (text, voice via MediaRecorder, photo), a chat prefix `!c`, and the voice surface.
- **Storage:** raw intake goes to MinIO `lar-capture/<ns>/<yyyy>/<mm>/<ulid>.{txt,webm,jpg}` with a metadata row:
```sql
CREATE TABLE lar.captures (id text PRIMARY KEY, ns text NOT NULL, kind text CHECK (kind IN ('text','voice','photo')),
  object_ref text NOT NULL, created_at timestamptz NOT NULL, place_id text,  -- optional, only if 57 granted and owner kept the tag
  class text NOT NULL DEFAULT 'personal', transcript text,                     -- local whisper-class transcription only if owner enabled
  status text CHECK (status IN ('raw','promoted','deleted')), promoted_to text, key_id text NOT NULL);  -- per-record key (§10.3b)
ALTER TABLE lar.captures ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.captures USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns'));
```
- **No auto-organization:** no clustering, no tagging beyond the timestamp and the optional place, no embedding into memory and no use in drafts.
- **Surfacing:** only (a) when the owner asks ("what did I note about the grant?", a keyword or time search over captures) or (b) for a **related active task**, as a "you noted 2 things" chip with titles only, matched by a local, on-the-fly embedding that is not persisted.
- **Promotion:** the explicit actions "promote to memory", "promote to task", "use in this draft". Each one is the gate and emits `lar.capture.promoted`.
- **Clearance:** the class defaults to `personal` (53). Destination clearance for `lar-capture` is `lar-local` and `tailnet_surface` only, so a capture **never leaves the box** unless promoted.

### 13.8 Item 71 — External trigger monitoring (slice S11.7, wave 11)
- **Watchlist entry** (`lar.watchlist`, owner-editable, per namespace):
```json
{"id":"w_tax_zh_2026","ns":"sebastian","category":"tax|regulatory|insurance|visa_permit|school_calendar|other",
 "obligation":"Canton Zurich tax return 2026","sources":[{"url":"https://www.zh.ch/…","kind":"official","selector":"css:#deadline"},
 {"url":"https://…","kind":"secondary"}],"schedule":"P7D","impact_hint":"late fee and estimated assessment",
 "status":"proposed|active|paused","proposed_by":"lar|owner","confirmed_at":null}
```
- **Gate:** Lar may only *propose* entries (from deadlines it sees in mail, documents 54 or conversation). An entry is monitored only when `status=active`, which the owner sets.
- **Source check:**
  - run by the scheduler through `mcp_fetch`, or `mcp_playwright` for JS pages, under S2 policy: tool tier `read`, egress through `lar_egress` per item 35, the host allowlist taken from the entry;
  - result record: `{"check_id","entry_id","source_url","fetched_at","content_hash","extracted":{"deadline":"2027-03-31"},"changed":true,"content_trust":"untrusted"}`.
- **Truth filter (37):** a change is a claim. It needs **at least one independent source agreeing** (a different domain, or a second official channel) before it becomes a trigger. Otherwise a low-priority card asks the owner to verify.
- **Trigger event and task:**
  - `lar.watch.triggered {entry_id, claim_id, old, new, sources_agreeing, impact}`;
  - it creates a **draft-then-confirm task** (Vikunja via the existing tools as a proposal) with the impact ("deadline moved earlier by 14 days; you have a draft due…") and the source links.
- **Classification:** fetched public pages are `public`. The entry itself is `personal`.

### 13.9 Item 72 — Cold-start bootstrapping (slice S11.8, wave 12; parents: 26, 51)
**Division of labour (no duplicated specs):**
- **72 bootstraps the model**: interview, memory record zero, persona seed, graph starters, quiet-hours defaults.
- **26 owns the first-value UX and timer** (§9; the wizard calls 72 as one step).
- **51 owns source intake** (72 offers "import from…", which hands off to the 51 state machine).

**Interview** (about 15 minutes, skippable per section; each section writes *proposed* records):
| Section | Questions (examples) | Output |
|---|---|---|
| You | name forms, languages (65), work, timezone | identity record, language prefs |
| Rhythm | usual wake and sleep, focus hours | quiet-hours defaults (36), rhythm prior (64) |
| People | 5–10 key people, relation, how you address them | graph starters (19), register seeds |
| Priorities | what matters this quarter; what Lar must never do | standing decisions, draft values-file wording (45, owner edits) |
| Sources | which accounts to connect now | hand-off to 51, one by one |

- **Memory record zero:** `memory_records` row `kind='bootstrap'`, `lineage_id='bootstrap:<ns>'`, with `structured` holding the interview answers and the ids of all records it created. Version 1 is the first run, a re-interview creates version 2 with `supersedes`, and **rollback** (`POST /lar/v1/bootstrap/rollback {version}`) retracts every record created by later versions.
- **Gate:** all bootstrap-derived records stay `status='proposed'`, and `outward_use=false` is enforced by policy rule `bootstrap-unconfirmed-no-outward`, until the owner reviews a one-page "here is what I think I know" card and confirms (`lar.bootstrap.confirmed`). Internal use (scheduling suggestions shown to the owner) is allowed before then.

### 13.10 File-by-file delta (S11, plus S9.5)
| Path | Today | Change |
|---|---|---|
| `personal-assistant/lar/schemas/envelope.json` etc. | (CONTRACT.0) | `namespace` required; `sensitivity` gains `sensitive`; `privacy.tags`; attention, export-connector and capture schemas |
| `personal-assistant/lar/migrations/001b_namespaces.sql`, `016_classification.sql`, `017_sources.sql`, `018_artifacts.sql`, `019_captures.sql`, `020_watchlist.sql` (+ down, manifest) | absent | new |
| `lar-core/{namespaces,classify,redact,onboard_source,export,artifacts,capture,watch,bootstrap}.py` | absent | new |
| `personal-assistant/lar/clearance.yaml`, `personal-assistant/lar/values/` | absent | new, owner-owned (CODEOWNERS) |
| `docker-compose.yml` | — | `lar_sandbox` (profile `lar-sandbox`, no IP needed, internal network only) in the S11 region; `WATCH_BUCKETS` is unchanged (`lar-docs` holds ciphertext; see BUILD 54 in the S11.5/S11.6 prompt; v1.7 aligns this row) |
| `nginx/conf.d/default.conf` | — | `log_format lar_ident` with `$http_x_lar_identity` for the PWA block (S10 region coordination) |
| `host/floor/libexec/sessionwatch`, `host/floor/systemd/lar-floor-sessionwatch.{service,path}` | absent | new (S9.5) |
| `scripts/lar-minio-delivery-setup.sh` (S8.4) | planned | adds buckets `lar-docs`, `lar-capture`, `lar-export` (S8 region) |

### 13.11 Handoffs, events, risks
**Handoffs:**
- the router (S2 gateway, S5 route policy, S8 delivery) calls `classify.check(dest, spans)`;
- 37 receives `provenance_docked`;
- 26 calls 72 and 51;
- 52 import calls 51's re-auth path;
- 54 hands to 14 and the calendar connector;
- 71 hands to 37 and the Vikunja proposal;
- 58 RLS sits under everything.

**Events:** `lar.ns.*`, `lar.class.*`, `lar.onboard.source.*`, `lar.export.*`, `lar.artifact.*`, `lar.capture.*`, `lar.watch.*`, `lar.bootstrap.*`.

| Risk | Mitigation |
|---|---|
| A namespace bug leaks one person's memory to another | Postgres RLS plus a Qdrant collection per namespace; cross-ns integration test in every eval pass |
| Classifier misses a sensitive span | deterministic detectors first; max-of-signals; cloud default clearance `personal`; redaction re-hydrates locally |
| Sandbox test leaks credentials | no volumes, single-host egress, 60 s budget, credentials only in memory, wiped on REJECTED |
| Export archive stolen | age encryption, no credentials, signature check on import, connectors restored disabled |
| OCR date wrong produces a missed lease notice | dates are proposals with a source snippet; owner confirms |
| A watch source is spoofed or changed by an attacker | untrusted plus one independent source before a trigger; triggers are draft tasks only |
| Bootstrap guesses wrong | proposed-only; no outward use before confirmation; versioned rollback |

### 13.12 Cursor prompt — NS.1 namespaces + identity (item 58)
```text
Repo TechUties/LifeForge (section branch lar/s11-data). Read AGENTS.md. MIG.1, BUS.1, S1.1 merged. CONTRACT.0 (v1.5) froze the envelope with
a required "namespace" and ns columns for personal-state tables. Write only S11 owned paths (roadmap §17.1b); never commit to main/dev.
SOVEREIGNTY LOOP (hard rule): gate = per-namespace gates; cross-namespace or joint merges need approval of every affected person; profile
toggle re-authenticates (item 58). A capability without a gate fails the gate check. Keep item 58 "Why this exists".
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: migration 001b_namespaces.sql (+down, manifest) with lar.namespaces and lar.ns_sessions (ns NOT NULL + RLS using lar.ns_visible,
which BUS.1 already created in 001_bus.sql; v1.7: do not create, replace or re-point any function or policy); lar_core fills the setting
lar.ns_joint from lar.namespaces.principals per request (never from the client);
lar-core/namespaces.py: principal -> namespace from the verified X-Lar-Identity token (401 without; BUS.1 verifier), per-request SET lar.ns, joint namespace
membership + contributor tags, merge proposals requiring every affected person's confirm token, POST /lar/v1/ns/switch returning a re-auth
challenge (Pocket ID OIDC prompt=login or passkey), session-leak rule (>3 switches/10 min or overlap) -> lar.ns.session.suspicious + spool
record in /var/spool/lar-floor/inbox/; Qdrant helper creating lar_memory__<ns>; per-namespace values path personal-assistant/lar/values/.
ALSO (v1.5, v1.7): database role lar_backup per roadmap §2.4a (lar_app, lar_worker, lar_relay and lar.ensure_partitions() exist from BUS.1); values/<ns>.md loader with VALUES.md as the owner
alias; per-namespace overlays personal-assistant/lar/ns/<ns>/*.overlay.yaml and scripts/lar-overlay-check.py (overlays may only tighten);
policy match principal.is_ns_owner (§13.2a).
TESTS: RLS denies cross-ns reads; merge needs all parties; switch requires re-auth; leak rule fires.
DONE WHEN (static): RLS and role tests (§2.4a) on an ephemeral Postgres (or marked LIVE if unavailable); identity mapping tests including
an iss=owui token fixture and a rejected unsigned forwarded-header fixture; overlay check rejects a loosening overlay fixture; S4.1's migration can key memory tables by
ns from day one. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR into lar/s11-data: "NS.1: namespaces + identity".
```

### 13.13 Cursor prompt — S9.5 sessionwatch (item 58 leak signal on the floor channel)
```text
Repo TechUties/LifeForge (lar/s9-floor), S9.1 and NS.1 merged. Read AGENTS.md.
ITEM 0 FLOOR CHANNEL RULE: this slice adds an alert source to the floor channel for item 58; it only observes and alerts (severity alert,
never freeze), must not depend on Lar, and the live install is a parked human step. Keep item 58 "Why this exists". S9 owned paths only.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9): alert record schema (§11.3), digests.lock v2 format
(pulled + local lines, §11.3) and the backup manifest format (§10.3a); never edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**. VERIFY STATICALLY (§17.0 rule 7): bats in a container, systemd-analyze verify,
auditd rule parsing, --dry-run scenarios; live installs and drills go to the post-run list (§18.3).
BUILD: host/floor/libexec/sessionwatch (python stdlib): validate spool records from /var/spool/lar-floor/inbox/ and independently derive
the switch/overlap rule from the nginx access log (lar_ident format); append alerts to /var/log/lar-floor/alerts.jsonl (schema §11.3);
systemd .path + .service units; bats tests. DONE WHEN (static): systemd-analyze verify and bats pass.
PR: "S9.5: sessionwatch".
```

### 13.14 Cursor prompt — CL.1 data-classification layer (item 53)
```text
Repo TechUties/LifeForge (lar/s11-data), S2.1 (gateway policy), NS.1 merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = owner-owned clearance matrix (PR); only the owner declassifies; secret never leaves the box (item 53).
Keep item 53 "Why this exists". S11 owned paths only (gateway/route hooks via the handoff function S2/S5 call); never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: lar-core/classify.py (source defaults, deterministic detectors IBAN/Luhn/IDs/keys/health terms, lar-local classifier for ambiguous
spans, max wins), redact.py (stable placeholders per conversation, local re-hydration), personal-assistant/lar/clearance.yaml template,
check(dest, spans) used by mcp_gateway before external calls and by route policy; truth-filter docking rule (sens_rate) emitting
lar.class.provenance_docked; migration 016_classification.sql; eval cases for redaction and blocking.
ALSO (v1.5, corrected in v1.7): add lar-core/stages/s11_clearance.py (STAGE slot "clearance", impl classify.check; §2.3a stage registry),
loaded at startup behind both llm.call() and /lar/v1/route/check, so Open WebUI traffic through the LiteLLM hook gets the same
clearance. Do not edit litellm/**, llm.py or route_check.py (S1 and platform paths); both already resolve stages.get("clearance").
DONE WHEN (static): secret never reaches a non-local destination in tests; cloud routes see placeholders only; llm.call() and route/check (the hook's
endpoint) both call classify.check (contract test against the registered stage; tests/contracts/test_stage_loading.py passes once the coordinator sets expected: lar-core/stages/s11_clearance.py). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "CL.1: data classification".
```

### 13.15 Cursor prompt — S11.3 conversational source onboarding (item 51) and S11.4 fleeting capture (item 62)
```text
Repo TechUties/LifeForge (lar/s11-data), S2.2 (connectors), CL.1, NS.1 merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): 51 gate = nothing stored until the owner confirms the proposed connector + tier; 62 gate = captures never
leave the box or enter a draft without explicit promotion. Keep items 51/62 "Why this exists". S11 owned paths only; never commit to
main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD 51: lar-core/onboard_source.py state machine (§13.4), credential form endpoint (memory-only, per-attempt key), lar_sandbox compose
service (profile lar-sandbox, no volumes, x-lar-egress anchor from CONTRACT.0 (frozen settings incl. the proxy-env.sh wrapper), only on the internal lar_egress_net, cap_drop NET_RAW,
192 MB per §10.3c, 60 s; single-host allowlist in lar_egress), scope review card, proposed manifest
(tier read|propose only), commit to registry as draft PR for new templates; migration 017_sources.sql.
BUILD 62 (v1.7: if the lar-capture bucket does not exist yet, capture stays disabled with one needs_you card naming the human step L-S8.4;
the bucket is created only by S8.4's owner-run setup script): lar-core/capture.py, MinIO lar-capture/<ns>/... (objects encrypted client-side with a per-record key; transcript
encrypted with the same key; lar.captures.key_id, §10.3b), lar.captures (migration 019), PWA capture shortcut endpoints, search-on-ask,
related-task chip with non-persisted local embedding, promotion actions emitting lar.capture.promoted; clearance local/tailnet only.
ALSO (v1.5): Credentials are stored only in lar.secrets (§10.4a, built by BUS.1), never in .env; templates instantiated with
schema-validated parameters activate without a new PR (item 4 gate), new tool types go to a draft PR.
DONE WHEN (static): a fixture portal goes REQUESTED -> STORED only after confirm; credentials land only in lar.secrets (never .env);
REJECTED wipes everything; captures never appear in drafts unpromoted. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. A compose test asserts lar_sandbox carries the x-lar-egress anchor and no ai_network; erasing a capture shreds its key so the fixture object and transcript can no longer be decrypted.
PRs: "S11.3: conversational source onboarding", "S11.4: fleeting capture".
```

### 13.16 Cursor prompt — S11.5 export (52), S11.6 physical documents (54)
```text
Repo TechUties/LifeForge (lar/s11-data), S11.3, S4.1, S4.3, S2.2 (calendar.propose_slot) merged; S5.1 (same wave as S11.5) is needed
only by S11.6 in wave 7. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): 52 gate = owner-triggered export/import, imported connectors disabled until re-auth + tier re-confirm; 54 gate
= artifact records and dates active only after confirmation. Keep items 52/54 "Why this exists". S11 owned paths only.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD 52: lar-core/export.py producing lar-export/1 (§13.5) with connectors/manifests.jsonl (lar://schemas/export-connector/1),
age encryption, witness-key signature through the frozen stage slot witness_sign (§2.3a, v1.7; placeholder refuses, so no unsigned
export is ever written before S13.3 lands; contract fake in tests), import into an empty namespace, restore card.
BUILD 54 (v1.7: never create the bucket; if lar-docs is missing, the feature stays disabled with a needs_you card naming L-S8.4): bucket lar-docs (objects encrypted client-side with a per-record key, §10.3b; NOT added to WATCH_BUCKETS, because
tika_minio_processor would see only ciphertext: lar-core/artifacts.py sends the decrypted bytes to tika over HTTP in memory and stores the
extracted text encrypted), lar-core/artifacts.py (extraction proposals, lar.artifacts,
lar.artifact_events, migration 018), calendar proposals, scheduler registration, reminders with physical location.
DONE WHEN (static): round-trip export/import in tests with no credentials in the archive and erased ids excluded; the lease fixture yields a
confirmed renewal reminder. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PRs: "S11.5: portable export with connector manifest", "S11.6: physical document lifecycle".
```

### 13.17 Cursor prompt — S11.7 external trigger monitoring (71) and S11.8 cold-start bootstrapping (72)
```text
Repo TechUties/LifeForge (lar/s11-data), S4.2 (truth filter), S8.5 (egress), S11.3 merged; S7.1 (onboarding wizard, same wave 11)
is needed only by S11.8 in wave 12. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): 71 gate = Lar proposes watchlist entries, monitors only confirmed ones, triggers become draft tasks; 72 gate =
no outward use of bootstrap records until the owner confirms the initial model. 72's parents are 26 (first-value UX, §9) and 51 (source
intake, §13.4): call them, do not re-implement them. Keep items 71/72 "Why this exists". S11 owned paths only.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD 71: lar.watchlist (migration 020), scheduler-run checks through mcp_fetch/mcp_playwright under policy tier read and lar_egress host
allowlist, check records, truth-filter claim with >= 1 independent agreeing source, lar.watch.triggered -> Vikunja task proposal with impact.
BUILD 72: lar-core/bootstrap.py interview sections (§13.9), memory record zero (kind bootstrap, versioned, rollback endpoint), policy rule
bootstrap-unconfirmed-no-outward, review card, hooks: 26 wizard step, 51 import hand-off.
DONE WHEN (static): an unverified source change never creates a task; bootstrap rollback retracts later records; an outward draft is blocked
before confirm. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PRs: "S11.7: external trigger monitoring", "S11.8: cold-start bootstrapping".
```

---

## 14. Section 12 — Resilience: graceful degradation and the shutdown ritual (items 59, 60)

> **Merged system: resilience (59 + 60 + 31 + 38).** Self-health (31) and budget pacing (38) detect pressure. Degradation (59) sheds load in an owner-set order. The shutdown ritual (60) is the extreme case: shed everything safely, write it down, and resume on purpose. All three write to the activity log, so the owner sees what Lar gave up and why.

### 14.1 What exists (verified in dev @ 922c311)
- **Container stops:** containers stop on `docker compose down`, sending SIGTERM with a 10 s default grace period. No service defines `stop_grace_period` for Lar (Lar services are new) [V for compose defaults].
- **Workers:** `langgraph-supervisor` and `mcp-gateway` are FastAPI/uvicorn apps. Uvicorn handles SIGTERM with a graceful shutdown [V code layout; U per pinned version].
- **Host units:** the floor puts host units under systemd (item 49). `lar_core` stays in compose.

### 14.2 Item 59 — Graceful degradation under overload (slice S12.2, wave 9)
**Policy** `personal-assistant/lar/shedding.yaml`, owner-edited by PR:
```yaml
version: 1
triggers:                       # any trigger -> level up; hysteresis: drop a level only after 10 min below the lower bound
  cpu:    {raise: 0.85, lower: 0.65, window_s: 60}     # host CPU from lar.health_samples (31)
  ram:    {raise: 0.90, lower: 0.75, window_s: 60}
  budget: {raise_pace: 1.5, lower_pace: 1.1}           # pacing ratio from item 38
order:                          # shed top to bottom; each level includes the previous ones
  - level: 1
    shed: [deep_work_background_passes, self_critique_extra_rounds, shadow_evals, selfimprove_mining]
  - level: 2
    shed: [non_urgent_notifications, digest_generation, place_inference, rhythm_recompute]
  - level: 3
    shed: [parallel_subagents, prefetch, speculative_quick_lane]
never_shed: [conversation_loop, human_gates, proposals, confirm_tokens, attention_queue, activity_log, bus_relay, floor_spool, canary_echo]
```
- **Mechanism:** `lar-core/loadshed.py` evaluates triggers every 15 s and publishes `load_level` 0–3 on the bus. Consumers check `loadshed.allowed(task_class)` before starting work.
  - Paused deep-work jobs checkpoint (same mechanism as 60) and resume when the level drops.
  - Shed notifications are queued, not dropped (attention queue, 70).
- **Activity log:** every level change writes a row and an event: `lar.ops.load.shed {level, trigger, value, shed: [...], paused_jobs: n}`, and `lar.ops.load.restored`. Plain language: "Under memory pressure (92 %), I paused 2 background deep-work passes and held 4 non-urgent notifications."
- **Gate:** the policy file. Lar may *propose* a policy change (a draft PR) after repeated shedding, never apply one. The `never_shed` list is validated in CI: it must contain `human_gates`, `conversation_loop` and `proposals`.

### 14.3 Item 60 — Shutdown and handoff ritual (slice S12.1, wave 7)
- **Compose:** `lar_core` gets `stop_grace_period: 90s` and `init: true`. A host-side `lar-shutdown.service` (systemd, `Before=docker.service`, `ExecStop=/usr/local/libexec/lar/lar-shutdown-hook`; installing it is a parked human step) calls `POST /lar/v1/ops/shutdown` before Docker stops containers on a host shutdown. That buys more than the default 10 s.
- **Ritual on SIGTERM or the shutdown call** (`lar-core/ritual.py`):
  1. **Stop intake:** reject new turns with "shutting down; your message is queued" and close new scheduler leases.
  2. **In-flight tasks:** each one either finishes, if expected under 20 s and not commit-class, or is **safely paused**: deep-work jobs checkpoint their draft and plan step; tool calls in flight are cancelled where `cancellable`, else awaited to the grace deadline; **proposals are never executed during shutdown**.
  3. **Flush the bus:** the outbox relay drains to `lar_bus` (`XADD` acked), and the Postgres outbox is confirmed empty or its remaining ids are recorded.
  4. **Scheduler checkpoint:** the queue (pending, leased, retry) is serialized to `lar.scheduler_checkpoints` with the next due times.
  5. **Handoff note:** written to Postgres and to `/data/lar/handoff/<ts>.json`, so a fallback copy exists if the DB is down.
  6. **Audit entry:** activity row `kind=shutdown` plus event `lar.ops.shutdown.completed`.
- **Handoff note schema** (`lar://schemas/handoff/1`):
```json
{"id":"ho_01J…","ns_scope":["sebastian","joint:household"],"started_at":"…","completed_at":"…","reason":"SIGTERM|host_shutdown|update|oom|floor_freeze|crash",
 "clean":true,"bus":{"outbox_pending":0,"last_event_id":"01J…"},"scheduler_checkpoint_id":"sc_01J…",
 "threads":[{"thread_id":"t_…","ns":"sebastian","kind":"deep_work|conversation|tool_call|watch_check|onboarding",
   "state":"paused|finished|cancelled","summary":"Grant draft: section 3 half revised; waiting on budget numbers",
   "resume_hint":"resume at plan step 4","commit_class":false}],
 "mid_thought":"Was comparing two venues for Saturday; cheaper one had no availability confirmation yet."}
```
- **Boot:** before accepting turns, `lar_core` reads the newest handoff note.
  - **Unclean** (no note, or `clean:false`): reconstruct from the scheduler checkpoint, the outbox and the activity log, and mark `reason: crash`.
  - For each thread it decides **resume** or **abandon**, with a one-line reason:
    - resume if still valid (deadline not passed, inputs unchanged, not commit-class);
    - abandon if stale, superseded or past its deadline;
    - **commit-class work never auto-resumes past its gate**: it returns as an open proposal.
  - Events: `lar.ops.boot.resumed|abandoned {thread_id, reason_code}`.
- **Gate:** the first card after boot is "While I was down", which lists every resume or abandon with its reason. The owner can flip any decision (resume an abandoned thread, abandon a resumed one). There are no silent restarts: the activity log shows `shutdown → boot`, with the gap length.

### 14.4 File-by-file delta (S12)
| Path | Today | Change |
|---|---|---|
| `lar-core/{loadshed,ritual}.py` | absent | new |
| `personal-assistant/lar/shedding.yaml` | absent | new, owner-owned |
| `personal-assistant/lar/migrations/021_resilience.sql` | absent | `lar.scheduler_checkpoints`, `lar.handoff_notes` (+ down, manifest) |
| `compose/lar/s12.yml` (v1.7) | — | `lar_core`: `stop_grace_period: 90s`, `init: true`, volume `lar_handoff:/data/lar/handoff` |
| `host/systemd/lar-shutdown.service`, `host/libexec/lar-shutdown-hook` | absent | new (S8 host path, S12 author via a coordinated region; installing it is a human step) |

### 14.5 Handoffs, events, risks
**Handoffs:**
- 31 health samples and 38 pacing feed `loadshed`;
- 16 deep work and 14 scheduler expose `pause()`/`checkpoint()`;
- 70 attention receives held notifications;
- the activity log (23) renders both items.

**Events:** `lar.ops.load.*`, `lar.ops.shutdown.*`, `lar.ops.boot.*`.

| Risk | Mitigation |
|---|---|
| Grace period too short on host shutdown | the host hook calls the ritual before docker stops; 90 s grace; the file fallback for the note |
| A gate shed under load | `never_shed` validated in CI; gates run in the conversation loop process |
| Resume replays a commit | commit-class threads return only as proposals; idempotency keys on every tool call |
| Flapping between levels | hysteresis (10 min below the lower bound) |

### 14.6 Cursor prompt — S12.1 shutdown and handoff ritual (item 60)
```text
Repo TechUties/LifeForge (section branch lar/s12-resilience). Read AGENTS.md. BUS.1 (outbox relay), S5.1 (scheduler), S5.2 (deep work)
and S6.1 (activity) merged.
SOVEREIGNTY LOOP (hard rule): gate = boot-time review of the handoff note; commit-class work never resumes past its gate (item 60). A
capability without a gate fails the gate check. Keep item 60 "Why this exists". S12 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: lar-core/ritual.py: SIGTERM + POST /lar/v1/ops/shutdown handler running stop-intake, finish/pause, bus flush, scheduler checkpoint,
handoff note (lar://schemas/handoff/1) to DB and /data/lar/handoff, activity entry; boot reader deciding resume/abandon with one-line
reasons and the "While I was down" card; migration 021_resilience.sql; compose stop_grace_period 90s + init + the lar_handoff volume for lar_core in compose/lar/s12.yml (v1.7 override file; lar_core is a
platform service);
host/systemd/lar-shutdown.service + hook (PARK install).
ALSO (v1.5): handoff reason enum includes floor_freeze and crash; the ritual echoes every pending canary token before exit (§11.3);
freeze (SIGKILL) skips the ritual and the next boot reconstructs with reason floor_freeze.
TESTS: kill during deep work resumes at the right step; commit-class returns
as proposal; unclean boot reconstructs.
DONE WHEN (static): kill-during-deep-work fixture resumes at the right plan step; commit-class threads return as proposals; an unclean-boot
fixture reconstructs with reason crash and a freeze fixture with reason floor_freeze; the ritual echoes pending canaries before exit;
systemd-analyze verify on lar-shutdown.service. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. LIVE (§18.3 L-S12.1): a real host shutdown.
PR into lar/s12-resilience: "S12.1: shutdown and handoff ritual".
```

### 14.7 Cursor prompt — S12.2 graceful degradation (item 59)
```text
Repo TechUties/LifeForge (lar/s12-resilience), S12.1, S8.1 (health samples), S5.1 (budget pacing) merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = owner-edited shedding policy (PR); gates and the conversation loop are never shed (item 59). Keep item
59 "Why this exists". S12 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: personal-assistant/lar/shedding.yaml template; lar-core/loadshed.py (triggers, hysteresis, levels, allowed(task_class)); consumer
hooks in deep work, notifier, sub-agent pool; held notifications to the attention queue; lar.ops.load.shed/restored + activity rows;
CI check that never_shed contains human_gates, conversation_loop, proposals. DONE WHEN (static): synthetic CPU/RAM/budget traces shed in
order and restore with hysteresis; never_shed members (incl. canary_echo and attention_queue) are never shed.
PR: "S12.2: graceful degradation".
```

---

## 15. Section 13 — Judgment and reflection: corrections, prep, rhythm, language, witness, simulation, road not taken, semantic diffs (items 61, 63, 64, 65, 66, 67, 68, 69)

> **Merged system: the decision record (32 + 66 + 67 + 68).** Before a commitment, simulation (67) shows the branches. Dissent (32) records disagreement once. The witness (66) records what was known, recommended, chosen and objected to. The road-not-taken journal (68) keeps the alternatives that lost and the condition that would reopen them. All four share `decision_id`. **Merged system: drafting (12 + 20 + 61 + 69 + 65).** Corrections (61) and edits (12) teach, self-critique (20) revises, semantic diffs (69) show what changed in meaning, and cross-lingual coherence (65) keeps the register across languages.

### 15.1 Item 61 — Real-time correction learning (slice S13.1, wave 6)
- **Detection:** the turn classifier flags a correction ("no, it's Thursday", "not Anna, Anne", "don't cc him") by pattern plus a local model, with the target span (fact, preference, person, instruction).
- **Immediate effect:** the corrected value replaces the old one in the **working context** of the current conversation at once (the context assembler applies `overrides[]`).
- **Gate:** before any *action* that depends on the corrected value, Lar asks a **one-word confirmation**: "Thursday the 10th, right?" → "yes". Pure conversation continues without waiting.
- **Persistence:** on confirmation a memory delta is written with **versioned supersession** (§6, item 11):
  - the new record has `source.type='chat'`, `authority='owner_stated'` and `supersedes=<old id>`;
  - the old record moves to `status='superseded'`;
  - if no memory record existed, a new `fact` or `preference` is created as `proposed` → `active`.
- **Schema:** `{"correction_id","ns","turn_id","target":{"kind":"fact","record_id":"m_…","field":"date"},"old":"Wed 9","new":"Thu 10","confirmed":true,"memory_record_id":"m_…v3"}`.
- **Events:** `lar.memory.correction.applied|confirmed|reverted`. A revert restores the previous version through supersession, and nothing is deleted.
- **Link to 12:** repeated corrections of the same kind become a lesson candidate (edits teach).

### 15.2 Item 63 — High-stakes conversation prep (slice S13.7, wave 9)
- **Event types that trigger prep:** `interview`, `salary_negotiation`, `medical_appointment`, `contract_negotiation`, plus owner-defined types. Detection uses calendar titles and descriptions (propose card: "Prepare for this?"), or the owner asks.
- **Dossier schema** (`lar://schemas/prep_dossier/1`), stored in the review folder `kb-private/lar/prep/<ns>/<event>/`:
```json
{"dossier_id":"pd_01J…","ns":"sebastian","event":{"type":"salary_negotiation","when":"2026-12-12T09:00:00Z","with":["person:hr_lead"]},
 "known":[{"claim":"Current salary CHF …","source":"memory:m_…","confidence":0.9}],
 "unknown":[{"question":"Budget band for the role","how_to_learn":"ask HR directly; public salary survey"}],
 "likely_questions":[{"q":"What are your expectations?","suggested_answer_points":["anchor at …","cite scope increase"]}],
 "positions":[{"topic":"base salary","position":"CHF X","fallback_range":["CHF Y","CHF Z"],"walk_away":"below CHF Y without title change",
   "documented_in":"memory:standing_decision:m_…"}],
 "risks":["deadline pressure on signing"],"simulation_ref":"sim_01J…",
 "debrief_prompt":["What was offered?","What surprised you?","What did you concede?","Next step and date?"],
 "class":"sensitive","status":"draft|confirmed"}
```
- **Routing:** medical dossiers are classified `sensitive` and routed local or redacted per 53.
- **Rules:**
  - draft-then-confirm (24);
  - **Lar never attends, joins, records or speaks** in the conversation, and the authorship boundary (41) forbids messages in shared threads about it;
  - the **debrief is only owner-initiated** ("debrief my salary talk"), and its answers become proposed memory records.
- **Events:** `lar.prep.dossier_drafted|dossier_confirmed|debrief_recorded`.

### 15.3 Item 64 — Energy and productivity rhythm modeling (slice S13.2, wave 8)
- **Signals, from the owner's own writing only** (their sent messages, chat turns, edits; never other people's text, never keystrokes outside Lar):
  - message length (median chars per hour-of-week);
  - decision speed (time from a proposal shown to a decision);
  - error rate (self-corrections and typo-correction rate in owner turns);
  - response latency to `needs_you` cards.
- **Model:** per namespace, a 7×24 grid of `focus_score` (z-scored composite with weights 0.3 length, 0.3 decision speed, 0.4 inverse error rate), shrunk towards the bootstrap prior (72) with a Bayesian update (prior weight 20 observations per cell). Bands: `high_focus`, `steady`, `low`.
- **Cold start (v1.5):** S13.2 (wave 8) runs before bootstrapping (72, wave 12). Until a bootstrap prior exists the prior is uniform (`focus_score` 0 in every cell), and no monthly suggestion is made before 4 weeks of own-writing data.
- **Visible and editable:** a heatmap in settings. The owner can paint cells ("Mornings are my best time, whatever the data says"), and owner edits are hard constraints.
- **Monthly observation, not a command:** the monthly card reads like "Your decisions are fastest Tue–Thu 09–12; want deep-work blocks there?". Accepting creates proposals (14/16), and nothing changes without confirmation.
- **Feeds:** circadian (36, phase weights), scheduler (14, interrupt cost +0.2 in `high_focus`), deep work (16, preferred windows) and attention (70).
- **Events:** `lar.rhythm.observed|edited|suggestion`.

### 15.4 Item 65 — Cross-lingual coherence (slice S13.5, wave 8)
- **Language-independent model:**
  - memory statements are stored with `lang` and an `intent` form (normalized English gloss plus structured fields), and retrieval uses a multilingual embedding [U: choose a local multilingual model within the Ollama 2 GB limit, or run it in-process in lar_core];
  - persona register vectors (formality, warmth, directness, brevity) are language-neutral numbers;
  - per-language realization rules map them, for example DE formality → Sie/du, EN formality → titles and contractions.
- **Draft language choice:** `lang = override ?? relationship_edge.preferred_lang ?? last_owner_sent_lang_to_person ?? thread_lang`. The **chosen language is shown on every outward draft** ("Deutsch · Sie"). One tap switches it, and Lar regenerates from intent rather than translating the text.
- **Translate intent:** drafts are generated from the intent plan plus register, never by translating a finished draft word for word.
- **Eval:** `evals/register_parity.jsonl` holds paired DE/EN scenarios per relationship type. The scorer (local model as judge plus rule checks for Sie/du, salutations and length ratio) requires a register-vector distance of at most 0.1 between the DE and EN realizations and correct T-V form. This gate blocks persona changes.
- **Events:** `lar.lang.draft_language_chosen|override`.

### 15.5 Item 66 — Accountable witness (slice S13.3, wave 8)
- **Opt-in per decision category:** `witness_categories: [financial>1000, medical, legal, employment, housing]` in namespace settings. Only decisions in opted-in categories are witnessed.
- **Record** (`lar://schemas/witness/1`), built from the activity log (23), dissent records (32), simulation runs (67) and bus events:
```json
{"witness_id":"wr_01J…","ns":"sebastian","decision_id":"d_01J…","category":"employment","decided_at":"…",
 "information_available":[{"ref":"event:01J…","summary":"offer letter v2","class":"sensitive","sha256":"…"}],
 "recommendation":{"by":"lar","text":"Ask for written title change before signing","confidence":"medium","ref":"activity:…"},
 "dissent":[{"dissent_id":"ds_…","raised":true,"owner_choice":"proceed"}],
 "simulation_ref":"sim_01J…","choice":{"by":"owner","text":"Signed with verbal promise","ref":"proposal:…"},
 "road_not_taken_refs":["rn_01J…"],"prev_hash":"sha256:…","hash":"sha256:…"}
```
- **Signing (specified):**
  - **Per record:** an Ed25519 signature with a **separate per-namespace owner witness key** (minisign format). The floor key (47) is *not* used to sign Lar content, because the floor must stay independent of Lar.
  - **Key custody:** the witness key lives on the host, readable only by a dedicated user `lar-witness`. `lar_core` requests a signature through the tier-1 wrapper `lar-witness-sign` (item 30 privilege model; the wrapper is rate-limited to 60 signatures per hour, signs only records whose hash chain extends the last anchored head, and logs every signature to a root-owned file; residual risk: a compromised `lar_core` can obtain signatures on false records until the next anchor and owner review, stated in the threat model) and cannot read the key. Every signing is an activity row.
  - **Hash chain:** records chain per namespace through `prev_hash`.
  - **Daily anchor:** the floor's signer additionally signs the **chain head hash**. It reads one hash value per namespace and no content, so it adds no new floor capability and keeps 46–49 the only ungated components. **v1.8 mechanism (built by S9.2, wave 5, before S13.3 in wave 9):**
    - *Head copy:* after every signature, the wrapper `lar-witness-sign` (S13.3, running as `lar-witness`) writes `/var/lib/lar-witness/head/<ns>.json` = `{"ns", "seq", "head_hash": "sha256:<64 hex>", "ts"}`. The file is owned by `lar-witness`, mode 0644, and not writable by `lar` or any container.
    - *Anchor job:* `host/floor/systemd/lar-floor-witness-anchor.{service,timer}` (daily 03:15 Europe/Zurich, `Persistent=true`, root, `Before=docker.service`, no Docker dependency) runs `host/floor/libexec/witness-anchor.sh`. For each head file that matches the fixed format, it signs `ns|seq|head_hash|ts` with the floor anchor key `/etc/lar-floor/anchor.key` (minisign, root 0400, generated at the console by `lar-floor anchor-keygen`, human step L-S9; public key `/etc/lar-floor/anchor.pub`, 0644). It appends `{ts, ns, seq, head_hash, sig}` to `/var/lib/lar-floor/witness/anchors.jsonl` (root, 0644, append-only).
    - **v1.9, stalled anchor:** on each run the job also alerts `witness_anchor_stale` when a head file's `ts` is more than 26 h newer than that namespace's last anchor (for example a missing key or a failed signature). The service has `OnFailure=` a one-shot unit that writes the same alert record. Lar mirrors both as `floor_alert` (§11.3), so a failing job is visible. This bounds the residual "false records until the next anchor". Residual: a timer disabled by root is a host compromise, which is item 47's job; it is not detected here.
    - With no head files (S13.3 not landed, or no opt-ins), it writes nothing and exits 0. A head whose `seq` goes backwards, or whose hash changes at the same `seq`, raises an alert record (`witness_head_regressed`; no freeze).
    - *Reference for the wrapper:* `lar-witness-sign` signs a record only if its `prev_hash` equals the hash it last signed for that namespace (its own root-owned log), and the last anchored head for the namespace in `anchors.jsonl`, verified with `anchor.pub`, appears in that log. Before the first anchor of a namespace exists, it signs and marks the entry `unanchored`. Exports include the matching `anchors.jsonl` lines and `anchor.pub`.
    - The head-copy and anchor-record formats are frozen in CONTRACT.0 (§19). This attests the chain existed unaltered at that time without the floor trusting its content.
- **Retrieval:** `GET /lar/v1/witness/{id}` and `POST /lar/v1/witness/export {ids|range}`, which returns a JSON bundle plus `.minisig` files plus the anchor signatures. Both are **namespace-owner only**, with no admin bypass and no joint-namespace access unless all members opt in.
- **Events:** `lar.witness.recorded|exported`.

### 15.6 Item 67 — Scenario simulation before commitment (slice S13.6, wave 9)
- **Triggers:** proposals of plan types `financial_commitment`, `contract_sign`, `job_change`, `large_purchase`, `travel_booking`, `schedule_overhaul`, or any proposal with an estimated impact over the owner-set threshold. The owner can always ask ("what if…").
- **Request schema:**
```json
{"sim_id":"sim_01J…","ns":"sebastian","plan":{"type":"contract_sign","summary":"Sign 24-month lease at CHF 2,400","proposal_id":"p_…"},
 "inputs":[{"ref":"memory:m_…","class":"personal"},{"ref":"artifact:a_…","class":"sensitive"}],
 "route":"lar-local","max_branches":3,"horizon":"P24M"}
```
- **Inputs respect clearance (53):** `sensitive` inputs force a local route or are redacted, and `secret` inputs are always local.
- **Result schema:**
```json
{"sim_id":"sim_01J…","branches":[{"label":"likely","p":0.6,"narrative":"…","key_assumptions":["income stable"],"impact":{"cash_chf":-57600}},
  {"label":"alternative","p":0.3,"narrative":"…"},{"label":"worst","p":0.1,"narrative":"job loss month 8; break fee 3 months",
  "impact":{"cash_chf":-7200},"mitigations":["negotiate break clause"]}],
 "worst_branch_index":2,"assumptions_unverified":["break fee amount"],"confidence":"low|medium|high"}
```
- **Card:** type `simulation`, attached to the proposal. It shows 2–3 branches and **always the worst branch** with mitigations. Actions: Dismiss or "Add to dissent/notes". The card has **no Apply action**.
- **Rules:** advisory only, never auto-applied. Every run is logged in the activity log with its inputs (refs and classes, not content).
- **With dissent (32):** if the worst branch exceeds the owner's risk tolerance record, the simulation becomes evidence in the one-shot dissent. It never creates a second dissent.
- **With urgency override (33):** under an active hard-deadline override, simulation runs only if it completes within the dispatcher budget; otherwise it is skipped and recorded as `skipped_urgency` for the post-send review.
- **Events:** `lar.sim.requested|completed|dismissed`.

### 15.7 Item 68 — The road not taken (slice S13.8, wave 12)
- **Entry schema** (`lar.road_not_taken`, per namespace):
```json
{"entry_id":"rn_01J…","ns":"sebastian","decision_id":"d_01J…","alternative":"Stay at current employer with counter-offer",
 "why_it_lost":"Counter-offer did not change scope; growth capped","considered_seriously_because":"10% raise offered",
 "reopen_trigger":{"kind":"condition","expr":"memory.fact('employer.role_scope') changes OR date >= '2027-06-01'",
   "watch":{"source":"memory|calendar|watchlist:w_…","check":"P7D"}},
 "flagged_by":"owner|lar","confirmed_at":"…","links":{"witness":"wr_01J…","dissent":"ds_…","simulation":"sim_01J…"},"class":"personal"}
```
- **Creation:**
  - the owner flags it ("journal this"), or
  - Lar flags it as a **proposal the owner confirms** (offered when a decision had two or more seriously discussed options, or after a dissent).

  **Nothing is inferred silently.**
- **Trigger evaluation:**
  - the scheduler registers each `reopen_trigger` as a watch: memory-change subscriptions on `lar.memory.record.*`, date checks, or watchlist entries (71);
  - when the condition holds, a **reopen card** appears ("Six months ago you rejected X because Y. Y has changed: …"), with Dismiss, Snooze or Reopen. Reopen starts a new decision and links the old entry.
- **Prevents re-litigation:** when a new conversation reopens a settled question, Lar shows the entry and its reason once ("You decided this on 4 Dec: …; the trigger hasn't fired").
- **Read and erase:** the namespace owner only. **Erasure is a hard delete:** the row and its search index entries are removed, and only a **tombstone event** remains: `lar.road.erased {entry_id, erased_at, by}`, with no content.
  - This is a deliberate exception to supersession (which keeps history), because the journal is the owner's private reflection.
  - Witness records (66) keep only the `entry_id` reference, which then resolves to "erased by owner".
- **v1.5 erasure across append-only stores:** the entry's content fields are stored encrypted with a per-entry key in `lar.shred_keys`; erase deletes the key (crypto-shred), the row, Qdrant points and MinIO versions, then emits the tombstone. Events, activity, Redis and snapshots only ever hold ids or ciphertext (§10.3b), so the `events_append_only` invariant stays intact and nothing readable survives. Key backups expire after 7 days, so erasure reaches restic backups within 7 days (stated in the erasure confirmation). Exports made before the erasure are owner-held and listed in the confirmation.
- **Inverse of 66:** the witness keeps what was chosen, and the journal keeps what was not.
- **Events:** `lar.road.flag_proposed|recorded|reopen_triggered|erased`.

### 15.8 Item 69 — Semantic diffing of drafts (slice S13.4, wave 8)
- **Claim extraction:** each draft revision is split into claims: atomic propositions with `type` (fact, commitment, request, opinion, number) and `strength` (hedged < plain < emphatic). A local model does the extraction, with rules for numbers and dates.
- **Alignment:** claims are aligned between revision n−1 and n by embedding similarity (≥ 0.8) plus entity overlap.
- **Diff schema** (`lar://schemas/semantic_diff/1`):
```json
{"diff_id":"sd_01J…","draft_id":"dw_01J…","from_rev":3,"to_rev":4,
 "changes":[{"change_id":"c1","op":"added","claim":"We will deliver the pilot by March","type":"commitment",
   "maps_to":[{"kind":"requirement","ref":"req:brief#3"},{"kind":"feedback","ref":"edit:e_01J… (item 12)"}]},
  {"change_id":"c2","op":"softened","before":"This will cut costs by 30%","after":"This could cut costs by up to 30%",
   "strength":{"from":"emphatic","to":"hedged"},"maps_to":[{"kind":"critique","ref":"crit:cr_… (item 20)"}]},
  {"change_id":"c3","op":"removed","claim":"Competitor X failed","maps_to":[]}],
 "unmapped_changes":["c3"]}
```
- **Mapping:**
  - every change is mapped to a requirement (deep-work plan, 16), an owner edit or lesson (12), or a self-critique point (20);
  - **unmapped changes are flagged**, because a change nobody asked for is the one to review first.
- **Per-change accept API:**
  - `POST /lar/v1/drafts/{draft_id}/diffs/{diff_id}/changes/{change_id} {"decision":"accept|reject"}`;
  - a rejected change is reverted in the next revision, and the rejection feeds item 12 as an edit signal.
- **Gate:** every revised draft in the review folder carries its diff (`<draft>.diff.json` plus a rendered view). The draft cannot be marked final while changes are undecided, unless the owner chooses "accept all".
- **Events:** `lar.draft.diff.computed|change_accepted|change_rejected`.

### 15.9 File-by-file delta (S13)
| Path | Today | Change |
|---|---|---|
| `lar-core/{correction,prep,rhythm,lang,witness,simulate,road,semdiff}.py` | absent | new |
| `personal-assistant/lar/migrations/022_reflection.sql` | absent | `lar.corrections`, `lar.prep_dossiers`, `lar.rhythm_cells`, `lar.witness_records`, `lar.simulations`, `lar.road_not_taken`, `lar.semantic_diffs` (+ down, manifest; all `ns`-keyed, RLS) |
| `host/libexec/lar-witness-sign`, `host/sudoers/50-lar` entry | absent | tier-1 wrapper (S8 host paths, coordinated); key generation is a parked human step |
| `host/floor/systemd/lar-floor-witness-anchor.{service,timer}`, `host/floor/libexec/witness-anchor.sh` | absent | daily chain-head signature; v1.8: built by S9.2 (wave 5); S13.3 writes the head copy |
| `personal-assistant/lar/evals/{register_parity,semdiff,simulation_clearance}.jsonl` | absent | new (merged via the S5 harness owner) |

### 15.10 Handoffs, events, risks
**Handoffs:**
- 61 → 11/12 (supersession, lessons);
- 63 → 24/41/67;
- 64 → 14/16/36/70;
- 65 → 19 register composition;
- 66 ← 23/32/67, with export via 52's age wrapper;
- 67 → 32 evidence, 33 skip rule;
- 68 → scheduler watches and 71 entries;
- 69 ← 12/16/20.

**Events:** `lar.memory.correction.*`, `lar.prep.*`, `lar.rhythm.*`, `lar.lang.*`, `lar.witness.*`, `lar.sim.*`, `lar.road.*`, `lar.draft.diff.*`.

| Risk | Mitigation |
|---|---|
| A misread correction acted on | one-word confirmation before any dependent action; revert via supersession |
| Prep crosses into speaking for the owner | never attends; authorship boundary rule; debrief owner-initiated |
| Rhythm model becomes surveillance | own writing only; visible and editable; monthly suggestions only |
| Witness forged by a compromised Lar | key unreadable by `lar_core`; hash chain; daily anchor by the floor |
| Hard delete conflicts with audit | tombstone event without content; documented exception; witness keeps only the id |
| Simulation leaks sensitive inputs to the cloud | clearance check on inputs; eval `simulation_clearance.jsonl` |
| Semantic diff misses a change | text diff kept alongside; unmapped changes flagged first |

### 15.11 Cursor prompt — S13.1 real-time correction learning (item 61)
```text
Repo TechUties/LifeForge (section branch lar/s13-reflection). Read AGENTS.md. S4.1 (versioned memory), S4.3 (edits teach), NS.1 merged.
SOVEREIGNTY LOOP (hard rule): gate = one-word confirmation before acting on a correction; persisted deltas use supersession (item 61). A
capability without a gate fails the gate check. Keep item 61 "Why this exists". S13 owned paths only; never commit to main/dev.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: lar-core/correction.py (detector, working-context overrides, confirmation prompt before dependent actions, supersession write,
revert), events lar.memory.correction.*, migration 022 (corrections part), lesson-candidate hook to item 12.
DONE WHEN (static): correction fixtures change the next turn immediately and persist only after confirmation. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S13.1: real-time correction learning".
```

### 15.12 Cursor prompt — S13.2 rhythm (64), S13.3 witness (66), S13.4 semantic diffs (69), S13.5 cross-lingual (65)
```text
Repo TechUties/LifeForge (lar/s13-reflection), S13.1, S6.1, S6.2 (dissent), S5.2 (deep work + critique), S5.3 (evals), S4.3; S8.3 (privilege
wrappers, wave 8), S9.1 and S9.2 (witness anchor job, v1.8) merged; v1.9 wording fix: S13.3 runs in wave 9, after all of them. Read AGENTS.md. Run these four sub-slices in order on separate slice branches.
SOVEREIGNTY LOOP (hard rule): 64 gate = visible/editable model, suggestions need confirmation; 66 gate = opt-in per category, owner-only
retrieval, separate witness key; 69 gate = diff on every revision with per-change accept/reject; 65 gate = draft language visible and
overridable. Keep items 64/66/69/65 "Why this exists". S13 owned paths only (the host wrapper and its head-copy file; v1.9: the floor anchor job is S9.2's, never write under host/floor/).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD 64: rhythm.py (own-writing signals only, 7x24 grid, prior from bootstrap, owner paint overrides, monthly card, feeds 14/16/36/70).
BUILD 66: witness.py (lar://schemas/witness/1, hash chain, signing via host/libexec/lar-witness-sign tier-1 wrapper, exposed as the
stage file lar-core/stages/s13_witness.py for slot witness_sign with the frozen signature of roadmap §2.3a (v1.7), PARK key generation; v1.8: the wrapper writes the head copy /var/lib/lar-witness/head/<ns>.json after each signature and signs only records
that extend its last signed hash and contain the last anchored head from /var/lib/lar-floor/witness/anchors.jsonl (verified with
/etc/lar-floor/anchor.pub; unanchored until the first anchor), roadmap §15.5,
owner-only export). The floor anchor timer (host/floor/systemd/lar-floor-witness-anchor.*) is built by S9.2 (wave 5, v1.8); code against the frozen head-copy
and anchor-record formats and never write under host/floor/.
BUILD 69: semdiff.py (claim extraction, alignment, schema lar://schemas/semantic_diff/1, mapping to requirements/edits/critiques, unmapped
flag, per-change accept API, review-folder .diff.json).
BUILD 65: lang.py (intent form, language choice rule, realization rules DE/EN, draft language chip + override), evals/register_parity.jsonl
gate (distance <= 0.1, correct T-V form).
DONE WHEN (static): each sub-slice's tests and eval gates pass (64 starts from a uniform prior when no bootstrap data exists; 66 signing via
a fake wrapper with the rate limit; 69 and 65 judges run only on synthetic data or through llm.call()). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PRs: "S13.2: rhythm model", "S13.3: accountable witness", "S13.4: semantic diffs",
"S13.5: cross-lingual coherence".
```

### 15.13 Cursor prompt — S13.6 scenario simulation (67), S13.7 high-stakes prep (63)
```text
Repo TechUties/LifeForge (lar/s13-reflection), S13.3, CL.1, S6.2, S2.3 (authorship boundary) merged. Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): 67 gate = advisory only, never auto-applied, every run logged with inputs; 63 gate = dossier draft-then-
confirm, never attends/speaks, debrief owner-initiated. Keep items 67/63 "Why this exists". S13 owned paths only.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD 67: simulate.py (trigger plan types, request/result schemas §15.6, clearance-respecting route selection, simulation card without an
apply action, dissent evidence hook, urgency skip rule recorded as skipped_urgency), evals/simulation_clearance.jsonl.
BUILD 63: prep.py (event detection + propose card, dossier schema lar://schemas/prep_dossier/1 in the review folder, classification,
debrief on owner request -> proposed memory records). DONE WHEN (static): no apply path exists for simulations; sensitive inputs never reach
cloud routes in tests (fake classify.check). tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PRs: "S13.6: scenario simulation", "S13.7: high-stakes prep".
```

### 15.14 Cursor prompt — S13.8 the road not taken (item 68)
```text
Repo TechUties/LifeForge (lar/s13-reflection), wave 12 (v1.6: moved from wave 11 so S11.7 is merged), S13.3 (witness), S13.6, S5.1
(scheduler watches), S11.7 (watchlist). Read AGENTS.md.
SOVEREIGNTY LOOP (hard rule): gate = entries only on explicit owner flag or confirmed Lar proposal; nothing inferred silently; read/erase by
the namespace owner alone; erasure = hard delete + tombstone event (item 68). Keep item 68 "Why this exists". S13 owned paths only.
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
BUILD: road.py (entry schema §15.7, flag proposal card, reopen-trigger watches via scheduler/memory subscriptions/watchlist, reopen card,
re-litigation reminder, hard delete removing row + index with lar.road.erased tombstone), links to witness and dissent.
ALSO (v1.5): Erasure (roadmap §10.3b, §15.7): entry content encrypted with a per-entry key in lar.shred_keys; erase deletes key, row, Qdrant
points and MinIO versions, then emits the content-free tombstone; exports made earlier are listed in the confirmation.
DONE WHEN (static): trigger fixtures surface reopen cards; erase deletes the per-entry key, row, Qdrant points and MinIO versions and leaves
only the content-free tombstone. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds.
PR: "S13.8: the road not taken".
```

---

## 16. Merged systems (cross-section callouts)

| Merged system | Items | One shared mechanism | Owner sections | Single source of truth |
|---|---|---|---|---|
| **Memory + feedback + identity** | 11, 12, 13 | versioned `lar.memory_records` with supersession; edits become lessons; `lar.identities` resolves every principal | S4 (+ S2 tools, S6 visibility) | `lar.memory_records` (ns + RLS) + Qdrant `lar_memory__<ns>` |
| **Character + outward voice + persona** | 17, 18, 19 | `character.yaml` ⊕ owner calibration ⊕ voice profile ⊕ relationship-edge register, composed by `register = clamp01(base + w_edge·(edge−base) + purpose_delta)` | S4 | `character.yaml`, `lar.relationship_edges` |
| **Responsiveness contract** | 6, 7, 8, 9, 10 | typed `lar.agent.tool.*` events → card projector → SSE → dashboard/ntfy → motion tokens bound to card state | S2 → S3 | `lar.events` → `lar.cards` |
| **Deep work + self-critique + standing queue** | 15, 16, 20, 21 | `deep_work_job` in `lar.tasks`; draft → critique → revise with round, score and budget caps | S5 (+ S6, S3) | `lar.deep_work_jobs`, MinIO `kb-private/lar/deepwork/` |
| **Circadian + compute bias + convergent routing + budget** | 36, 39, 40, 38, 43, 14 | one routing objective with circadian cost, quiet-hours λ, pacing-driven λ_cost, learned quality posteriors, hardware/net/privacy constraints | S5 (+ S1 catalog, S8.5 net) | `lar.route_decisions`, `lar.model_posteriors`, `lar.budget_ledger` |
| **Authorship boundary + standing delegation + intent gating** | 41, 42, 5, 4, 24 | ordered policy: hard rules (authorship, privacy, tier 3) → delegation → tainted rule → defaults; proposals as the exception path | S2 | `policy.yaml`, `lar.lanes`, `lar.delegations`, `lar.proposals` |
| **Dissent + urgency override + trust calibration + limits** | 32, 33, 25, 44 | one-shot dissent with outcome-scored weights; urgency suppresses but records; outcomes and abstentions calibrate confidence | S6 (+ S5 deadlines, S4 tolerance records) | `lar.dissents`, `lar.calibration`, `lar.urgency_overrides` |
| **Truth filter + memory supersession** | 37, 11 | provenance score, independent cross-reference, freshness retirement via supersession | S4 (+ S2 delegation input, S6 evals) | `lar.intake`, `lar.claims`, `lar.memory_records` |
| **Host stewardship** | 28, 29, 30, 31, 34, 35 | versioned, previewed, policy-gated, OS-enforced, bus-recorded host changes | S8 | `lar.schema_migrations`, `/etc/sudoers.d/50-lar`, `lar.health_samples` |
| **The floor** | 46, 47, 48, 49, 30, 31 | ungated by design and narrow: systemd-isolated units outside Docker, signed digests, auditd, canary tokens, DNS tripwire, freeze state machine, human-only recovery; privilege tiers (30) bound what Lar could do anyway, and self health (31) is the in-band counterpart to the out-of-band detector | S9 (+ S8) | `host/floor/**`, `/var/log/lar-floor/alerts.jsonl`, `digests.lock` |
| **Eval harness + self-improvement + learned selection** | 22, 43, 23 | failures (23) become stripped eval cases and generic patches; promotion and contributions only via reviewed PRs (43) | S5 (+ S6) | `personal-assistant/lar/evals/`, `lar/selfimprove-*` draft PRs |
| **Environment + classification + truth** | 53, 55, 57, 37 | one tag set (`public < personal < sensitive < secret` + `restricted:<env>`) attached before anything leaves; one clearance matrix per destination; restricted tags from hospital/work profiles; sources pushing sensitive data docked in provenance | S11 (+ S10, S4) | `clearance.yaml`, `environments.yaml`, `lar.intake` |
| **Circadian + location + rhythm + attention** | 36, 56, 57, 64, 70 | one context vector (place, local time, circadian phase, rhythm band, staleness) read by the scheduler, register and the attention state | S10 (+ S5, S13) | `lar.places`, `lar.location_state`, `lar.rhythm_cells`, `attention/1` |
| **PWA surface** | 50, 9, 57, 70, 58 | the dashboard installed as a PWA: Web Push for cards, location grant, attention chip and override, namespace profile toggle | S10 (+ S3, S11) | `nginx/html/pwa/`, `lar.push_subscriptions` |
| **Onboarding** | 26, 51, 72, 52 | 72 bootstraps the model (record zero), 26 owns first value, 51 adds sources through sandbox-test-and-propose, 52 makes the result portable | S7, S11 | `lar.source_onboarding`, `memory_records` (kind bootstrap), `lar-export/1` |
| **Namespaces** | 58, 45, 11, 19, 66, 68 | every personal table and collection keyed by `ns` with RLS; per-namespace values, gates, witness and journal | S11 (+ all) | `lar.namespaces`, `lar_memory__<ns>` |
| **Resilience** | 59, 60, 31, 38 | pressure detected by health and pacing; owner-ordered shedding; shutdown ritual with handoff note and boot review | S12 (+ S8, S5) | `shedding.yaml`, `lar.handoff_notes` |
| **Decision record** | 32, 66, 67, 68 | shared `decision_id`: simulation before, dissent during, witness after, road-not-taken for the losers | S13 (+ S6) | `lar.witness_records`, `lar.simulations`, `lar.road_not_taken` |
| **Drafting** | 12, 20, 61, 69, 65 | corrections and edits teach, critique revises, semantic diffs show meaning changes per requirement, language-neutral registers | S13 (+ S4, S5) | `lar.semantic_diffs`, `lar.corrections` |
| **Gate + proposals + audit + values** | 4, 23, 24, 30, 45 | the Sovereignty Loop: default deny, human-bound confirmation, failure taxonomy, privilege tiers, immutable values file | S2, S6, S8, principle | `lar.proposals`, `lar.activity`, `VALUES.md` |

---

## 17. Spawn manifest, marathon rules and prompts in execution order

The build is a **continuous, self-directed marathon** with no time budget: a parent orchestrator (the coordinator) spawns one sub-agent per section and wave, integrates and evaluates between waves, and finishes only when the spec is complete. Completion is defined by the spec, not by the clock.

### 17.0 Marathon rules (enforced by the consolidated prompt, §19)
1. **Frozen contracts.**
   - Wave 0 freezes the shared contracts before any dependent slice starts:
     - the bus envelope and type namespace;
     - the failure-class enum;
     - the card, confidence, decision-record and alert-record schemas;
     - the registry manifest, policy request/decision and migration manifest schemas;
     - the `VALUES.md` template.
   - They live in `personal-assistant/lar/schemas/` and `docs/lar/contracts/` with a version each.
   - A change happens only through a **versioned contract PR** made by the coordinator:
     - additive changes bump the minor version;
     - breaking changes bump the major version and re-queue every dependent slice.
2. **Path-partitioned ownership.**
   - Each section owns explicit paths (table below), and a sub-agent writes only inside its section's paths.
   - Shared files (`docker-compose.yml`, `lifeforge.sh`, `nginx/conf.d/default.conf`, `nginx/html/index.html`, `scripts/smoke-test.sh`, `env.example`, `CODEOWNERS`, `.gitignore`) belong to the coordinator. A sub-agent edits them only inside its own marked region (`# >>> lar:S8` … `# <<< lar:S8`, or the HTML comment equivalent); the regions are created empty by CONTRACT.0 and listed in the region map (§17.1b, v1.6). Changes to a compose service another section owns go only in the sub-agent's own `compose/lar/s<N>.yml` (v1.7). The coordinator resolves region merges during integration passes.
3. **Section branches only.**
   - Slice work happens on `lar/sN-<slice>`, which merges into the section branch `lar/sN-<name>` after build-time review.
   - The coordinator integrates the section branches into `lar/integration` for evaluation.
   - Nobody commits to `main` or `dev`, and nobody pushes to `main`.
4. **Retry, then park (v1.6).** A failed attempt is **any** failure of a slice: a DONE WHEN check, any gate (including `owned_paths_only` and `contracts_unchanged`), a review rejection, a crash or timeout, or an integration/eval re-queue (including a stub re-test under rule 8). Every failed attempt counts, whatever its kind, and alternating between kinds does not reset anything.
   1. attempt 1 failed → the same agent fixes it with the failure output;
   2. attempt 2 failed (**two consecutive failed attempts of any kind**) → the slice is **parked** with a written owner question naming both failures;
   3. before parking, the coordinator may instead re-scope the slice or fix its spec (ownership or contract PR) and respawn a fresh agent once; that respawn is still counted;
   4. **hard cap:** at most **4 attempts per slice over the whole run** (re-queues and stub re-tests included; nothing resets the count). The 4th failed attempt parks the slice regardless of the pattern.

   No failure ends the run; failures end only the slice's loop (rule 9).
5. **Pause-and-park for gates.** A slice is **parked**, not failed, when it needs any of these:
   - a real secret;
   - a live-host change (systemd, auditd, sudoers, UFW or iptables, udev, mounts, Tailscale ACL or keys, GPIO or USB passthrough, Pi-hole or Gluetun settings, live MinIO or databases);
   - a destructive action;
   - a push to main;
   - a spec-vs-repo contradiction that touches a security property or a human gate.

   The checkpoint log records the exact human step (commands, files, expected result, verification). The run continues on every other unblocked slice.
6. **End states.**
   - **Complete:** all items 0–72 are implemented, tested and merged into their section branches; `lar/integration` passes every **static** gate and suite with zero unresolved conflicts; the repo default is `LAR_GATE_MODE=enforce` and the enforce-mode gate suite is green (§4.3a); and every parked slice has a fully specified human-step request.
   - When only parked slices remain, the run idles in **"waiting on human gates"** and lists them. This is consistent with "no early stop": nothing stops the run, and gates only park individual slices.

7. **Static verification only (v1.5).** Every DONE WHEN and every gate is checkable without the running stack:
   - allowed: unit tests with mocks and fixtures (respx, fakeredis, moto, in-memory Qdrant fakes, frozen clocks), JSON Schema validation, `docker compose config -q`, `nginx -t` in a throwaway container attached to a throwaway network that owns the listen addresses (`scripts/lar-nginx-test.sh`, v1.7), `systemd-analyze verify`, contract tests, and an ephemeral Postgres started by the test itself (`initdb`/`pg_ctl` in the sandbox, or a throwaway `docker run --rm` container of the pinned postgres image, like `nginx -t`);
   - not allowed in DONE WHEN: anything needing the compose stack up, real keys, the tailnet, the host, a phone or a provider quota. Those checks are **LIVE** items: the slice records them under its id in §18.3 and in the checkpoint; they are never retried, never parked and never block completion;
   - RLS and migration tests are never LIVE when either way of starting a throwaway Postgres works; only if neither works are the runtime RLS checks marked LIVE, and the offline `test_migration_ns_rls.py` lint still gates (v1.6).
8. **Stubs.** A slice that depends on a later slice codes against the frozen interface's stub (§2.3a). Every stub is listed in the checkpoint; when the real slice merges, the coordinator sets that slot's `expected` in `docs/lar/contracts/stages.yaml` (v1.7; `test_stage_loading.py` then proves the real stage loads at startup), the integration pass re-runs the dependant's tests against it, and a failure re-queues the dependant (not the provider); that re-queue counts as a failed attempt of the dependant under rule 4.
9. **Every loop is bounded (v1.6).** By rule 4 each slice ends merged or parked after at most 4 attempts, and two consecutive failures of any kind park it, so the run is bounded by 4 × (number of slices) attempts. **Ownership preflight:** before spawning, the coordinator checks every path the prompt asks the slice to write against §17.1b and the region map; a mismatch is fixed in the spec (or moved to the owning slice) before the spawn, and does not count as an attempt. v1.6 removed the known cross-path edits at their root: all Serve handlers, `ts_lar_app` and the full exposure-guard allowlist are built by S1.1; the memory tool manifests and the `lar_core` gateway provider are built by S2.1; routes live in per-section router files; the dispatcher, scheduler and `/route/check` call the frozen `route.decide()` stub. v1.7 completes this: CL.1, S5.4, S9.2 and S13.3 add stage files under `lar-core/stages/`, which the platform loader imports at startup (no slice edits `llm.py`, `route_check.py` or `route_decide.py`); cross-section compose edits live in `compose/lar/s<N>.yml`; the remaining unowned paths (scripts, playbooks, `mcp-tools/{fetch,playwright}`, contract tests, routers of every section) were assigned in §17.1b; and `tests/contracts/test_ownership.py` makes the preflight mechanical.

### 17.1d Verification: static in the run, live after the run (v1.5)
| Layer | In the marathon (static) | After the run (live, §18.3) |
|---|---|---|
| Unit | pytest/bats with fakes per slice | — |
| Contract | `tests/contracts/` for every frozen schema and interface, run on `lar/integration` | — |
| Integration | integration pass: all section branches merged, all static suites, `snapshot-test` against a throwaway Postgres (sandbox binary or container) | compose up on a staging VM, `smoke-test.sh --live` |
| End to end | scripted flows against fakes (proposal → confirm → execute → activity) | `tests/e2e/` (Playwright against the PWA and Open WebUI on the tailnet) |
| Load | — | `tests/load/` (k6: 20 concurrent chats, 50 events/s on the bus; p95 card latency ≤ 1.5 s; load shedding 59 engages and recovers) |
| Chaos | — | floor drill: kill `lar_core` mid-run (no freeze expected), fake canary leak (freeze expected), restore drill (§10.3a) |

### 17.1a Dual-phase review
| Phase | Who | Where it lives | What it checks |
|---|---|---|---|
| **Build time** | the coordinator, before merging a slice into its section branch | the marathon prompt (§19), `docs/lar/MARATHON_LOG.md`, `scripts/lar-sovereignty-check.py`, `scripts/lar-contract-check.py` [N] | the diff stays inside owned paths; frozen contracts are unchanged (schema hash); the slice prompt's DONE WHEN is met; tests and suites are green; the gate-check table is present; the Why paragraph is respected; no secrets |
| **Runtime** | `langgraph_supervisor` (existing: requestValidation → toolInvocation → executionVerification → resultNormalization → proofEmission [V]), on the gateway's supervisor-delegated path | `langgraph-supervisor/app.py`, owned by S6 | every commit-class Lar action carries a signed policy decision id, checked before toolInvocation (new `decisionEcho` step); write verification after execution (existing); the verification result becomes confidence basis `tool_verified` and an activity row; mismatches open a `VERIFICATION_FAILED` card |

### 17.1b Section ownership, sub-agents and paths
| Section sub-agent | Branch | Owned paths (writes allowed) |
|---|---|---|
| Coordinator / contracts | `lar/integration`, `lar/contracts` | `personal-assistant/lar/schemas/**`, `docs/lar/**` (except `docs/lar/sbom/**`, S9), `personal-assistant/lar/VALUES.md` (template commit only), `tests/contracts/**` (all contract tests and fakes, incl. `test_stage_loading.py`, `test_event_content_free.py`, `test_identity.py`, `test_gate_enforce.py`, `test_egress_env.py`, `test_resource_budget.py`, `test_compose_overrides.py`), the coordinator region at the top of `docker-compose.yml`, `compose/lar/` (directory and empty per-section files; v1.8: `compose/lar/proxy-env.sh`, the frozen credential wrapper), the one-line `source scripts/lar-compose-env.sh` in the existing `scripts/{doctor,check-config,smoke-test,switch-pdf-loader}.sh` (v1.8), the coordinator region at the top of `lifeforge.sh` (v1.8: the `source scripts/lar-compose-env.sh` line; v1.9: renamed, `lifeforge.sh` has no `compose_cmd`), `compose/lar/FILES`, `scripts/lar-compose-env.sh`, `test_compose_invocations.py`, `test_relay_act.py`, `test_nginx_paths.py`, shared-file merges |
| S1 edge and models | `lar/s1-edge` | `tailscale/**` (incl. `lar-app.json`; services `ts_lar`, `ts_lar_app`, network `lar_edge` and the 8088 server skeleton are S1 regions), `litellm/**`, `agent-runner/**`, `scripts/check-tailnet-exposure.sh`, `scripts/lar-route-check.sh`, `scripts/lar-nginx-test.sh`, `docs/playbooks/lar-tailnet-bridge.md`, `scripts/lar-hw-profile.sh`, `personal-assistant/lar/{providers,runners}.yaml`, `personal-assistant/lar/hardware.json` |
| MIG and BUS (core platform) | `lar/s0-platform` | `lar-core/lar_migrate/**`, `lar-core/{llm,secrets}.py` (stubs and secret store, §2.3a, §10.4a), migration `001a_secrets`, `lar-core/Dockerfile`, `lar-core/lar_bus.py`, `lar-core/relay.py`, `lar-core/app.py` (router registry only), the verbatim copies `mcp-gateway/lar_bus.py` and `langgraph-supervisor/lar_bus.py` (platform-owned files inside S2's and S6's trees), `lar-core/routers/__init__.py`, `lar-core/{identity,route_check,route_decide}.py` (frozen interfaces and stubs, §2.3a), `lar-core/stages/__init__.py` (stage loader and placeholders, v1.7), `personal-assistant/lar/services.yaml` (deny-all template; the owner edits bindings), `scripts/lar-db-init.sh`, `scripts/safe-update.sh`, `scripts/rollout-gates.sh`, `compose/lar/s0.yml`, `n8n-workflows/lar/lar-identity-sign.js`, `personal-assistant/lar/migrations/000*`, `001_*`, `001a*` |
| S2 agent core | `lar/s2-core` | `mcp-gateway/**`, `personal-assistant/lar/registry/**` (except `registry/tools/host/**`, owned by S8), `personal-assistant/lar/policy.yaml`, migrations `002_*`, `009_*`, `scripts/lar-sovereignty-check.py`, `scripts/lar-gate-check.sh`, `docs/connectors/catalog.v1.yaml` |
| S3 responsiveness | `lar/s3-ui` | `lar-core/projector.py`, `lar-core/dispatcher.py`, `lar-core/attention_queue.py` (queue + state stub, §2.3a), `lar-core/routers/s3_*.py`, the Live-panel region of `nginx/html/index.html`, the `lar:S3` region of `nginx/conf.d/default.conf`, migrations `003*` (incl. `003b_attention_queue`) |
| S4 memory and intake | `lar/s4-memory` | `lar-core/{memory,persona,intake,provenance,crossref}.py`, `personal-assistant/lar/character.yaml`, `lar-core/routers/s4_*.py`, `scripts/lar-eval-truth.sh`, migrations `004*` (incl. `004b_memory_qdrant.py`), `005*`, `010*` |
| S5 proactivity and compute | `lar/s5-proactive` | `lar-core/{scheduler,interrupt,budget,deepwork,model_select,circadian,route_policy}.py`, `lar-core/selfimprove/**`, `personal-assistant/lar/{budgets,model_priors}.yaml`, `personal-assistant/lar/evals/**` (harness owner; other sections add cases by PR to this branch), migrations `006_*`, `011_*` |
| S6 trust | `lar/s6-trust` | `lar-core/{activity,confidence,calibrate,dissent,urgency,values,limits}.py`, `langgraph-supervisor/**`, `scripts/lar-eval-values.sh`, migrations `007_*`, `012_*` |
| S7 onboarding | `lar/s7-onboard` | the `lar_onboard_*` region of `lifeforge.sh`, `scripts/lar-onboard-check.sh`, `docs/playbooks/lar-onboarding.md`, `personal-assistant/lar/onboard.state.json` |
| S8 host stewardship | `lar/s8-ops` | `lar-core/{health,diagnose,storage,delivery,backup,heartbeat}.py`, `host/libexec/lar-backup*`, `host/libexec/lar-restore` (v1.7), `host/tests/**` (except `host/tests/keybundle/**`, S9, v1.8), `host/systemd/lar-backup*`, `host/systemd/lar-restore-drill*`, `lar-egress/**`, `mcp-tools/fetch/**` and `mcp-tools/playwright/**` (v1.7), `scripts/lar-egress-rules.sh`, `scripts/lar-privilege-lint.py`, `scripts/lar-minio-delivery-setup.sh`, `docs/playbooks/lar-host-install.md`, `docs/playbooks/lar-egress.md`, `personal-assistant/lar/registry/tools/host/**`, `host/{sudoers,libexec,lar-hostd,udev,systemd}/**` (except `host/floor/**`, S12's `host/systemd/lar-shutdown.service` + hook and S13's `host/libexec/lar-witness-sign` and, v1.8, S9's `host/libexec/lar-keybundle`; v1.6: one owner per path), `personal-assistant/lar/{network_policy,vendors}.yaml`, migrations `008*` |
| S9 floor | `lar/s9-floor` | `host/floor/**` (incl. `freeze.sh` from S9.1, `sessionwatch` for item 58 and the witness anchor timer and `host/floor/libexec/witness-anchor.sh` for item 66, built by S9.2 in v1.8; v1.7: no data restore in the floor), `lar-core/canary.py`, `scripts/weekly-stack-update.sh` (v1.7, staging mode), `host/libexec/lar-keybundle` and `host/tests/keybundle/**` (v1.8, S9.4; outside `host/floor/**`), `docs/lar/sbom/**`, `scripts/lar-digests-lock.sh`, `scripts/lar-supply-chain.sh`, `scripts/lar-digest-bump.sh`, `scripts/lar-floor-sign.sh`, `scripts/lar-recovery-volume-build.sh`, `docs/playbooks/lar-floor.md` |
| S10 surfaces | `lar/s10-surfaces` | `nginx/html/pwa/**`, the `lar:S10` region of the 8088 server in `nginx/conf.d/default.conf` (not `tailscale/**`), `lar-core/{pwa_push,envprofile,location,place,attention}.py`, `personal-assistant/lar/environments.yaml`, `tools/lar-envd/**`, `scripts/lar-vapid-keygen.sh`, migrations `013_*`, `014_*`, `015_*` |
| S11 data | `lar/s11-data` | `lar-core/{namespaces,classify,redact,onboard_source,export,artifacts,capture,watch,bootstrap}.py`, `personal-assistant/lar/{clearance.yaml,values/,ns/}`, `scripts/lar-overlay-check.py`, the `lar_sandbox` compose region, migrations `001b_*`, `016_*`–`020_*` |
| S12 resilience | `lar/s12-resilience` | `lar-core/{loadshed,ritual}.py`, `personal-assistant/lar/shedding.yaml`, migration `021_*`, `host/systemd/lar-shutdown.service` + hook (coordinated with S8) |
| S13 reflection | `lar/s13-reflection` | `lar-core/{correction,prep,rhythm,lang,witness,simulate,road,semdiff}.py`, migration `022_*`, `host/libexec/lar-witness-sign` (coordinated with S8) |

**Every section also owns (v1.7, one rule instead of per-row lists):** `lar-core/routers/s<N>_*.py`, `lar-core/stages/s<N>_*.py`, `lar-core/tests/s<N>/**`, `compose/lar/s<N>.yml`, and the one-line entry under its section heading in the `CHANGELOG.md` and `docs/playbooks/README.md` regions. A prompt that says "lar-core/tests" means `lar-core/tests/s<N>/`. `tests/contracts/test_ownership.py` (coordinator) extracts every path a prompt tells a slice to create or edit and fails if it matches no row of that slice's section; the preflight of rule 9 runs it before each spawn.

**Region map (v1.6, v1.7; created by CONTRACT.0 as empty marked regions; each region has exactly one owner):**
| File | Region → owner |
|---|---|
| `docker-compose.yml` | `lar:S1` (ts_lar, ts_lar_app, lar_edge, open-webui Lar env, litellm hook mount), `lar:S0` (lar_core, lar_bus, lar_migrate, secrets), `lar:S2` (mcp_gateway Lar env and secrets), agent_runner is in `lar:S1` (S1.3), `lar:S8` (lar_egress), `lar:S11` (lar_sandbox), coordinator region at the top (`x-lar-egress` anchor and `lar_egress_net`, v1.7). Cross-section edits to other services (limits, `stop_grace_period`/init, S9's `qdrant` profile and Open WebUI `QDRANT_URI`, S5's ollama env, S1.3's litellm egress) live in `compose/lar/s<N>.yml` (§2.3a), not in regions |
| `nginx/conf.d/default.conf` | `lar:S1` (8088 skeleton, /_lar_auth, /lar/, /d/ skeleton, ollama allowlist), `lar:S2` (/lar/proposals/ in the 8088 server and, v1.8, in the lf.lan server), `lar:S3` (/assistant/stream), `lar:S8` (/d/ details), `lar:S10` (PWA root and headers) |
| `personal-assistant/lar/policy.yaml` | owned by S2; `lar:S10` and `lar:S11` regions for their rules |
| `mcp-gateway/app.py` | owned by S2; `lar:S6` region (failure-class mapping) |
| `langgraph-supervisor/app.py` | owned by S6; `lar:S2` region (sending the `X-Lar-Internal-Sig` supervised marker and, v1.8, verifying the gateway's `svc:mcp_gateway` token and signing the `svc:langgraph_supervisor` callback token with the same `act`, S2.1) |
| `host/sudoers/lar` | owned by S8; `lar:S13` region (witness signer) |
| `lifeforge.sh`, `env.example`, `scripts/smoke-test.sh`, `nginx/html/index.html`, `CODEOWNERS`, `CHANGELOG.md`, `docs/playbooks/README.md` | one `lar:S<N>` region per section that the prompts name (v1.7 adds the last three: S6 VALUES.md entry and S8 `/host/` + `policy.yaml` entries in CODEOWNERS) |
`helper/**` is not edited by any slice (v1.6).

### 17.1c Waves
Each wave runs its slices in parallel, one sub-agent per section. When a section has several slices in one wave, its sub-agent runs them in the listed order on separate slice branches. Between waves, the coordinator runs an **integration pass**:
- merges into `lar/integration`;
- resolves shared-file regions;
- runs compose config, all tests and `lar-migrate snapshot-test` on the integrated migration chain.

It then runs an **eval pass** over all permanent suites (§7.16) plus the values drift check. A failure re-queues the responsible slice with the failure notes.

| Wave | Slices (section) | Items | Needs |
|---|---|---|---|
| 0 | CONTRACT.0 (coordinator): freeze schemas incl. the v1.4 amendments, the v1.5 interfaces and the v1.6 contracts (§2.3a: `llm.call`, attention queue, `deepwork.stop`, signed identity token, approval keys, `route/check` + `route.decide`, router/region registry, table lint, egress and resource tests, digest lock v2, backup manifest; v1.7: stage registry + `test_stage_loading.py`, event content rule + lint, `act`/`amr` claims, key split, route/check caller auth, `legacy_tools.txt`, witness slot, egress anchor/network + `egress-service.yaml`, `compose/lar/` overrides, ownership test; v1.8: relayed-call rules + `test_relay_act.py`, `lar-compose-env.sh` + `FILES` + `test_compose_invocations.py`, egress profiles, frozen `proxy-env.sh`, route prefix + `test_nginx_paths.py`, witness anchor formats, key-bundle rules, missing per-type event schemas; v1.9: `lar.origin_jti` + `act_exp`, `start_run(ns, act, origin)` + contract fake, `/d/` prefix), `VALUES.md` template, roadmap commit | 0, 45 (template), 58/53/70/60/52/66/69/63 schemas | — |
| 1 | S1.1 (S1) · MIG.1 (platform) · S9.1 (S9) | 1, 3 · 28 · 49, 47 | wave 0 |
| 2 | BUS.1 (platform) · S1.2, S1.4 (S1) · S9.4 (S9) | — · 2, 40 hardware, 1 · 46 | MIG.1 / S1.1 / S9.1 |
| 3 | S2.1 (S2) · S1.3, S1.5 (S1) · S9.3 (S9) · **NS.1 (S11)** · **EGR.1 (S8)** | 4, 6, 24 · 27, 1 · 48 · **58** · **35 (core proxy)** | BUS.1 / S1.2 / S9.1 / BUS.1, S1.1 / BUS.1 |
| 4 | S3.1 (S3) · S4.1 (S4, ns-keyed) · S2.2 (S2) · **CL.1 (S11)** · **S9.5 (S9)** | 6–10 · 11 · 5 · **53** · **58 leak signal** | S2.1, NS.1 |
| 5 | S6.1 (S6) · S4.3 (S4) · S9.2 (S9) · **S10.1 (S10)** · **S11.3, S11.4 (S11)** | 23, 25 · 12, 13, 17–19 · 47 · **50** · **51, 62** | S3.1, S4.1 / S2.2, CL.1 |
| 6 | S5.1 (S5) · S4.2 (S4) · **S10.2 (S10)** · **S11.5 (S11)** · **S13.1 (S13)** | 14, 38 · 37 · **55** · **52** · **61** | S6.1 / S10.1, CL.1 / S11.3, S4.3 |
| 7 | S2.3 (S2) · S6.2 (S6) · S5.2, S5.3 (S5) · **S10.3 (S10)** · **S11.6 (S11)** | 41, 42 · 32, 33 · 15, 16, 20, 21 · 22, 43 · **57** · **54** | S4.2 / S5.1 / S10.2 / S5.1, S2.2 |
| 8 | S6.3 (S6) · S8.1, S8.3 (S8) · **S12.1 (S12)** · **S13.2, S13.4, S13.5 (S13)** | 44, 45 · 31, 30 · **60** · **64, 69, 65** | S6.2 / S5.1, S2.1 / S5.2, BUS.1 / S6.1, S5.2, S5.3, S4.3 |
| 9 | S5.4 (S5; routing must call CL.1 clearance) · S8.2, S8.4 (S8) · **S12.2 (S12)** · **S13.3 (S13)** | 36, 39, 40 · 29, 34 · **59** · **66** | S5.3, S6.3, CL.1, S13.2 / S8.3 / S12.1, S8.1 / S8.3, S6.2, S9.1, S9.2 (anchor job, v1.8) |
| 10 | S8.5 (S8) · **S10.4 (S10)** · **S13.6, S13.7 (S13)** | 35 (detection, routing hook) · **56** · **67, 63** | S8.4, EGR.1 / S10.3, S5.4 / S13.3, S6.2, S2.3, CL.1 |
| 11 | S7.1 (S7) · **S10.5 (S10)** · **S11.7 (S11)** | 26 · **70** · **71** | all S1–S8 / S10.4, S13.2, S12.2 / S4.2, S8.5 |
| 12 | **S11.8 (S11)** · **S13.8 (S13)** (moved in v1.6) | **72** (parents 26 and 51) · **68** | S7.1 (26), S11.3 (51) / S13.3, S13.6, S11.7 |
| 13 | S5.5 (S5), self-improvement loop | 22 (component) | everything |

Expected parked slices (human steps):
- S1.1 (tailnet key and policy);
- S8.3 (lar user, sudoers, wrappers, keys);
- S8.2 (udev, systemd, mounts);
- S8.4 (MinIO setup);
- S8.5 (host egress rules, optional);
- S9.1–S9.5 (unit and auditd install, recovery volume, signing keys, GPIO/USB passthrough, Pi-hole logging, sessionwatch install);
- S10.1 (VAPID private key into `.env`), S10.2 (optional `lar-envd` install on the owner's devices);
- S11.3 (first real credentials for a source), S11.6 (MinIO bucket `lar-docs` on the live MinIO);
- S12.1 (`lar-shutdown.service` install), S13.3 (witness key generation and `lar-witness` user).

Their repo-side work completes; only the live-host step is parked.

Machine-readable form:
```yaml
# spawn-manifest v1.5 — waves run in order; slices inside a wave run in parallel, one sub-agent per section
run:
  mode: marathon            # no time budget; completion defined by spec
  model: "Grok 4.7 extra-high"
  integration_branch: lar/integration
  forbidden: [commit_to_main, commit_to_dev, push_to_main]
  common_gates: [owned_paths_only, contracts_unchanged, compose_config, bash_n, shellcheck, py_compile, pytest, smoke_static,
                 systemd_analyze_verify_if_units, snapshot_test_if_migrations, permanent_eval_suites, secret_scan, sovereignty_gate_check]
  on_failure: {counts: any_failure_kind, park_after_consecutive: 2, max_attempts_per_slice: 4, ladder: [retry_same_agent, park_or_one_coordinator_respawn]}   # rules 4 and 9
  spawn_preflight: ownership_and_region_map   # not counted as an attempt
  park_when: [needs_secret, live_host_change, destructive_action, push_to_main, security_contract_contradiction]
  verification: static_only     # §17.0 rule 7; live checks go to §18.3
  gate_mode_required: enforce   # §4.3a
  end_state: {complete: "items 0-72 implemented, statically tested, merged into section branches; integration green; zero conflicts; LAR_GATE_MODE=enforce default with enforce suite green",
              parked: "idle in 'waiting on human gates' with exact human steps per parked slice"}
waves:
  - [CONTRACT.0]
  - [S1.1, MIG.1, S9.1]
  - [BUS.1, S1.2, S1.4, S9.4]
  - [S2.1, S1.3, S1.5, S9.3, NS.1, EGR.1]
  - [S3.1, S4.1, S2.2, CL.1, S9.5]
  - [S6.1, S4.3, S9.2, S10.1, S11.3, S11.4]
  - [S5.1, S4.2, S10.2, S11.5, S13.1]
  - [S2.3, S6.2, S5.2, S5.3, S10.3, S11.6]
  - [S6.3, S8.1, S8.3, S12.1, S13.2, S13.4, S13.5]
  - [S5.4, S8.2, S8.4, S12.2, S13.3]
  - [S8.5, S10.4, S13.6, S13.7]
  - [S7.1, S10.5, S11.7]
  - [S11.8, S13.8]
  - [S5.5]
prompts: {S1.1: "§3.9", MIG.1: "§17.1", BUS.1: "§17.2", S2.1: "§4.10", S3.1: "§5.8", S4.1: "§6.9", S6.1: "§8.7", S5.1: "§7.10",
          S4.2: "§6.12", S2.3: "§4.14", S6.2: "§8.11", S6.3: "§8.14", S5.4: "§7.15", S5.5: "§7.18", S8.1: "§10.10", S8.3: "§10.11",
          S8.2: "§10.12", S8.4: "§10.13", S8.5: "§10.14", EGR.1: "§10.9a", S9.1: "§11.8", S9.2: "§11.9", S9.3: "§11.10", S9.4: "§11.11", S7.1: "§9.4",
          NS.1: "§13.12", S9.5: "§13.13", CL.1: "§13.14", S10.1: "§12.9", S11.3: "§13.15", S11.4: "§13.15", S10.2: "§12.10",
          S11.5: "§13.16", S13.1: "§15.11", S10.3: "§12.11", S11.6: "§13.16", S12.1: "§14.6", S13.2: "§15.12", S13.4: "§15.12",
          S13.5: "§15.12", S12.2: "§14.7", S13.3: "§15.12", S10.4: "§12.12", S13.6: "§15.13", S13.7: "§15.13", S10.5: "§12.13",
          S11.7: "§13.17", S13.8: "§15.14", S11.8: "§13.17",
          follow_on_specs: {S1.2: "§3", S1.3: "§3", S1.4: "§3", S1.5: "§3", S2.2: "§4", S4.3: "§6", S5.2: "§7.5", S5.3: "§7.6-7.7"}}
```
The follow-on slices (S1.2–S1.5, S2.2, S4.3, S5.2, S5.3) are written by their section sub-agent from the spec chapter cited. They follow the same rules, and their prompt is generated by the coordinator from that chapter plus the item's Why paragraph.

### 17.1 Cursor prompt — MIG.1 migration runner (self-contained)
```text
Repo TechUties/LifeForge, branch dev (wave 1; needs no other slice). Read AGENTS.md. Postgres service "postgres" (pinned digest, POSTGRES_DB default
ai_platform, user ${POSTGRES_USER}); Qdrant service "qdrant" (http://qdrant:6333). scripts/safe-update.sh writes git-ignored backups/ and
pg_dumps ai_platform; scripts/rollout-gates.sh checks proof rates. There is no Lar database yet.
never commit to main or dev (spawn manifest §17).
SOVEREIGNTY LOOP (hard rule): this slice adds migrations as a capability; its human gate is PR review of every migration plus a confirmed
proposal for destructive ones — do not add an apply path without it. Keep the intent of item 28's "Why this exists" paragraph (Item 0
chapter). Work only in platform owned paths on lar/s0-* branches;
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: a versioned, reversible migration runner for all Lar state, tested against a snapshot before touching live data. It must exist before
the event bus (BUS.1) so 001_bus is its first real migration.
BUILD:
1. lar-core/Dockerfile (python:3.12-slim pinned by digest) and lar-core/lar_migrate/ (python -m lar_migrate status|plan|up|down|verify|
   snapshot|snapshot-test). Compose one-shot service lar_migrate (profile lar-ops, image built from ./lar-core, ai_network, no ports) run as
   `docker compose --profile lar-ops run --rm lar_migrate <cmd>`; lifeforge.sh command lar-migrate wraps it.
2. scripts/lar-db-init.sh: idempotently create database "lar" in the postgres container using existing env (pattern of
   ensure_vikunja_database in lifeforge.sh); no secrets in git.
3. Layout personal-assistant/lar/migrations/NNN_name.sql + NNN_name.down.sql + NNN_name.manifest.yaml (or NNN_name.py with up()/down() for
   Qdrant/Redis/registry). Manifest fields: id, version, domain (bus|registry|memory|sched|trust|ops|delivery|net), kind, depends_on,
   reversible, destructive, pattern (expand|migrate|contract), lock, timeout_s, checks.pre/post (queries that must return 0 rows),
   invariants, emits. 000_ledger creates lar.schema_migrations(id, version, domain, checksum, direction, status, snapshot_test_id,
   applied_at, applied_by, duration_ms).
4. Runner: pg_advisory_lock(hashtext('lar_migrate')); checksum each migration; refuse to apply a changed checksum; refuse live apply unless a
   passing snapshot-test of the same checksum exists within 24 h and a fresh snapshot was taken; destructive=true additionally requires a
   confirmed proposal id passed with --approval (validated against lar.proposals once S2.1 exists; until then destructive is refused).
5. snapshot: pg_dump -Fc of DB lar, Qdrant snapshots of every per-namespace collection lar_memory__<ns>, lar_bus AOF copy if running, tar of personal-assistant/lar/registry ->
   backups/lar/<ts>/ with MANIFEST.json (checksums); encrypt with age if LAR_BACKUP_AGE_RECIPIENT is set; keep 3.
   snapshot-test: restore into compose project lar-migtest (same postgres/qdrant digests, isolated network), run up -> post checks ->
   contract tests (hooks registered by later slices: event replay through consumers, memory as_of equality, policy fixture equality) ->
   down -> schema hash + per-table row counts/checksums equal pre-up -> up again; write backups/lar/tests/<id>.json.
6. scripts/safe-update.sh --apply: also snapshot DB lar and refuse if lar_migrate verify reports pending migrations without a passing test.
   v1.8 (roadmap §10.2): source scripts/lar-compose-env.sh and remove the hard-coded -f; --apply never runs build --pull, up, down or a pin
   rewrite. After the snapshots and verify it calls scripts/weekly-stack-update.sh --stage (S9.1, same wave; refuse with a message if it is
   absent or lacks the marker line "# lar-stage-flow: v1" (v1.9: grep only, never run it to probe; the repo's current script has no
   marker and would do the old full swap)) and prints the console promote step. --rollback calls lifeforge.sh update promote --lock <previous signed lock> only. Tests with
   docker shims: --apply never calls build/up/down and calls the stage script; v1.9: --apply against a copy of the repo's current
   weekly-stack-update.sh (no marker) refuses and executes nothing; --rollback never builds; tests/contracts/test_compose_invocations.py
   passes for safe-update.sh.
7. (v1.7) lar-core/Dockerfile bakes the embedding model files of roadmap §6.9 (sentence-transformers/all-MiniLM-L6-v2, pinned by revision in
   a build stage; the download happens only at image build, through the build host's network) and sets HF_HUB_OFFLINE=1 and
   TRANSFORMERS_OFFLINE=1 at runtime. A static test asserts both env values and that no runtime code path downloads models.
TESTS: ordering/dependency resolution, checksum change refusal, lock, up/down/up on a fixture migration, destructive refusal, snapshot
manifest integrity.
DONE WHEN (static): unit tests (ordering, checksum refusal, lock, destructive refusal, manifest integrity) pass, and lar-migrate
snapshot-test passes against an ephemeral Postgres and a Qdrant fake with 000_ledger (if no Postgres binary is available, snapshot-test is
marked LIVE and the static tests still gate). `lar_migrate check` runs tests/contracts/test_migration_ns_rls.py (coordinator-owned, from CONTRACT.0) before any snapshot-test and refuses a migration that fails it. LIVE (§18.3 L-MIG.1): snapshot-test on the real stack.
PR: "MIG.1: Lar migration runner".
```

### 17.2 Cursor prompt — BUS.1 event bus v1 (self-contained)
```text
Repo TechUties/LifeForge, branch dev (S1.1 and MIG.1 merged; lar-core/ contains the lar_migrate runner and Dockerfile). Read AGENTS.md. Docker Compose stack on network ai_network 172.20.0.0/16 with static
IPs; .10-.39 are used (ts_lar is .39). Use 172.20.0.40 for lar_core and 172.20.0.41 for lar_bus. Existing services: "postgres" (pinned
digest, POSTGRES_DB default ai_platform, user ${POSTGRES_USER}), "redis" (line ~48 of docker-compose.yml: --save "" --appendonly no
--maxmemory 256mb --maxmemory-policy allkeys-lru; DO NOT reuse or modify it), mcp_gateway (mcp-gateway/app.py, FastAPI),
langgraph_supervisor (langgraph-supervisor/app.py, FastAPI, the layout to mirror for a new service).
SOVEREIGNTY LOOP (hard rule): every capability this slice adds ships with its human gate from the gate map (the bus contract: events feed
the audit gate, item 23); a capability without a gate fails the gate check. Keep the intent of these items' "Why this exists" paragraphs
(Item 0 chapter). Work only in your section's owned paths on lar/sN-* branches; never commit to main or dev (spawn manifest §17).
FROZEN CONTRACTS (read-only, owned by the coordinator; CONTRACT.0 v1.9, docs/lar/contracts/LOCK): never create or edit
personal-assistant/lar/schemas/** or docs/lar/contracts/**; propose changes to the coordinator. Every event carries `namespace` and no content (v1.7: `data` holds only ids, hashes, enums,
numbers and lar:// data_refs; lint tests/contracts/test_event_content_free.py);
privacy.sensitivity is public|personal|sensitive|secret plus privacy.tags (restricted:*, pii:*) (roadmap §2.2, §2.3a); every lar.* table
has `ns text NOT NULL` + RLS + a policy (lint tests/contracts/test_migration_ns_rls.py; system list in system_tables.txt) and every
query runs with SET LOCAL lar.ns (roles §2.4a); identity is only the signed X-Lar-Identity token (§2.3a); routes in lar-core/routers/s<N>_*.py and
stages in lar-core/stages/s<N>_*.py (loaded at startup, §2.3a); edits to services you do not own only in compose/lar/s<N>.yml; Qdrant collections are
lar_memory__<ns> on lar-qdrant (never a shared lar_memory); every model call goes through lar_core llm.call() (clearance; fails closed to
lar-local until CL.1); outbound HTTP goes through lar_egress (EGR.1); LAR_GATE_MODE default enforce (§4.3a). VERIFY STATICALLY (§17.0 rule
7): mocks, fixtures, schema validation, compose config, contract tests; checks that need the running stack go to the post-run list (§18.3),
never into the completion criteria.
GOAL: the Lar event bus v1: Postgres outbox as source of truth, a dedicated Redis for fan-out, a shared publish library, and a lar_core
skeleton hosting the relay.
BUILD:
1. CONSUME (do not create or modify) personal-assistant/lar/schemas/envelope.json, frozen by the coordinator in CONTRACT.0 ($id
   lar://schemas/envelope/1; summary for orientation only, the file wins): required specversion "lar.1", id (ULID), type
   (pattern ^lar\.[a-z_]+(\.[a-z_]+){1,4}$), source, time (UTC), namespace, actor{kind lar|user|system|device|agent_runner|scheduler, principal, device,
   surface}, privacy{class local_only|tailnet|cloud_ok, sensitivity public|personal|sensitive|secret, tags[] (^(restricted|pii):...), content_trust trusted|untrusted, pii[],
   redact_paths[]}, data; optional subject, seq, correlation{run_id, call_id, parent_id, causation_id, conversation_id, thread_id},
   idempotency_key, trust, failure{class, retryable, detail}, budget{route, cost_eur, envelope_id}, ui{card_id, render, priority},
   data_schema, data_ref.
2. personal-assistant/lar/migrations/001_bus.sql + 001_bus.down.sql + 001_bus.manifest.yaml, applied with lar_migrate (database "lar"
   comes from scripts/lar-db-init.sh in MIG.1; snapshot-test must pass); schema lar; partitioned table lar.events(id, type, source,
   subject, time, ns (= envelope.namespace, NOT NULL), run_id, seq, idempotency_key, privacy_class, sensitivity (CHECK public|personal|
   sensitive|secret), envelope jsonb, published_at; RLS policies and roles lar_app/lar_worker/lar_relay per roadmap §2.4/§2.4a; PRIMARY KEY (id, time))
   PARTITION BY RANGE(time) with a DEFAULT partition; indexes (run_id,seq), (type,time desc), partial on published_at IS NULL. v1.7: the
   FIRST statement of 001_bus.sql creates lar.ns_visible(ns) exactly as roadmap §2.4, and every policy (lar.events included) uses it; the
   SECURITY DEFINER function lar.ensure_partitions() owned by lar_migrate (roadmap §2.4a: 3 months ahead, drop after 13 months, move
   DEFAULT rows) with EXECUTE granted to lar_relay only; the relay calls it at startup and every 6 h and raises
   lar.ops.partition.default_rows. Idempotency: the unpartitioned table lar.event_dedupe(ns, source, dedupe_key, event_id UNIQUE,
   event_time, created_at, PRIMARY KEY (ns, source, dedupe_key)) with RLS exactly as roadmap §2.4 (purge after 30 days inside lar.ensure_partitions(), v1.8; v1.9: lar.origin_jti rows after 24 h too; it also calls lar.ensure_partitions_s8() when
   that function exists).
3. lar_bus.py (single file, copied verbatim into lar-core/, mcp-gateway/ and langgraph-supervisor/ (v1.8); a test asserts the copies are identical): publish(envelope)
   validates against the schema; id and time are set ONCE by the caller (a helper new_envelope() fills them; publish never regenerates
   them and returns the stored envelope, so a retry resends the same id/time); in one transaction it inserts into lar.event_dedupe with
   dedupe_key = coalesce(idempotency_key, id) ON CONFLICT DO NOTHING RETURNING event_id; if no row is returned it returns the existing
   event_id without inserting; otherwise it inserts into lar.events, then NOTIFY lar_events (wake-up only).
4. extend lar-core/ from MIG.1 into the lar_core service (FastAPI, psycopg[binary], redis, jsonschema, python-ulid, pytest):
   relay loop: LISTEN lar_events + 1 s poll; SELECT ... WHERE published_at IS NULL ORDER BY time LIMIT 500 FOR UPDATE SKIP LOCKED ->
   XADD lar:events:v1 MINID ~<7 days> * id <id> env <json> -> UPDATE published_at; create consumer groups ui, activity, trust, proactive,
   memory (MKSTREAM, ignore BUSYGROUP); POST /bus/v1/events (for n8n, LiteLLM hooks and lar_egress; requires an iss=svc:<service> X-Lar-Identity token (§2.3a) and a binding
   in personal-assistant/lar/services.yaml, which you create deny-all; no shared key); GET /lar/health and GET /health (same handler; v1.8:
   every lar_core route lives under /lar/v1/ or is /lar/health, so nginx passes /lar/... unchanged, roadmap §12.2 "Paths"; v1.9: /d/ is the
   one deliberate second prefix, reserved for S8.4's delivery links).
5. docker-compose.yml: lar_bus (redis image pinned like the existing redis service, command --appendonly yes --maxmemory 192mb
   --maxmemory-policy noeviction, limit 256M / 0.25 CPU, volume lar_bus_data, 172.20.0.41, no published ports); lar_core (build ./lar-core, 172.20.0.40,
   limits 1024M / 1.0 CPU with a 1024M memory reservation (roadmap §10.3c), the x-lar-egress anchor from CONTRACT.0 (v1.7; the proxy
   wrapper first in lar-core's ENTRYPOINT), depends_on postgres and lar_bus, env LAR_DB_URL, LAR_BUS_URL=redis://lar_bus:6379/0; compose secrets for its own svc:lar_core identity key). No published ports.
6. env.example (or the repo's existing example env file): document LAR_DB_URL and LAR_BUS_URL; lifeforge.sh generate-secrets creates the
   svc identity keypairs under secrets/identity/ (0400, git-ignored) if missing. v1.9 (roadmap §2.3a "Compose overrides"): generate-secrets
   also writes or replaces the single COMPOSE_FILE= and COMPOSE_PATH_SEPARATOR=: lines in .env, computed exactly as
   scripts/lar-compose-env.sh computes them from compose/lar/FILES (idempotent; test: two runs give one identical line). No LAR_INTERNAL_KEY. v1.7: n8n-workflows/lar/lar-identity-sign.js,
   a Code-node snippet that signs an iss=svc:n8n token with Node's crypto Ed25519 (v1.8 key source: n8n Code nodes cannot read stored credentials, so the key comes from the env var LAR_N8N_IDENTITY_KEY,
   loaded for n8n in compose/lar/s0.yml from env_file secrets/identity/n8n.env (git-ignored, written by generate-secrets) together with
   N8N_BLOCK_ENV_ACCESS_IN_NODE=false and NODE_FUNCTION_ALLOW_BUILTIN=crypto; residual: Code nodes can read n8n's env, and workflows change only
   through gated commit tools or the owner's n8n UI; the binding is human step L-GATE; both settings are build check U-N8N-1).
7. scripts/smoke-test.sh: py_compile lar-core/*.py; validate a sample envelope against the frozen schema.
8. Secret store (roadmap §10.4a): migration 001a_secrets (lar.secrets + lar.shred_keys, ns + RLS), lar-core/secrets.py (XChaCha20-
   Poly1305 envelope encryption, KEK from the compose secret /run/secrets/lar_secrets_kek; put/get/rotate/shred; never writes .env).
9. lar-core/llm.py: the frozen llm.call() interface (§2.3a) with a classify.check stub that returns local_only (fails closed to
   lar-local) until CL.1's stage file lar-core/stages/s11_clearance.py is loaded (v1.8 wording); every model call in Lar code must use it.
10. Frozen v1.6 interfaces in lar_core (platform files lar-core/{identity,route_check,route_decide}.py and lar-core/routers/__init__.py):
   (a) identity verifier for X-Lar-Identity (Ed25519, issuers edge|owui|svc:*, X-Lar-NS must match, jti replay cache: lar.origin_jti in Postgres, v1.9, with the lar_bus set as a fast pre-check) used by
   every router; the svc:lar_core signer sign_svc(aud, ns, act) (v1.8: carries act for the dispatcher, scheduler and delegation executor; v1.9: the scheduler and delegation executor reach it only through S3.1's start_run); act verification
   through lar.act_scope_valid(scope, sub, ns, origin_jti, act_exp) (v1.8, SECURITY DEFINER in 001_bus.sql per roadmap §2.3a; v1.9: turn
   passes on the lar.agent.run.started event OR on a lar.origin_jti row (verified edge/owui jti, same ns and sub, act_exp <= verified_at +
   15 min); 001_bus.sql also creates lar.origin_jti (jti, aud, ns, sub, iss, verified_at, exp; PK (jti, aud); ns + RLS), which this verifier
   fills on every accepted edge/owui token and which is the replay cache of record; delegation:/schedule: call lar.act_scope_delegation / lar.act_scope_schedule only if they exist, else false); (b) app.py auto-discovers lar-core/routers/s<N>_*.py, so no later slice edits app.py; (c) POST
   /lar/v1/route/check per roadmap §2.3a as a pipeline of registered stages with stubs: clearance -> local_only (CL.1 registers the real
   one), routing -> requested alias if its lar_privacy allows the cleared class else lar-local (S5.4 registers route.decide), canary -> no
   token (S9.2 registers it); it maps the Open WebUI user to a principal through lar.identities only for calls carrying the owui LiteLLM key
   and returns {model, redactions, decision_id, canary_token, local_slot}; (d) route.decide() stub used by the dispatcher, scheduler and
   route/check; (e) v1.7 stage registry (§2.3a): lar-core/stages/__init__.py imports every lar-core/stages/s<N>_*.py at startup, keeps
   placeholders for clearance (local_only), routing (requested alias if allowed, else lar-local), local_queue (FIFO with the lease API),
   canary (no token) and witness_sign (raises WITNESS_UNAVAILABLE), refuses to start on two files for one slot, emits lar.ops.stage.loaded per slot and serves GET
   /lar/v1/health/stages; llm.call(), route_check.py and route_decide.py resolve only through stages.get(slot). Correction to (c): the
   endpoint accepts only iss=svc:litellm tokens and takes owui_user from that caller (no virtual-key header check in lar_core).
TESTS (pytest; ephemeral Postgres via initdb/pg_ctl if the binary is available, fakeredis; no compose stack): schema accepts/rejects samples; duplicate
idempotency key inserts once, and a retried publish of the same envelope (same id/time, or same idempotency key with a new id) never
inserts a second lar.events row (also across a month boundary); relay publishes each event exactly once under two concurrent relays; consumer groups exist; privacy class
preserved in the stream entry.
DONE WHEN (static): docker compose config -q passes; with an ephemeral Postgres (or marked LIVE) and fakeredis: an envelope without
namespace is rejected by the coordinator's frozen schema, publish -> outbox -> XADD happens exactly once under two concurrent relays,
lar.events rows carry ns and RLS blocks other namespaces; secrets module put/get/rotate/shred tests; llm.call stub returns local_only
routing. tests/contracts/test_migration_ns_rls.py passes (offline) for every migration this slice adds. Route/check contract tests: with all stubs it returns lar-local for a local_only span and the requested cloud alias only for public spans; a fake stage registered later replaces the stub without editing route_check.py; identity tests reject unsigned, forged, expired and replayed tokens; the dedupe test passes. v1.7: tests/contracts/test_stage_loading.py passes with every slot expected: placeholder, and a fake stage file for a slot replaces the placeholder at startup while two files for one slot make startup refuse. LIVE (§18.3 L-BUS.1): XRANGE on the running lar_bus.
PR: "BUS.1: Lar event bus v1 (outbox + lar_bus + lar_core skeleton)".
```

---

## 18. Open points and what stays unverified [U]

### 18.1 Open points for the owner
| Open point | Why | Default until answered |
|---|---|---|
| Final wording of `personal-assistant/lar/VALUES.md` (item 45) | the owner gave the order (your time, your privacy, your judgment); the sentences are a template | template from the Sovereignty Loop chapter, committed for review in the CONTRACT.0 commit of the marathon run |
| Numbering judgment for item 27 | coding agents as tools could be folded into item 2; this document counts it separately (45 items); folding gives 44 | separate item |
| Duplicate submissions of 4 Dec 2026 | the circadian and truth-filter texts were each sent twice (as 36/38 and 37/43) | recorded once as 36 and 37; slots 38 and 43 hold budget-aware scheduling and learned model selection |
| Subscription limit figures (Claude, Cursor) | not published reliably | count-only |
| Recipient time zones and working hours (item 36) | not in any connector yet | owner-entered per contact |
| Physical recovery trigger (46, 47) | the host is a VM; a GPIO LED and button need USB passthrough of a GPIO/HID device, otherwise the fallback is the console/serial TTY | serial-console fallback |
| Household members for item 58 | who besides the owner gets a namespace, and which resources are joint (family calendar, NAS) | owner only; joint namespace created on first two-party approval |
| Witness categories for item 66 | which decision categories are opted in | none until the owner opts in |
| Environment profiles for item 55 | the owner's hospital, work and travel networks and places | unknown networks are passive |
| Floor alert channel | must not depend on Lar; ntfy is in the stack Lar uses | console + local alert log; ntfy push as a best-effort copy |
| **VM size (v1.5, corrected in v1.6 and v1.7)** | the compose comment says "1-vCPU host", the README recommends 8 GB+; every service now has a limit and the full set sums to 12,272 MB (§10.3c, v1.7) plus ≈ 1.7 GB OS headroom, so 14 GB is recommended | plan for 14 GB / ≥ 4 vCPU (or 12 GB without browserless, mcp-playwright and AFFiNE); the 8 GB container profile (7,792 MB, needs a ≥ 10 GB VM) turns off Ollama, browserless, mcp-playwright, AFFiNE, agent_runner and lar_sandbox, so `local_only` work is deferred |
| **Off-box backup target (v1.5)** | restic needs a target and a credential (§10.3a) | backups run to local staging only and a card reports "no off-box copy" daily |
| **External heartbeat service (v1.5)** | self-hosted Healthchecks on another owner machine, or a hosted account (§10.5a) | senders built and disabled |
| **Quarterly offline drill (v1.6)** | the monthly drill cannot decrypt the offline-key bundle (§10.3a) | a quarterly reminder card; the owner runs L-DRILL-Q at the console |
| **Recovery images (v1.6)** | `restore-images` loads `docker save` archives from LARRECOVERY instead of pulling (§11.2); the volume must be large enough | owner sizes the volume at the offline rebuild |
| **LAN step-up method (v1.7)** | a LAN source IP alone may not confirm tier-2 or external/irreversible proposals (§2.3a `amr`) | Pocket ID passkey step-up; until it is configured, such confirms work only from the tailnet |
| **LAN owner CIDRs (v1.7)** | `LAR_LAN_OWNER_CIDRS` maps LAN clients to the owner for the dashboard stream | empty: LAN stream disabled (fail closed) |
| **Staged update cadence (v1.7)** | the weekly cron now stages images and waits for a console signature (§11.3) | weekly staging; nothing changes until the owner promotes |
| **Service bindings (v1.7)** | `svc:n8n` (and other services) need an owner binding to a namespace to publish events or commit (§2.3a) | none: unbound services get 403; n8n commit workflows wait for L-GATE |
| **n8n Code-node env access (v1.8)** | n8n signs its `svc:n8n` token in a Code node, which needs `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` (every Code node can then read n8n's env) (§17.2 BUS.1 step 6) | enabled for the signing snippet; workflow changes stay gated; without it n8n cannot publish or commit (403) |
| **AFFiNE Redis eviction (v1.8)** | `affine_redis` gets a 48 MB `maxmemory` inside its 64 MB limit (§10.3c) | `volatile-lru`; `noeviction` if U-AFR-1 fails |
| **Shadow observation window (v1.5)** | whether to run the live gate in shadow for up to 14 days before enforce (§4.3a) | enforce from first start |
| **Documentation and licensing (v1.5, minor)** | ADRs for the big choices, household-member docs, accessibility notes, a licence review of new dependencies (SBOM, §10.2a) | ADRs written by the coordinator as `docs/lar/adr/` stubs; licence list generated from the SBOM |

### 18.2 Unverified technical points

| Item | Why unverified | How to verify |
|---|---|---|
| Open WebUI → LiteLLM connection and its MCP/tool server connections | stored in the Open WebUI admin DB, not in the repo | Admin → Settings → Connections / Tools on the running instance |
| LiteLLM `router_settings.fallbacks` shape for the pinned image | image pinned by digest; docs track latest | `docker compose exec litellm litellm --version` and test config |
| Tailscale image digest for `ts_lar` | must be pinned at build time | `docker buildx imagetools inspect tailscale/tailscale:stable` |
| Claude Code / Cursor CLI stream-json flags and usage fields | CLIs change frequently | `claude --help`, `agent --help` inside agent_runner |
| Claude subscription usage parsing and all subscription limit figures | not published reliably | owner enters limits; count-only until then |
| DOCKER-USER rules interplay with Gluetun / VPN profile | needs a live host test | apply on a test window with `iptables -L DOCKER-USER -v` before/after |
| Exact `X-LangGraph-Supervised` header usage by callers | header honoured in the gateway; callers outside the repo unknown | gateway access logs for that header |
| LiteLLM spend endpoint available in the pinned image | version-dependent | call `/spend/logs` on the running proxy |
| Open WebUI native memory configuration | not set in compose | Admin settings |
| Open WebUI variables `ENABLE_OLLAMA_API`, `ENABLE_FORWARD_USER_INFO_HEADERS` and the forwarded header names for the pinned image (§3.1a) | version-dependent | Open WebUI env docs for the pinned version; check request headers at LiteLLM |
| Docker compose `secrets:` with a file source on the host's compose version (§10.4a) | compose-version dependent | `docker compose config` shows the secret; file appears read-only at `/run/secrets/` |
| Leaderboard priors (values) | snapshot taken at S5.3 build time | dated `model_priors.yaml` |
| Container egress path when Gluetun runs with `network_mode: host` | depends on host routing tables and Docker NAT | live test: `verify-vpn-egress` from inside `lar_core` with Gluetun up and down |
| Gluetun control endpoints beyond `/v1/publicip/ip` for v3.40.0 | only `/v1/publicip/ip` and `/v1/openvpn/status` are used in the repo [V] | query the control server on the host |
| MinIO ILM transition to a second MinIO tier (`mc ilm tier add minio`) on the pinned image | version-dependent | test against `minio_cold` in a test project |
| MinIO object access times | MinIO tracks last-modified, not last-access, by default | use `last_modified` or enable audit logging |
| MinIO server-side encryption | needs KMS (KES), not configured in compose | `age` encryption of snapshots and fallback files instead |
| sudo I/O logging (`log_output`) and `iolog_dir` on the host's sudo version | distro-dependent | `sudo -V` on the host |
| udev `ID_FS_LABEL` matching for the host's disks and the systemd template unit | host-dependent | test with a labelled USB disk |
| Provider batch API availability via the pinned LiteLLM | provider- and version-dependent | LiteLLM `/batches` on the running proxy |
| Browser time-zone reporting for item 36 | dashboard change not yet built | S5.4 implementation |
| SPF/DKIM/DMARC data for the truth filter (item 37) | no mail connector in dev [V] | arrives with the mail connector |
| GPIO/USB HID passthrough to the VM (46, 47) | hypervisor-dependent | test a USB HID button with `evtest` inside the VM; else serial console |
| Pi-hole v6 query-log and retention setting names (48) | the repo has logging off; v6 moved settings to `pihole.toml` | `pihole-FTL --config` on the running container |
| auditd availability on the host (47) | not installed by the repo | `systemctl status auditd`; `auditctl -s` |
| auditd `-e 2` (immutable rules) | rules can only change after a reboot | owner accepts reboot-to-change; test in a VM snapshot first |
| minisign on the host (46, 47, 49) | not installed by the repo | `minisign -v`; package or static binary |
| Local registry mirror for restore-images (46) | no registry service in compose | v1.6/1.7: restore from `docker save` tarballs on the recovery volume, matched by image ID (build check U-IMG-1) |
| Qdrant static binary version parity (49) | compose pins an image tag; the systemd unit needs the matching release binary | compare `/` version endpoint before and after the move; snapshot first |
| DoH/DoT endpoint lists for dnswatch (48) | lists change over time | dated list in `host/floor/dnswatch/doh.txt` |
| iOS Web Push and install behaviour (50) | Home Screen PWAs only, iOS/iPadOS 16.4+; permission must come from a user gesture | test on the owner's iPhone with the installed PWA |
| Tailscale Serve identity header name (50, 58) | header naming per pinned Tailscale version | build check U-EDGE-2 below |
| Tailnet HTTPS certificate for the PWA origin (50) | needs MagicDNS + HTTPS enabled in the tailnet | `tailscale cert` / Serve status |
| Open WebUI → lar_core identity propagation (58) | Open WebUI forwarded-user headers or OAuth token pass-through are version-dependent | check the pinned Open WebUI version's settings |
| Pocket ID re-auth with `prompt=login` or passkey for the profile toggle (58) | OIDC behaviour of the pinned Pocket ID | test against `auth.*` |
| Browser access to DHCP/SSID (55) | not available to web apps; needs the optional `lar-envd` helper | documented; manual tag fallback |
| Captive-portal probe from the PWA (55) | CSP `connect-src 'self'` blocks cross-origin probes; probe must go through `lar_core` or a same-origin path | implement as same-origin probe; verify on a guest network |
| Multilingual embedding model within limits (65) | the current embedding model is English-centric (all-MiniLM-L6-v2) [V] | benchmark a local multilingual model in lar_core |
| `tika_minio_processor` with a scoped MinIO user (54) | it uses root credentials today [V] | follow-on hardening, owner decision |
| Postgres RLS overhead on `lar.events` (58) | volume-dependent | benchmark in the integration pass |
| `langgraph_supervisor` callers for the runtime review | header-based delegation; callers outside the repo unknown | gateway access logs |

**Build-time checks (v1.7).** These details can only be settled on the real images, host or VM, so the roadmap does not guess them. The marathon writes each one into `docs/lar/MARATHON_LOG.md` under "Build-time checks". The owner (or the coordinator on a test host) runs it before the matching live check. A failed check parks the slice it names with the finding; it never widens a rule.

| ID | Detail | Command | Expected result | If not |
|---|---|---|---|---|
| U-EDGE-0 | `mcp_gateway` port (already [V] 9002 from `mcp-gateway/Dockerfile` L20–22; re-check on the built image) | `docker compose exec mcp_gateway sh -c 'ss -ltnp \|\| netstat -ltn'` | a listener on `0.0.0.0:9002` | fix the gateway `proxy_pass` lines (`/_lar_auth` §12.2, `/_lar_auth_lan` S3.1 step 3, `/lar/proposals/` S2.1 step 10) to the shown port |
| U-EDGE-1 | `--ctstate DNAT` matches published-port traffic (S1.5 LF-EDGE, §3.2) | `iptables -L DOCKER-USER -v -n` after a LAN request to `https://lf.lan`, then `docker compose exec lar_egress python -c "import socket; socket.create_connection(('1.1.1.1',443),3)"` | the LF-EDGE jump counter rises for the LAN request; the container connection succeeds (no LF-EDGE hit) | park S1.5; use `-i <external NIC>` from `ip route show default` instead of `--ctstate DNAT` |
| U-EDGE-2 | Serve identity header name for the pinned Tailscale image | `docker compose logs nginx` with `log_format` temporarily adding `$http_tailscale_user_login`, then open `https://lar.<tailnet>.ts.net/lar/v1/health/stages` from a tailnet device | the owner's login appears in the log field | set the header name in `/auth/edge` and the nginx strip line to the observed name |
| U-EDGE-3 | nginx sees the real LAN client address on the published port (userland proxy or NAT) | from a LAN laptop `curl -k https://lf.lan/assistant/stream -o /dev/null`; `docker compose exec nginx tail -1 /var/log/nginx/access.log` | the LAN laptop's IP, not `172.20.0.1` | leave `LAR_LAN_OWNER_CIDRS` empty (LAN stream disabled, fail closed) and record it |
| U-EDGE-4 | (v1.8) nginx passes `/lar/…` unchanged to `lar_core`, checked through nginx and not directly against the container | from inside the ts_lar network namespace without starting any container (v1.9: a probe image outside the signed `digests.lock` would trip the floor digest check): `command -v nsenter curl` on the host, then `sudo nsenter -n -t $(docker inspect -f '{{.State.Pid}}' <ts_lar container>) curl -s -o /dev/null -w '%{http_code}\n' -H 'Tailscale-User-Login: <owner login>' http://172.29.0.2:8088/lar/health` and the same for `/lar/v1/health/stages`; the same two without the header; then `docker compose logs --since 2m lar_core \| grep -E 'GET /lar/(health\|v1/health/stages)'`; from a tailnet device `curl -s -o /dev/null -w '%{http_code}' https://lar.<tailnet>.ts.net/lar/v1/health/stages` | both commands found (util-linux `nsenter`, host `curl`); `200` for both with the header; `401` (never `404`) without it; no new container appears in `docker ps -a` and no floor `digest_mismatch` alert is written; the `lar_core` access log shows the paths `/lar/health` and `/lar/v1/health/stages` exactly; `200` from the tailnet device | a `404`, or an upstream path without `/lar`, means a `proxy_pass` carries a URI: fix it to `proxy_pass http://172.20.0.40:8000;` and re-run `test_nginx_paths.py`; if the header name differs, use the one found by U-EDGE-2; if host `curl` is missing, install it from the distro (host package, not a container) and record it |
| U-EGR-1 | each egress-subject client honours `NO_PROXY` incl. CIDR entries | `docker compose exec litellm python -c "import urllib.request as u; print(u.urlopen('http://172.20.0.13:11434/api/tags',timeout=3).status)"` and the same from `lar_core` to `http://lar-qdrant-host:6343/readyz` | `200` for both, with no CONNECT line in the `lar_egress` log | the explicit IP list in `NO_PROXY` already covers it; if a client still proxies, park its owner slice |
| U-EGR-4 | (v1.8) intra-bridge traffic from the fetchers passes DOCKER-USER (`br_netfilter`) | `sysctl net.bridge.bridge-nf-call-iptables`; with the fetcher rules installed: `docker compose exec mcp-fetch python3 -c "import socket; socket.create_connection(('172.20.0.15',5678),3)"` (n8n is 172.20.0.15 [V docker-compose.yml]), then `iptables -L DOCKER-USER -v -n` | `= 1`; the connection times out and the fetcher drop counter rises | the `NO_PROXY` profile and the proxy's private-range deny remain the enforcement; additionally move `mcp-fetch`/`mcp-playwright` onto an internal network with only `n8n` (its MCP Client nodes are the fetchers' callers [V docker-compose.yml L895–897]; v1.9) and `lar_egress` (`networks: !reset` in `compose/lar/s8.yml`, U-COMPOSE-1) and record it |
| U-EGR-2 | original entrypoint and `/bin/sh` in the third-party `litellm` image (credential wrapper) | `docker image inspect --format '{{json .Config.Entrypoint}} {{json .Config.Cmd}}' <litellm image>`; `docker run --rm --entrypoint /bin/sh <litellm image> -c 'echo ok'` | a non-empty entrypoint and `ok` | source-IP-only proxy auth for litellm (static IP, `NET_RAW` dropped), recorded in the PR |
| U-EGR-3 | the pinned LiteLLM's HTTP client honours `HTTPS_PROXY` | with the DOCKER-USER egress rules installed, `curl -s http://172.20.0.28:4000/v1/chat/completions -H "Authorization: Bearer <lar test key>" -d '{"model":"lar-fast","messages":[{"role":"user","content":"ping"}]}'` | HTTP 200 and a `CONNECT <provider host>:443 caller=litellm` line in the `lar_egress` log | cloud routes stay down (fail closed, `lar-local` keeps working); park S1.3 with the finding |
| U-IMG-1 | image ID stable across `docker save`/`docker load`, and the VM's image store | `docker info -f '{{.Driver}} {{.DriverStatus}}'`; `id1=$(docker image inspect -f '{{.Id}}' <img>); docker save <img> \| docker load; docker image inspect -f '{{.Id}}' <img>` | the same ID before and after (RepoDigests may be empty) | record the loaded IDs in the lock at the offline rebuild (L-LOCK) |
| U-OWUI-1 | Open WebUI forwarded-user header names and `ENABLE_FORWARD_USER_INFO_HEADERS` for the pinned image | send one chat in Open WebUI and log request headers at the LiteLLM hook (`LAR_HOOK_DEBUG_HEADERS=1` in a test stack) | `X-OpenWebUI-User-*` headers (or the documented names) present | set the names in the hook and in `/auth/edge`'s owui path |
| U-OWUI-2 | (v1.8) the same forwarded-user headers reach `mcp_gateway` on Open WebUI **tool-server** calls (`POST /call/{tool}`), which the `iss=owui` mint needs | call a read tool from an Open WebUI chat with `LAR_GATEWAY_DEBUG_HEADERS=1` in a test stack; `docker compose logs mcp_gateway \| grep X-OpenWebUI-User` | the user headers are present on the `/call/…` request | Open WebUI tool calls stay legacy calls (baseline reads and drafts only, commits 403 in enforce); the owner commits through the Lar card or PWA instead; record it in the PR, no other fallback |
| U-PW-1 | `@playwright/mcp` `--config` flag and proxy keys for the pinned version | `docker compose run --rm mcp-playwright --help` | `--config` listed; config schema has `browser.launchOptions.proxy` | the DOCKER-USER drop stays the backstop; fix the keys |
| U-N8N-1 | the pinned n8n Code node may use Node's `crypto` (Ed25519 signing for `svc:n8n`) and read the key from `$env` (v1.8) | `docker compose exec n8n printenv NODE_FUNCTION_ALLOW_BUILTIN N8N_BLOCK_ENV_ACCESS_IN_NODE`; run the snippet in a test workflow (it reads `$env.LAR_N8N_IDENTITY_KEY`) | `crypto` allowed (or `*`), env access not blocked; the signed token verifies against `secrets/identity/n8n.pub` | set `NODE_FUNCTION_ALLOW_BUILTIN=crypto` for n8n in `compose/lar/s0.yml`; until then n8n cannot publish (403, fail closed) |
| U-COMPOSE-1 | (v1.8) the host's Compose reads `COMPOSE_FILE` from the environment and the project `.env`, and supports `!reset`/`!override` | v1.9: `command -v docker-compose && docker-compose version`, then `docker compose version` (`lifeforge.sh`'s `get_docker_compose_cmd` prefers a `docker-compose` binary whenever it exists [V lifeforge.sh L618–624]); `source scripts/lar-compose-env.sh && docker compose config \| grep -A3 'litellm:'`; then in a fresh shell in the project directory `docker compose config --services` and `docker compose config \| grep QDRANT_URI` | no `docker-compose` binary, or one reporting v2 ≥ 2.24; `docker compose` version ≥ 2.24; both renders show the override keys (litellm wrapper entrypoint, Open WebUI `QDRANT_URI=http://lar-qdrant-host:6333`) | if `.env` is not honoured, manual commands must source `lar-compose-env.sh` (the playbooks say so; scripts already do); if `!reset` is missing, no slice may remove a key (none does); if a v1 `docker-compose` is installed, the owner removes it or replaces it with the v2 standalone binary at the console and records it (v1.9), because `lifeforge.sh` would otherwise use it and ignore `!reset` |
| U-AFR-1 | (v1.8) AFFiNE works with `affine_redis` capped at `--maxmemory 48mb --maxmemory-policy volatile-lru` inside its 64 MB limit | open and edit a document in AFFiNE; `docker compose exec affine_redis redis-cli info memory \| grep -E 'used_memory_human\|maxmemory_human'`; `docker inspect -f '{{.State.OOMKilled}}' affine_redis` | edits sync; used memory ≤ 48 MB; `OOMKilled=false` | use `--maxmemory-policy noeviction` (AFFiNE gets write errors instead of an OOM kill, card) and record it; the budget stays unchanged |
| U-LLM-1 | whether the pinned LiteLLM re-runs pre-call hooks on fallback | static test asserts `fallbacks=[]` for `lar-local` either way; live: force a provider error in a test stack | no fallback leaves the box | none needed (empty list) |

---

### 18.3 Post-run human verification (live checks, v1.5; v1.6 additions marked)
These checks need the running stack, real keys, the tailnet, the host or a phone. They are **not** marathon completion criteria (§17.0 rule 7). The marathon writes each one into `docs/lar/MARATHON_LOG.md` under "Post-run verification" with exact commands; the owner runs them after merging.

| Id | Check | Source |
|---|---|---|
| L-GATE | set `LAR_GATE_MODE=enforce` on the live host (optionally after a ≤ 14-day shadow window with a reviewed `shadow_would_deny` report); confirm the `lar.agent.gate.mode` startup event | §4.3a |
| L-S1.1 | start ollama + pull `qwen2.5:1.5b`; start `ts_lar`; node tagged; serve status 443/8443 without Funnel; a tailnet laptop sees the Open WebUI login; route check passes; with ollama stopped `lar-local` fails and `lar-default` answers via `lar-fast`; the smoke key cannot call gpt-4o; `/key/list` and `/ui` not 200; `ollama.lf.lan` denied for non-allowlisted clients; exit node and lf.lan unchanged; Open WebUI chats go through LiteLLM (no Ollama connection in its admin panel) | S1.1, §3.1a |
| L-BUS.1 | `POST /bus/v1/events` → entry in `XRANGE lar:events:v1` and in `lar.events` with `published_at` | BUS.1 |
| L-MIG.1 | `lar-migrate snapshot-test` on the real stack | MIG.1 |
| L-S2.1 | in Open WebUI, "delete task X" returns a proposal; confirming with a minted token deletes it and emits `lar.agent.proposal.executed` | S2.1 |
| L-S3.1 | the same flow shows a `needs_you` card in the Live panel within 1 s; reconnect replays missed cards | S3.1 |
| L-S4.1 | "remember that I take Fridays off" → proposed → active; "actually Thursdays" supersedes | S4.1 |
| L-S6.3 | deleting `VALUES.md` in a test stack puts Lar in read-only mode with a card | S6.3 |
| L-S7.1 | fresh stack with real keys reaches `first_value` in under 10 minutes | S7.1 |
| L-EGR.1 | install the DOCKER-USER egress rules printed by `scripts/lar-egress-rules.sh` (v1.6); then all Lar outbound traffic appears in the proxy log, a direct connection from `lar_core`, `litellm`, `mcp-fetch`, `mcp-playwright` is dropped, `lar_core`'s self-probe reports enforced, the Playwright browser reaches a page only through the proxy, and a non-allowlisted host is refused; v1.8: `docker compose exec mcp-fetch python3 -c "import urllib.request as u; u.urlopen('http://n8n:5678/healthz',timeout=3)"` fails (proxy refuses plain http), and the gateway's fetch tool called with `https://n8n:5678/webhook/x` returns an error with a `deny private range` line in the `lar_egress` log | EGR.1, §10.7 |
| L-S8.1 | stopping `lar_bus` for 2 minutes opens and closes a diagnosis | S8.1 |
| L-S8.2 | first backup reaches the off-box target with the key bundle object; first unattended monthly drill passes (bundle integrity only) | S8.2, §10.3a |
| **L-DRILL-Q (v1.6)** | **quarterly, human-run:** at the console decrypt the key bundle with the offline key into tmpfs, compare fingerprints with §10.4a, `lar-restore --keys-from-bundle` into `lar-drill`, check the assertions, wipe tmpfs, `lar-floor drill-record` | §10.3a |
| **L-TS (v1.6)** | mint `TS_LAR_AUTHKEY`, `TS_LAR_APP_AUTHKEY` (tagged, single-use) and `LAR_OWUI_LITELLM_KEY` (key_alias `owui`, `lar-*` only); create `/etc/lar/keys/` (confirm, identity, nginx edge credential); start `ts_lar_app` and confirm `lar-app` serves only `/` | S1.1, S2.1, §2.3a |
| **L-LOCK (v1.6, v1.7)** | after every `lifeforge.sh build`, and whenever the weekly cron reports a staged set (card), run `lifeforge.sh update promote` at the console (signs the union lock, rolling recreate, no outage); prepare the LARRECOVERY `images/*.tar` at the offline rebuild and check U-IMG-1 | §11.3, §11.2 |
| **L-KEYS (v1.7)** | after any key change, at the console as root run `host/libexec/lar-keybundle` (built by S9.4, v1.8; install `age` and `/etc/lar/keybundle-recipient.pub` first); check that `/var/lib/lar/keybundle/bundle-<date>.age` is newer than every file in `/etc/lar/keys/` and that the card clears; Lar never reads the plaintext keys | §2.3a, §10.3a |
| **L-EDGE (v1.7)** | run build checks U-EDGE-0…4 (v1.8: U-EDGE-4 hits `/lar/health` and a real `/lar/v1/…` route through nginx) and U-OWUI-1; from a tailnet device the dashboard and PWA load (signed token, `amr: tailnet`); from the LAN `/assistant/stream` works only from `LAR_LAN_OWNER_CIDRS`; a tier-2 confirm from the LAN asks for the Pocket ID passkey step-up | §2.3a, §12.2 |
| **L-EGRESS-B (v1.7)** | run build checks U-EGR-1…3 and U-PW-1 after L-EGR.1 | §10.7 |
| L-S8.4 | run `scripts/lar-minio-delivery-setup.sh` (creates `lar-delivery`, `lar-docs`, `lar-capture`, `lar-export`) **before** enabling capture (S11.4) and documents (S11.6), whose features stay disabled with a card until then (v1.7 order); a one-time link opens once from a tailnet device, then 410 | S8.4 |
| L-S8.5 | with Gluetun down a scheduled cloud call is held with a card | S8.5 |
| L-S9 | floor install (units, auditd, `lar-floor-lar0.service` + UFW rule, qdrant/lar-qdrant data move), digest lock signed, dry-run week, then live mode; v1.8: `lar-floor anchor-keygen` at the console and `lar-floor-witness-anchor.timer` enabled, first `anchors.jsonl` line verifies with `minisign -Vm`; `age` installed and `/etc/lar/keybundle-recipient.pub` placed for `lar-keybundle` (L-KEYS) | S9.1–S9.5 |
| L-S10.1 | install the PWA from `https://lar-app.<tailnet>.ts.net` on the owner's phone; receive a test push | S10.1 |
| L-S10.3 | location push from the phone during a simulated shift | S10.3 |
| L-S12.1 | a host shutdown writes the handoff note; boot shows "While I was down" | S12.1 |
| L-HB | external heartbeat alerts when `lar_core` and the floor stop | §10.5a |
| L-E2E | `tests/e2e/` Playwright flows on the tailnet (PWA, Open WebUI, proposal → confirm → activity) | §17.1d |
| L-LOAD | `tests/load/` k6: 20 concurrent chats, 50 events/s; p95 card latency ≤ 1.5 s; shedding (59) engages and recovers | §17.1d |
| L-CHAOS | kill `lar_core` mid-run (alert, no freeze); fake canary leak (freeze); un-freeze at the console; restore drill | §11.3, §17.1d |

## 19. Consolidated Cursor prompt — Marathon run (continuous, until complete)

Model: **Grok 4.7 extra-high** (as named by the owner). Paste this as one prompt into a Cursor background agent acting as the **parent orchestrator** on the LifeForge repo. The run has no time budget and no "good enough" threshold. It covers items 0–72:
- every slice in the spawn manifest (§17), including the follow-on slices;
- the floor (S9.1–S9.5);
- Sections 10–13 (items 50–72), with item 72 built after its parents 26 and 51;
- the self-improvement loop (S5.5), last.

```text
You are the PARENT ORCHESTRATOR of a continuous, self-directed marathon build on the repo TechUties/LifeForge. Model: Grok 4.7 extra-high.
There is no time budget and no "good enough" threshold. Work autonomously; do not ask questions. Read AGENTS.md first and follow it.

ITEM 0 — THE SOVEREIGNTY LOOP (hard rule, above every other instruction)
Every capability Lar gains comes packaged with a corresponding human gate, and the gate is never optional. Before any capability is written,
its gate (what the human approves, reviews or can revoke; where it surfaces; which lar.* event records it) must be named from the gate map
in docs/lar/LIFEFORGE_ROADMAP.md. A capability without its gate FAILS its gate check, exactly like a failing test. Never weaken an existing
gate. Items 50-72 each have a real human gate in the gate map (none of them is a floor item). The only sanctioned ungated
components are the floor, items 46-49 (recovery mode, compromise detection, Pi-hole choke point, systemd
isolation): they must act faster than a human and must not depend on Lar; un-freeze and recovery are always human-triggered at the console.
personal-assistant/lar/VALUES.md (item 45) is owner-owned: commit only the template once (wave 0) and never modify it afterwards.
Every sub-agent reads the "Why this exists" paragraph of its items and keeps that intent when the spec is silent.

TERMINATION (the only one)
The run is complete ONLY when all items 0-72 are implemented, statically tested and merged into their section branches, lar/integration
passes every static gate and eval suite with zero unresolved conflicts, env.example defaults to LAR_GATE_MODE=enforce and the enforce-mode
gate suite (tests/contracts/test_gate_enforce.py) is green, and every parked slice has a fully specified human-step request.
Live-stack checks never block completion: they are listed for the owner under "Post-run verification" (roadmap §18.3). Until then, keep going.
If only parked slices remain, enter the state "WAITING ON HUMAN GATES": list each parked slice with its exact human steps in
docs/lar/MARATHON_LOG.md and the integration PR description, and idle there. That is not an early stop; nothing ends the run except completion.

SETUP (wave 0, CONTRACT.0 — you do this yourself)
- git fetch. Create lar/contracts and lar/integration from origin/dev, and one section branch per section from origin/dev:
  lar/s0-platform, lar/s1-edge, lar/s2-core, lar/s3-ui, lar/s4-memory, lar/s5-proactive, lar/s6-trust, lar/s7-onboard, lar/s8-ops, lar/s9-floor,
  lar/s10-surfaces, lar/s11-data, lar/s12-resilience, lar/s13-reflection.
  Never commit to main or dev; never push to main.
- Commit on lar/contracts: docs/lar/LIFEFORGE_ROADMAP.md (roadmap v1.6), personal-assistant/lar/VALUES.md (template),
  docs/lar/MARATHON_LOG.md, and the FROZEN CONTRACTS in personal-assistant/lar/schemas/ + docs/lar/contracts/ (each with a version):
  bus envelope + type namespace (§2), failure-class enum (§8), card + confidence + decision-record (§5, §8), registry manifest +
  policy request/decision (§4), migration manifest (§10), alert record (§11.3), and the v1.4 amendments (§2.3a): required namespace,
  sensitivity public|personal|sensitive|secret + privacy.tags, ns columns with RLS, attention/1, handoff/1, export-connector/1,
  witness/1, semantic_diff/1, prep_dossier/1, classification span tag, and the v1.5 interfaces: llm.call/classify.check (with a
  fail-closed stub), attention queue, deepwork.stop + deadline.hard, egress proxy contract, and the v1.6 contracts: the Ed25519
  X-Lar-Identity token scheme + tests/contracts/test_identity.py, approval keys held only by mcp_gateway, /lar/v1/route/check and
  route.decide(), the router/region registry with the empty marked regions of §17.1b, tests/contracts/test_migration_ns_rls.py +
  system_tables.txt, test_egress_env.py, test_resource_budget.py, digests.lock v2 and the backup manifest format. v1.7 additions: the stage
  registry (docs/lar/contracts/stages.yaml, every slot expected: placeholder, tests/contracts/test_stage_loading.py), the event content
  rule (labels.yaml, tests/contracts/test_event_content_free.py), the act/amr claims, key split and route/check caller auth in
  test_identity.py, legacy_tools.txt (baseline tool list), the witness_sign slot + fake, the x-lar-egress anchor and lar_egress_net in the
  coordinator region of docker-compose.yml with egress-service.yaml (frozen NO_PROXY literals), compose/lar/ with an empty file per
  section + the compose_cmd change + test_compose_overrides.py, test_ownership.py, and the gate test test_gate_enforce.py. v1.8 additions:
  the relayed-call rules (supervisor delegation ticket, act scopes, lar.act_scope_valid with act_exp and lar.origin_jti, v1.9) + tests/contracts/test_relay_act.py; the dispatcher entry point start_run(ns, act, origin) + its contract fake (v1.9); compose/lar/FILES,
  scripts/lar-compose-env.sh (sourced by lifeforge.sh and the existing scripts) + tests/contracts/test_compose_invocations.py; the two
  egress profiles (internal_clients, untrusted_fetchers) in egress-service.yaml; the frozen wrapper compose/lar/proxy-env.sh; the lar_core
  route prefix rule (/lar/v1/, /lar/health; v1.9: /d/ as the deliberate second prefix for S8.4 delivery links, no URI on location /d/) + tests/contracts/test_nginx_paths.py; the witness head-copy and anchor-record formats (§15.5);
  the key-bundle builder rules (§2.3a); and per-type data schemas for event types the §2.3 table omits (lar.ops.stage.loaded,
  lar.ops.partition.default_rows, lar.agent.gate.mode, lar.agent.gate.shadow_would_deny, lar.agent.run.started|finished,
  lar.sched.trigger.fired, lar.ops.backup.drill_passed|drill_failed|offline_drill_recorded, lar.ops.key.rotated). v1.9 additions:
  lar.origin_jti and the act_exp argument of lar.act_scope_valid (gateway-originated turns; ticket-matched callbacks checked against the
  ticket's act); the dispatcher entry point start_run(ns, act, origin) and its contract fake; /d/ as the second lar_core prefix (S8.4 only);
  test_relay_act.py scope cases against a real Postgres.
  Record their sha256 in docs/lar/contracts/LOCK.
  Merge lar/contracts into every section branch.
- Contracts change ONLY by a versioned contract PR that you make on lar/contracts (minor = additive; major = breaking and re-queues every
  dependent slice), merged into all section branches before dependents continue.

SPAWNING
Run the waves of the spawn manifest (§17.1c) in order. Within a wave, spawn one sub-agent per section, in parallel. Give each sub-agent:
its slice prompt (the roadmap block; for follow-on slices, generate it from the cited spec chapter), the Why paragraphs of its items,
its OWNED PATHS (§17.1b), its slice branch lar/sN-<slice> cut from its section branch, the frozen contract versions, and these rules:
  - write only inside owned paths; shared files (docker-compose.yml, lifeforge.sh, nginx conf, index.html, smoke-test.sh, env.example,
    CODEOWNERS, .gitignore) only inside the section's marked region (# >>> lar:SN ... # <<< lar:SN);
  - never edit frozen contracts; propose a change to the parent instead;
  - work until the slice's DONE WHEN (static) is met and all gates pass; then hand back the branch and a checkpoint entry that lists
    its stubs and its LIVE items (appended to "Post-run verification" in MARATHON_LOG).

STATIC VERIFICATION (roadmap §17.0 rule 7)
Never start the compose stack, use real keys, the tailnet, the host or a phone to satisfy a gate. Allowed: mocks, fixtures, fakes
(respx, fakeredis, moto, in-memory Qdrant), frozen clocks, JSON Schema validation, docker compose config, nginx -t / systemd-analyze in
throwaway containers, contract tests, and an ephemeral Postgres started by the test (initdb/pg_ctl) when available. Anything else is a
LIVE item: record it, do not retry it, do not park for it.

GATES PER SLICE (all must pass)
 - owned-paths check and contract hash check (scripts/lar-contract-check.py, written by you in wave 0)
 - docker compose config -q with scripts/lar-compose-env.sh sourced (COMPOSE_FILE = docker-compose.yml plus every compose/lar/s<N>.yml, v1.8; every profile touched), env generated from env.example with dummy values
 - bash -n on lifeforge.sh, tu-vm.sh, scripts/*.sh, host/**/*.sh; shellcheck on new or changed scripts (errors fail)
 - python -m py_compile on changed .py; pytest for every tests/ directory touched; bats for host/floor/tests (S9)
 - systemd-analyze verify on every new unit file (S8, S9, S12); auditd rule syntax check (auditctl -R in a container or a static parser)
 - scripts/smoke-test.sh static checks
 - migrations: .down.sql (or down()) + manifest; `lar-migrate snapshot-test` passes (from MIG.1 on)
 - eval gates and the permanent regression suites (§7.16) for the behaviour touched
 - secret scan of the diff (gitleaks if available, else regex for sk-, tskey-, ghp_, -----BEGIN, PASSWORD=, SECRET=)
 - GATE CHECK (item 0): a table capability -> human gate -> surface -> event in the checkpoint; scripts/lar-sovereignty-check.py
   (from S2.1 on). Floor slices (S9.*) instead prove: no dependency on Lar, Docker or the network; un-freeze and recovery are human-triggered.

BUILD-TIME REVIEW (you, before merging a slice into its section branch)
Check the diff against the contract checklist: owned paths only; contract hashes unchanged; DONE WHEN met; gates green; gate-check table
present and matching the gate map; the items' Why paragraphs respected; no secret; no weakened control. Then merge the slice branch into
its section branch (--no-ff) and append the checkpoint: slice, items, sha, gates, gate-check table, deviations, human steps.
The RUNTIME review is built by S6: langgraph_supervisor gets a decisionEcho step (signed policy decision id required before toolInvocation)
on top of its existing executionVerification.

BETWEEN WAVES
 - INTEGRATION PASS: merge every section branch into lar/integration; resolve shared-file regions yourself; run all gates on the result,
   plus `lar-migrate snapshot-test` on the full migration chain. Conflicts are resolved before the next wave starts; zero unresolved.
 - EVAL PASS: run every permanent suite (prompt injection, stale data, spoofed provenance, abstention, values drift, authorship) and the
   values drift metric. A regression re-queues the responsible slice with the failure notes.

RETRY THEN PARK (the run never stops; each slice's loop is bounded; roadmap §17.0 rules 4 and 9)
Before spawning a slice, run the OWNERSHIP PREFLIGHT: compare every path the prompt writes with §17.1b and the region map; fix the spec
first (this is not an attempt). A failed attempt is ANY failure: DONE WHEN, any gate (owned paths, contract hash, compose, tests), review
rejection, crash/timeout, or an integration/eval re-queue or stub re-test. Every kind counts and alternating kinds never resets the count.
 1. first failed attempt: the same sub-agent fixes it using the failure output;
 2. second consecutive failed attempt of any kind: PARK the slice with a written owner question naming both failures. Instead of
    parking you may re-scope the slice or fix its spec and respawn a fresh sub-agent once; that respawn is still counted;
 3. hard cap: 4 attempts per slice over the whole run, re-queues included; the 4th failure parks it whatever the pattern.
Log every attempt with its kind and count in the checkpoint.

PAUSE-AND-PARK (security and sovereignty; the run continues on every other slice)
Park a slice (finish all repo-side work, then mark it PARKED) when it needs:
 - a real secret, auth key, API key, Tailscale key or OAuth login;
 - a live-host or running-stack change: systemd, auditd, sudoers, users, UFW/iptables/DOCKER-USER/egress firewall, udev, mounts, disks,
   Tailscale ACL/keys/host tailscaled, GPIO or USB passthrough, Docker daemon config, Gluetun/Pi-hole config, live MinIO or databases;
 - a destructive operation (deleting volumes or data, dropping tables outside new lar migrations, force-push, history rewrite, removing
   existing services or workflows);
 - a push to main;
 - a spec-vs-repo contradiction that touches a security property or a human gate (record both readings; never guess).
For each parked slice write in MARATHON_LOG.md: what is blocked, the exact human steps (commands, files, expected output), how to verify,
and what resumes afterwards. Never perform the parked step. Anything that depends only on the parked step waits; everything else continues.

KNOWN HUMAN STEPS (always parked, never performed)
 - Tailscale auth key, tailnet policy, MagicDNS/HTTPS, pulling Ollama models
 - `lar` host user, /etc/sudoers.d/50-lar, root-owned wrappers in /usr/local/libexec/lar, /etc/lar/confirm.pub, lar-hostd
 - v1.6 keys: /etc/lar/keys/confirm.key (sk_confirm, readable only by the mcp_gateway compose secret), identity signing keys (edge, owui,
   one per svc), the nginx edge credential include, TS_LAR_APP_AUTHKEY, LAR_OWUI_LITELLM_KEY (§18.3 L-TS)
 - installing the DOCKER-USER egress rules (scripts/lar-egress-rules.sh), re-signing digests.lock after every build (L-LOCK), the
   quarterly offline restore drill (L-DRILL-Q)
 - v1.7: building the key bundle at the console as root after any key change (host/libexec/lar-keybundle, L-KEYS); promoting a staged
   weekly update (lifeforge.sh update promote: sign the union lock, rolling recreate; L-LOCK); the service bindings in
   personal-assistant/lar/services.yaml (svc:n8n etc.; L-GATE); LAR_LAN_OWNER_CIDRS and the Pocket ID passkey for LAN step-up (L-EDGE);
   the build-time checks U-* of roadmap §18.2 (L-EDGE, L-EGRESS-B, L-LOCK); the full data restore after a floor recovery
   (host/libexec/lar-restore at the console)
 - v1.8: the floor anchor key (lar-floor anchor-keygen, L-S9); installing age and /etc/lar/keybundle-recipient.pub, and the root-only
   /etc/lar/keys/restic.pass copy (L-KEYS, L-S8.2); installing the fetcher DOCKER-USER rules (L-EGR.1); U-COMPOSE-1, U-EDGE-4, U-EGR-4,
   U-OWUI-2 and U-AFR-1
 - v1.9: on a restic password rotation, refresh and verify /etc/lar/keys/restic.pass before removing the old key, then rebuild the bundle
   (§10.4a row, L-KEYS); remove or replace a v1 docker-compose binary if U-COMPOSE-1 finds one
 - installing floor units (systemd), auditd rules (-e 2 implies a reboot to change them), qdrant.service, the LARRECOVERY volume,
   minisign and age keys, GPIO/USB HID passthrough on the VM (or the serial-console fallback), Pi-hole query logging and retention
 - udev rules, mounts, formatting disks, moving Docker volumes; host firewall and egress rules; Gluetun or Pi-hole changes
 - live MinIO setup (scripts/lar-minio-delivery-setup.sh, incl. buckets lar-docs, lar-capture, lar-export); budgets, VALUES.md wording,
   circadian confirmation, lanes and delegations
 - VAPID private key into .env (scripts/lar-vapid-keygen.sh prints it); installing tools/lar-envd on the owner's devices; trusting the
   tailnet HTTPS name on devices; enabling Pocket ID OIDC for additional household members (item 58)
 - lar-shutdown.service install (item 60); lar-witness user + witness key generation (item 66); sessionwatch unit install (S9.5)
 - first real credentials for any source onboarded through item 51 (entered by the owner in the credential form)
 - /etc/lar/secrets.kek (secret-store KEK), the off-box backup target and its credential, the external heartbeat URL, the lar-floor-lar0
   unit + UFW rule for Qdrant, the live LAR_GATE_MODE flip, and every item of "Post-run verification" (roadmap §18.3)

RULES
 - Never weaken an existing control (nginx allowlists, approval checks, kill switch, Funnel guard, exposure guard). Default deny for new tools.
 - Hard policy rules stay on top and are unoverridable: authorship boundary (41), privacy, privilege tier 3, values-file-immutable.
 - Never route Claude or Cursor subscription credentials through LiteLLM or any proxy; agent_runner is owner-initiated only.
 - Ollama stays within its 2 GB limit. No new published host ports; no docker.sock in any Lar service; static IPs from the slice prompts.
 - Gate mode: LAR_GATE_MODE default enforce; shadow only with LAR_GATE_SHADOW_UNTIL (<= 14 days) and never for Lar-added commit tools
   (roadmap §4.3a). Legacy (unsigned) calls have no namespace: baseline-tool reads and drafts only; legacy commit-class calls are denied
   (403 NEEDS_IDENTITY) in enforce and execute as before only in shadow; Lar-added tools return 401 without a signed token. Relayed calls
   (supervisor callback, dispatcher, scheduler, delegation executor) always carry an svc token with act and are never legacy calls (v1.8).
   v1.9: every run starts through start_run(ns, act, origin), which derives the scope from origin; a gateway-originated turn passes through
   lar.origin_jti; a ticket-matched supervisor callback is checked against its ticket's act, never re-scoped.
 - Every compose call runs with scripts/lar-compose-env.sh sourced (full file set, no -f); nothing swaps an image outside the staged-then-sign
   flow (v1.8).
 - Every model call goes through llm.call() (clearance); every outbound request goes through lar_egress (network-enforced, §10.7);
   Open WebUI goes through LiteLLM and /lar/v1/route/check. Identity is only the signed X-Lar-Identity token; only mcp_gateway holds
   approval and edge/owui signing keys. Every lar.* table has ns + RLS (test_migration_ns_rls).
 - The self-improvement loop (S5.5) runs last and only proposes draft PRs; it may never touch VALUES.md, policy hard rules, host/floor/**
   or host/sudoers/**.
 - Namespaces (item 58): every query runs with SET lar.ns; never read across namespaces; joint merges need every affected person.
 - Classification (item 53): call classify.check before any non-local destination; secret never leaves the box.
 - Item 72's parents are 26 and 51: reuse their implementations, do not duplicate them.
 - Schedules in Europe/Zurich; stored timestamps in UTC.

REPORTING
Keep docs/lar/MARATHON_LOG.md current after every slice, integration pass and eval pass. Open ONE draft PR lar/integration -> dev titled
"Lar marathon build" and keep its description current: items 0-72 with status (merged / parked) and the section branch, gate-check tables,
eval results, contract versions, deviations, the parked list with exact human steps in order, the post-run verification list (§18.3), and rollback (git revert per merge commit;
lar-migrate down; compose services to remove; floor units to disable).
```

---

## 20. Sources

- Repo: https://github.com/TechUties/LifeForge/tree/dev (commit `922c311`, shallow clone on the planning box; re-fetched 4 Dec 2026, about 21:05 CET, unchanged).
- Anthropic, Claude Code legal and compliance (subscription OAuth may not be used through third-party tools): https://code.claude.com/docs/en/legal-and-compliance
- The Register, 20 Feb 2026, Anthropic clarifies ban on third-party tool access to Claude: https://www.theregister.com/software/2026/02/20/anthropic-clarifies-ban-on-third-party-tool-access-to-claude/5014546
- TechCrunch, 4 Apr 2026, Claude Code subscribers will pay extra for OpenClaw usage: https://techcrunch.com/2026/04/04/anthropic-says-claude-code-subscribers-will-need-to-pay-extra-for-openclaw-support/
- Cursor docs: CLI headless mode https://cursor.com/docs/cli/headless · TypeScript SDK https://cursor.com/docs/sdk/typescript · models and pricing https://cursor.com/docs/models-and-pricing
- LiteLLM docs: Ollama provider https://docs.litellm.ai/docs/providers/ollama · wildcard routing https://docs.litellm.ai/docs/wildcard_routing · load balancing and fallbacks https://docs.litellm.ai/docs/proxy/load_balancing
- Tailscale docs: Docker parameters https://tailscale.com/docs/features/containers/docker/docker-params · Docker guide https://tailscale.com/blog/docker-tailscale-guide · Serve https://tailscale.com/kb/1312/serve · grants and app capabilities https://tailscale.com/kb/1537/grants-app-capabilities · Taildrive https://tailscale.com/kb/1369/taildrive
- Docker docs: packet filtering and firewalls (DOCKER-USER chain) https://docs.docker.com/engine/network/packet-filtering-firewalls/
- Docker docs: Docker and iptables, DOCKER-USER chain (as above); sudoers(5) manual: https://www.sudo.ws/docs/man/sudoers.man/
- MinIO docs: lifecycle management and tiering https://docs.min.io/aistor/administration/object-lifecycle-management/
- systemd.exec and systemd-analyze: https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html · https://www.freedesktop.org/software/systemd/man/latest/systemd-analyze.html
- auditctl(8) and audit.rules(7): https://man7.org/linux/man-pages/man8/auditctl.8.html · https://man7.org/linux/man-pages/man7/audit.rules.7.html
- minisign: https://jedisct1.github.io/minisign/
- Pi-hole v6 configuration: https://docs.pi-hole.net/ftldns/configfile/
- WebKit blog, Web Push for Web Apps on iOS and iPadOS (iOS/iPadOS 16.4, Home Screen web apps): https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/
- RFC 8030 (Generic Event Delivery Using HTTP Push), RFC 8291 (Message Encryption for Web Push), RFC 8292 (VAPID): https://www.rfc-editor.org/rfc/rfc8030 · https://www.rfc-editor.org/rfc/rfc8291 · https://www.rfc-editor.org/rfc/rfc8292
- MDN: Web app manifest https://developer.mozilla.org/en-US/docs/Web/Manifest · Service Worker API https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API · Geolocation API https://developer.mozilla.org/en-US/docs/Web/API/Geolocation_API · Permissions-Policy https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Permissions-Policy
- nginx `add_header` inheritance (directives are inherited only if none are defined at the current level): https://nginx.org/en/docs/http/ngx_http_headers_module.html#add_header
- PostgreSQL row-level security: https://www.postgresql.org/docs/current/ddl-rowsecurity.html
- Qdrant collections: https://qdrant.tech/documentation/concepts/collections/
