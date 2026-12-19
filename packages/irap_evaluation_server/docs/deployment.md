# Deployment

The app runs in a rootless Podman container as a systemd service of a user (Quadlet), so that owners can [update](#updates) it in the app. [Caddy](https://caddyserver.com) on the host serves it over HTTPS. The host needs a public DNS name (for the HTTPS certificate), Podman 5, systemd, and Python 3.11 or newer.

The configuration files are in [`deployment/`](../deployment/). They assume these paths:

| Path | Content |
|---|---|
| `~/projects/irap-tools` | A checkout, which has the script of the updates |
| `~/data/irap-eval` | The instance: `server.toml`, `data/`, `updates/` and `backups/` |
| `/srv/datasets` | The dataset directories |
| `/srv/irap-eval/downloads` | The builds of the [dataset downloads](#dataset-downloads) |

If the data are elsewhere, e.g. on another disk, link the paths to them, so that the files need no change. Links inside the mounted directories must be relative, since absolute ones do not resolve in the container.

```bash
sudo ln -s /mnt/sdb1/datasets /srv/datasets
sudo ln -s /mnt/sdb1/irap-eval /srv/irap-eval
```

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

The host tests the release on a copy of the data before it installs it ([how it works](architecture.md#server-updates)). If the new release does not serve its pages, the old version and its data stay or are restored, and the Server update page shows the reason. For example, a release may need a change of `server.toml`. If the old version could not be restored, [repair the server](recovery.md#repair-the-server-after-a-failed-update). If a problem appears after a successful update, [go back to the previous version](recovery.md#go-back-to-the-previous-version).

The host keeps the data from before the last 3 updates in `backups/data.<time>/`, with the time in UTC, and the previous image as `localhost/irap-eval-server:previous`. It does not delete the data of failed releases, `backups/failed.<time>/`, or older images (`podman image prune`).

The update script and the unit files are not part of a release. Update them with `git pull`, and copy changed unit files again.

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

The command `backup` copies `data/` while the server runs. It copies the databases with the SQLite backup API, so each one is consistent, and leaves out the uploads, the sessions and the backups of migrations. It runs with the Python of the host:

```bash
PYTHONPATH=~/projects/irap-tools/packages/irap_evaluation_server/src python3 -m irap_evaluation_server.host_update \
    backup --instance-dir ~/data/irap-eval --target-dir ~/data/irap-eval/backups/copy.$(date -u +%FT%H%M%SZ)
```

Updates do not delete these copies. Copy them to another host, since a copy on the same disk does not survive a disk failure.

[Restore a backup](recovery.md#restore-a-backup) describes how to restore a copy.

Before a migration, the server also copies each database next to it, e.g. `archive.v5.<time>.backup.sqlite3`. It does not delete these copies.

Deleting `storage_secret.txt` signs out all users.

## Move to another host

The instance directory, the datasets and the download builds have no paths of the host, so a move copies them unchanged while both servers are stopped. The commands run on the new host, which reaches the old one over SSH as `old`, e.g. with agent forwarding (`ssh -A`). Use the paths of the old host in the sources of `rsync`. This procedure has not been tried on a host yet (2026-12-19).

1. Install the new host as in [Installation](#installation), with these changes:

   - In installation step 1, do not copy the example `server.toml`. Step 3 below copies the one of the old host.
   - In installation step 2, install the version of the old host, not the newest release, since an older version refuses databases that a newer one has migrated. The Server update page of the old host shows it as the running version, e.g. `0.3.0` in `0.3.0 (1a0174e)`.

     ```bash
     podman pull ghcr.io/ivan1248/irap-eval-server:<version>
     podman tag ghcr.io/ivan1248/irap-eval-server:<version> localhost/irap-eval-server:current
     ```

   - In installation step 3, do not start `irap-eval-server` yet.
   - Skip installation step 4, since the accounts are in the copied data, and installation steps 5 and 6 until step 5 below.

2. Stop the old server and remove its service, so that neither an update nor a reboot starts it again:

   ```bash
   ssh old 'systemctl --user disable --now irap-eval-update.path irap-eval-update-check.timer \
       && systemctl --user stop irap-eval-server \
       && rm ~/.config/containers/systemd/irap-eval-server.container \
       && systemctl --user daemon-reload'
   ```

3. Copy `server.toml` and `data/` of the instance, each dataset of `server.toml`, and the download builds. The builds stay served, since the metadata of the datasets do not change. For the downloads, first create the directory as in step 1 of [Dataset downloads](#dataset-downloads), and after the copy set the ACLs of the copied files.

   ```bash
   rsync -a old:data/irap-eval/server.toml ~/data/irap-eval/
   rsync -a old:data/irap-eval/data/ ~/data/irap-eval/data/
   sudo install -d -o $USER -g $(id -gn) /srv/datasets
   rsync -a old:/srv/datasets/iRAP-Vietnam-2026-11-26/ /srv/datasets/iRAP-Vietnam-2026-11-26/
   rsync -a --exclude .building old:/srv/irap-eval/downloads/ /srv/irap-eval/downloads/
   sudo setfacl -R -m u:caddy:rX,d:u:caddy:rX /srv/irap-eval/downloads
   ```

4. Start the new server and check that it serves the pages:

   ```bash
   systemctl --user start irap-eval-server
   podman exec irap-eval-server irap-eval-server-check /irap-eval/server.toml
   ```

5. Point the DNS name to the new host, then do installation steps 5 (Caddy) and 6 (firewall). Until the change of the DNS record has spread, some users reach the old host, which answers with an error.

6. Keep the instance directory of the old host until the new host has run for a while. To go back, stop the new server and install the service on the old host again (installation step 3). The changes made on the new host are then lost.

With a new DNS name, set it in the Caddyfile. The users then sign in again, since browsers keep the session cookie per name.
