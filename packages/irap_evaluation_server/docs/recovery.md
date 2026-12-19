# Recovery

How to restore the server, its data or the access of owners. The commands run on the host and assume the paths of [Deployment](deployment.md). The steps of the first two sections have not been tried on a host yet (2026-12-17).

## Go back to the previous version

If a problem appears after an update, restore the version and the data from before it. An older version refuses databases that a newer one has migrated, so it needs the data too. The changes since the update are lost, but stay in `backups/replaced.<time>/`.

1. Find the backup of the last update, the latest `data.<time>`:

   ```bash
   ls ~/data/irap-eval/backups
   ```

2. Restore it with the previous image:

   ```bash
   systemctl --user stop irap-eval-server
   cd ~/data/irap-eval
   mv data backups/replaced.$(date -u +%FT%H%M%SZ)
   cp -a backups/data.<time> data
   podman tag localhost/irap-eval-server:previous localhost/irap-eval-server:current
   systemctl --user start irap-eval-server
   ```

3. Check that the pages are served:

   ```bash
   podman exec irap-eval-server irap-eval-server-check /irap-eval/server.toml
   ```

The Server update page still offers the newest release. Tell the other owners not to install it until there is a fixed one.

## Repair the server after a failed update

This is needed if the Server update page says that the server needs a repair, or `updates/last_update.json` has the state `failed`, which shows it also if the server is stopped.

1. Find the cause in the logs and remove it, e.g. a full disk:

   ```bash
   journalctl --user -u irap-eval-update -n 100
   journalctl --user -u irap-eval-server -n 100
   ```

2. Stop the server, and compare the version of the current image with the versions `old` and `new` of the update:

   ```bash
   systemctl --user stop irap-eval-server
   cd ~/data/irap-eval
   cat updates/last_update.json
   podman image inspect --format '{{index .Labels "org.opencontainers.image.version"}}' localhost/irap-eval-server:current
   ```

   If it is the new version, set the old one:

   ```bash
   podman tag localhost/irap-eval-server:previous localhost/irap-eval-server:current
   ```

3. If `backups/` has a `data.<time>` with the time `started_at` of the update, the data were not restored. Restore them. Without this backup, `data/` already has the old data.

   ```bash
   mv data backups/replaced.$(date -u +%FT%H%M%SZ)   # if data/ exists
   cp -a backups/data.<time> data
   ```

4. Start the server and check that the pages are served:

   ```bash
   systemctl --user reset-failed irap-eval-server
   systemctl --user start irap-eval-server
   podman exec irap-eval-server irap-eval-server-check /irap-eval/server.toml
   ```

## Restore a backup

A copy of the [`backup` command](deployment.md#data-and-backups) replaces `data/`. Use the version that made the copy or a newer one, since an older version refuses databases that a newer one has migrated. The copy has no sessions, so the users sign in again. The data that it replaces stay in `backups/replaced.<time>/`.

```bash
systemctl --user stop irap-eval-server
cd ~/data/irap-eval
mv data backups/replaced.$(date -u +%FT%H%M%SZ)
cp -a <copy> data
systemctl --user start irap-eval-server
podman exec irap-eval-server irap-eval-server-check /irap-eval/server.toml
```

## Make an account an owner without the app

If no owner can sign in, give the permission to another account in the database. Register an account first if there is none. The change applies at once.

```bash
sqlite3 ~/data/irap-eval/data/accounts.sqlite3 \
    "UPDATE accounts SET permission = 'owner' WHERE name = '<name>'; SELECT name, permission FROM accounts;"
```

Do not delete `accounts.sqlite3` instead. This also removes the download grants and tokens, and the next visitor who registers becomes the owner.
