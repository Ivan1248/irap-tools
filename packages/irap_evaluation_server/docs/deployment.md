# Deployment

The app runs in a rootless Podman container as a systemd service of a user (Quadlet), so that owners can [update](#updates) it in the app. [Caddy](https://caddyserver.com) on the host serves it over HTTPS. The host needs a public DNS name, Podman 5, systemd, and Python 3.11 or newer.

The files are in [`deployment/`](../deployment/). They assume these paths, so change them in the files if you use others:

| Path | Content |
|---|---|
| `~/projects/irap-tools` | A checkout, which has the script of the updates |
| `~/data/irap-eval` | The instance: `server.toml`, `data/`, `updates/` and `backups/` |
| `/srv/datasets` | The dataset directories |
| `/srv/irap-eval/downloads` | The builds of the [dataset downloads](#dataset-downloads) |

[`strider-test-deployment.md`](../deployment/deployment_example/strider-test-deployment.md) is an example with other paths.

## Installation

The package commands are for Arch Linux.

1. Create the directories and the configuration. Set the datasets in `server.toml`, with paths inside the container, e.g. `/datasets/iRAP-BH`:

   ```bash
   sudo pacman -S --needed podman caddy git python
   git clone https://github.com/Ivan1248/irap-tools.git ~/projects/irap-tools
   mkdir -p ~/data/irap-eval/data ~/data/irap-eval/updates/requests
   cp ~/projects/irap-tools/packages/irap_evaluation_server/deployment/server.toml ~/data/irap-eval/
   ```

2. Install the newest release. If the package is private, first run `podman login ghcr.io` with a token that has only the scope `read:packages`.

   ```bash
   podman pull ghcr.io/ivan1248/irap-eval-server:latest
   podman tag ghcr.io/ivan1248/irap-eval-server:latest localhost/irap-eval-server:current
   ```

3. Install and start the services. Without dataset downloads, first remove the `Volume` line of the downloads from `irap-eval-server.container`.

   ```bash
   cd ~/projects/irap-tools/packages/irap_evaluation_server/deployment/quadlet
   mkdir -p ~/.config/containers/systemd ~/.config/systemd/user
   cp irap-eval-server.container ~/.config/containers/systemd/
   cp irap-eval-update.{service,path} irap-eval-update-check.{service,timer} ~/.config/systemd/user/
   sudo loginctl enable-linger $USER   # starts the services at boot
   systemctl --user daemon-reload
   systemctl --user start irap-eval-server
   systemctl --user enable --now irap-eval-update.path irap-eval-update-check.timer
   journalctl --user -u irap-eval-server -f   # the log
   ```

4. Before the app is public, register the first account, which becomes the owner. On your computer, forward a port over SSH and open `http://localhost:8600/register`:

   ```bash
   ssh -L 8600:127.0.0.1:8600 <server>
   ```

   The browser may not keep the sign-in over plain HTTP, but the account is registered.

5. Set the DNS name in the [`Caddyfile`](../deployment/Caddyfile) and start Caddy. It gets and renews a Let's Encrypt certificate, for which port 80 or 443 must be reachable.

   ```bash
   sudo cp ~/projects/irap-tools/packages/irap_evaluation_server/deployment/Caddyfile /etc/caddy/Caddyfile
   sudoedit /etc/caddy/Caddyfile
   sudo systemctl enable --now caddy
   journalctl -u caddy -f   # shows whether the certificate was issued
   ```

6. Open only SSH, HTTP and HTTPS in the firewall of the host, e.g. with `ufw`:

   ```bash
   sudo pacman -S --needed ufw
   sudo ufw allow ssh && sudo ufw allow http && sudo ufw allow https
   sudo ufw enable && sudo systemctl enable ufw
   ```

After a change of `server.toml` or the dataset directories, run `systemctl --user restart irap-eval-server`. The scores that the change affects are computed again in the background.

## Updates

An owner updates the server to the newest release on the Server update page. Without the app, run `systemctl --user start irap-eval-update` on the host.

The host tests the release on a copy of the data before it installs it ([how it works](architecture.md#server-updates)). If the new release does not serve its pages, the old version and its data stay or are restored, and the Server update page shows the reason. For example, a release may need a change of `server.toml`. If the old version could not be restored, [repair the server](#repair-the-server-after-a-failed-update).

The host keeps the data from before the last 3 updates in `backups/data.<time>/`, with the time in UTC, and the previous image as `localhost/irap-eval-server:previous`. It does not delete the data of failed releases, `backups/failed.<time>/`, or older images (`podman image prune`).

The update script and the unit files are not part of a release. Update them with `git pull`, and copy changed unit files again.

The steps in the next two sections have not been tried on a host yet (2026-12-17).

### Go back to the previous version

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

### Repair the server after a failed update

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

## Dataset downloads

Accounts can download the datasets that an admin grants them on the Accounts page. Caddy serves the files and asks the app before each request.

| Level | Content |
|---|---|
| standard | The public splits, with metadata that leave out the [private splits](usage.md#private-splits) |
| full | All splits |

A dataset is offered with `download_levels = ["standard", "full"]` or `["full"]` in `server.toml`, which also needs `downloads_dir = "/downloads"`. Offer iRAP-BH only in full, since its roads cross the split boundaries.

1. Create the directory, readable by Caddy. The `root` of the downloads in the Caddyfile is its parent.

   ```bash
   sudo install -d -o $USER -g $(id -gn) -m 750 /srv/irap-eval /srv/irap-eval/downloads
   sudo setfacl -m u:caddy:x /srv/irap-eval
   sudo setfacl -R -m u:caddy:rX,d:u:caddy:rX /srv/irap-eval/downloads
   ```

2. Build the files, which takes about 30 min for 100 GB, while the server runs. Then restart it, since it reads the builds when it starts.

   ```bash
   podman run --rm --init --entrypoint irap-eval-server-build-download \
       -v ~/data/irap-eval:/irap-eval -v /srv/datasets:/datasets:ro \
       -v /srv/irap-eval/downloads:/downloads \
       localhost/irap-eval-server:current /irap-eval/server.toml iRAP-Vietnam-2026-11-26
   systemctl --user restart irap-eval-server
   ```

- Build again after a change of the metadata, the private splits or the levels. Until then, the download is not served, and the Datasets page says why.
- The build refuses a dataset directory with unexpected entries, so that no file with labels is shipped by mistake.
- If a build is killed, delete its directory in `downloads/.building/` before the next one.

Users download in the browser, or with command-line tools and a token from the Datasets page, which also shows the commands. A token is valid for 30 days. Lowering a level revokes the account's tokens. The app logs each request with the account and the file, but not the IP address.

## Data and backups

Back up `data/`, and keep the backups private, since they have the password hashes and the per-class scores of the private splits. `scores.sqlite3` and `vendor/` can be left out, since the server makes them again. [Persistent state](architecture.md#persistent-state) lists the files.

Before a migration, the server also copies each database next to it, e.g. `archive.v5.<time>.backup.sqlite3`. It does not delete these copies.

Deleting `storage_secret.txt` signs out all users.

## Make an account an owner without the app

If no owner can sign in, give the permission to another account in the database. Register an account first if there is none. The change applies at once.

```bash
sqlite3 ~/data/irap-eval/data/accounts.sqlite3 \
    "UPDATE accounts SET permission = 'owner' WHERE name = '<name>'; SELECT name, permission FROM accounts;"
```

Do not delete `accounts.sqlite3` instead. This also removes the download grants and tokens, and the next visitor who registers becomes the owner.

## Releases

The workflow [`evaluation-server.yml`](../../../.github/workflows/evaluation-server.yml) tests each push to `main` and each pull request. It also checks with [`check_image.py`](../deployment/check_image.py) that the new image migrates the data of the previous release, serves the pages and scores files.

To publish a release:

1. Set the version in `pyproject.toml`, run `uv lock` in `packages/irap_evaluation_server`, and commit both files. The image has the dependencies of `uv.lock`, so run it also after a change of the version or dependencies of `irap_data` or `irap_evaluation`. `uv lock --upgrade` updates the dependencies, e.g. for security fixes.
2. Push the commit to `main`, then tag it and push the tag:

   ```bash
   git tag irap_evaluation_server-0.3.0 && git push origin irap_evaluation_server-0.3.0
   ```

The workflow publishes the image as `ghcr.io/ivan1248/irap-eval-server:<version>` and `:latest`, which the servers install. So whoever can push such a tag decides what runs on them. Restrict the tags `irap_evaluation_server-*` with a tag ruleset, and set required reviewers for the environment `release`.
