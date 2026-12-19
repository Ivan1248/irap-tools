# Deployment on strider

2026-10-05, updated 2026-12-17

The public deployment of `irap_evaluation_server` at https://strider.zemris.fer.hr. It is installed as in [Deployment](../../docs/deployment.md), and this page has only what differs on strider. The state of the host was last checked on 2026-12-17.

## Layout on strider

- `~/projects/irap-tools`: the checkout, with the update script.
- `~/data/irap-eval`: the instance, with `server.toml`, `data/` and `updates/`.
- `/mnt/sdb1/datasets/<dataset>`: the dataset directories, named after the datasets, with the images and the metadata. `~/data/datasets` has a symlink of the same name to each. The container mounts `/mnt/sdb1/datasets` itself, since the absolute links do not resolve inside it.
- `/mnt/sdb1/datasets/IRAP_BIH_METADATA`: the original iRAP-BH metadata, kept for `seg_to_res/` (the input of the N-context filter), which `iRAP-BH` does not have.
- `/mnt/sdb1/irap-eval/downloads`: the builds of the [dataset downloads](../../docs/deployment.md#dataset-downloads), outside `~` (mode 700), so that Caddy can read them.

## Differences from the installation

- `~/data/irap-eval/server.toml` (the paths are those inside the container):

  ```toml
  data_dir = "data"
  host = "0.0.0.0"               # inside the container; published only on the host's 127.0.0.1
  port = 8600
  is_served_over_https = true
  updates_dir = "updates"
  downloads_dir = "/downloads"

  [datasets.iRAP-Vietnam-2026-11-26]   # first: the dataset of pages without one in the link
  dataset_dir = "/datasets/iRAP-Vietnam-2026-11-26"
  download_levels = ["standard", "full"]

  [datasets.iRAP-Vietnam-2026-12-13]
  dataset_dir = "/datasets/iRAP-Vietnam-2026-12-13"
  download_levels = ["standard", "full"]

  [datasets.iRAP-Vietnam-2026-10-09]
  dataset_dir = "/datasets/iRAP-Vietnam-2026-10-09"
  download_levels = ["standard", "full"]

  [datasets.iRAP-BH]
  dataset_dir = "/datasets/iRAP-BH"
  download_levels = ["full"]
  ```

- The paths of the datasets and downloads in the Quadlet unit:

  ```bash
  cd ~/projects/irap-tools/packages/irap_evaluation_server/deployment/quadlet
  sed -e 's#^Volume=/srv/datasets:#Volume=/mnt/sdb1/datasets:#' \
      -e 's#^Volume=/srv/irap-eval/downloads:#Volume=/mnt/sdb1/irap-eval/downloads:#' \
      irap-eval-server.container > ~/.config/containers/systemd/irap-eval-server.container
  systemctl --user daemon-reload
  ```

- The DNS name and the root of the downloads in the Caddyfile:

  ```bash
  sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.$(date +%F).backup
  sudo cp ~/projects/irap-tools/packages/irap_evaluation_server/deployment/Caddyfile /etc/caddy/Caddyfile
  sudo sed -i -e 's/eval\.example\.org/strider.zemris.fer.hr/' \
      -e 's#root \* /srv/irap-eval#root * /mnt/sdb1/irap-eval#' /etc/caddy/Caddyfile
  caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
  ```

- The downloads directory, readable by Caddy but not by other users:

  ```bash
  mkdir -p /mnt/sdb1/irap-eval/downloads && chmod 750 /mnt/sdb1/irap-eval /mnt/sdb1/irap-eval/downloads
  sudo setfacl -m u:caddy:x /mnt/sdb1/irap-eval
  sudo setfacl -R -m u:caddy:rX,d:u:caddy:rX /mnt/sdb1/irap-eval/downloads
  ```

## Commands

- Restart, e.g. after a change of `server.toml` or a build: `systemctl --user restart irap-eval-server`.
- Log: `journalctl --user -u irap-eval-server -f`.
- Build a download in a one-off container while the app runs (about 30 min per 100 GB), then restart:

  ```bash
  nohup podman run --rm --init --entrypoint irap-eval-server-build-download \
      -v ~/data/irap-eval:/irap-eval -v /mnt/sdb1/datasets:/datasets:ro \
      -v /mnt/sdb1/irap-eval/downloads:/downloads \
      localhost/irap-eval-server:current /irap-eval/server.toml iRAP-Vietnam-2026-11-26 \
      > ~/build-iRAP-Vietnam-2026-11-26.log 2>&1 < /dev/null &
  ```

- Shutdown: `systemctl --user stop irap-eval-server` and `sudo systemctl stop caddy`. Both start again at boot.
