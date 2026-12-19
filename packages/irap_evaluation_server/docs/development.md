# Development

How to work on the server from the irap-tools checkout. [Architecture](architecture.md) describes the modules.

## Run the tests

```bash
uv run --project packages/irap_evaluation_server --extra test python -m pytest packages/irap_evaluation_server/tests
```

The workflow [`evaluation-server.yml`](../../../.github/workflows/evaluation-server.yml) runs them on each push to `main` and each pull request. [Tests](architecture.md#tests) describes what they cover.

## Try the pages with synthetic predictions

Write a [`server.toml`](../README.md#configuration), fill its archive with synthetic predictions with [`add_synthetic_predictions.py`](../scripts/add_synthetic_predictions.py), and start the server as in the [quick start](../README.md#quick-start):

```bash
python packages/irap_evaluation_server/scripts/add_synthetic_predictions.py server.toml iRAP-Vietnam-2026-11-26
```

## Change a database schema

A server has been in production since 2026-10-12, so a schema change needs a migration of the existing data. [Database access](architecture.md#database-access) describes how to add one.

## Publish a release

The servers install the newest release, so whoever can push a release tag decides what runs on them. Before publishing, check that the GitHub repository restricts the tags `irap_evaluation_server-*` with a tag ruleset, and that the environment `release` has required reviewers.

1. Set the version in `pyproject.toml`, run `uv lock` in `packages/irap_evaluation_server`, and commit both files. The image has the dependencies of `uv.lock`, so run `uv lock` also after a change of the version or dependencies of `irap_data` or `irap_evaluation`. `uv lock --upgrade` updates the dependencies, e.g. for security fixes.
2. Push the commit to `main`, then tag it and push the tag:

   ```bash
   git tag irap_evaluation_server-0.3.0 && git push origin irap_evaluation_server-0.3.0
   ```

The workflow tests the tagged commit and checks its image ([Tests](architecture.md#tests)). Then it publishes the image as `ghcr.io/ivan1248/irap-eval-server:<version>` and `:latest`, which the servers install at their next [update](deployment.md#updates).
