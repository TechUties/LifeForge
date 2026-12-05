# Lar host install

Repo-side privilege tiers are in `host/`. Nothing in this playbook is applied by an agent. The owner runs every step at the console, then checks `visudo`.

Parked until that console session: the `lar` user, `/etc/sudoers.d/50-lar`, wrapper install, `/etc/lar/confirm.pub`, and `lar-hostd`.

## Install

1. Create the system user and the socket group. `lar` is not a member of `sudo`, `docker`, or `adm`.

   ```bash
   groupadd --system lar-sock
   useradd --system --create-home --home-dir /srv/lar --shell /usr/sbin/nologin --gid lar-sock lar
   install -d -o lar -g lar-sock -m 0750 /srv/lar /var/lib/lar/approval-jti
   install -d -o root -g root -m 0750 /var/log/sudo-io/lar
   ```

2. Install the root-owned wrappers. Do not put `_lar-guard.sh` in sudoers; the wrappers source it.

   ```bash
   install -d -o root -g root -m 0755 /usr/local/libexec/lar
   install -o root -g root -m 0755 host/libexec/t1-* host/libexec/t2-* host/libexec/_lar-guard.sh /usr/local/libexec/lar/
   install -o root -g root -m 0755 host/lar-hostd/lar_hostd.py /usr/local/libexec/lar/lar-hostd
   ```

3. Install sudoers and check the whole policy. This is the only copy of the tier list. There is no tier-3 alias.

   ```bash
   install -o root -g root -m 0440 host/sudoers/50-lar /etc/sudoers.d/50-lar
   visudo -cf
   ```

4. Place the approval public key. `mcp_gateway` keeps `sk_confirm`. Do not copy `confirm.key` onto this host for `lar` or `lar-hostd`.

   ```bash
   install -d -o root -g root -m 0755 /etc/lar
   install -o root -g root -m 0444 /path/to/confirm.pub /etc/lar/confirm.pub
   ```

5. Enable the broker. The unit runs as `lar`, opens `/run/lar/hostd.sock` mode `0660` group `lar-sock`, and calls wrappers with `sudo -n`.

   ```bash
   install -o root -g root -m 0644 host/systemd/lar-hostd.service /etc/systemd/system/lar-hostd.service
   systemctl daemon-reload
   systemctl enable --now lar-hostd
   ```

6. Bind `/run/lar/hostd.sock` into `lar_core` only, read-only on the container side. Do not mount `docker.sock` into any Lar service.

## Rollback

Stop the broker before removing the user.

```bash
systemctl disable --now lar-hostd
rm -f /etc/systemd/system/lar-hostd.service
systemctl daemon-reload
rm -f /etc/sudoers.d/50-lar
visudo -cf
rm -rf /usr/local/libexec/lar
rm -f /etc/lar/confirm.pub
userdel lar
groupdel lar-sock
```

Leave `/srv/lar` in place unless a separate decision deletes that data. Removing sudoers first means `lar` can no longer run the wrappers.
