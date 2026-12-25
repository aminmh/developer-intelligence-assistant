---
title: "The API Image Runs Without a Checkout and Ships CPU-Only PyTorch"
status: accepted
tags:
  - "api"
  - "installation"
---

## Context

A from-scratch build of @api/Python-Service/Dockerfile on 2026-12-25 (release.1.10.0 at `4ae33b9`, ARM) showed three problems:

- The image did not start on its own. `COPY . .` put the code in `/app/app`, while the start command imports `main` from `/app`. The Compose bind mount of `app/` over `/app` hid this.
- @api/docker-compose.yml mounted all of `php/` over `/opt/php-cli`. On a fresh checkout that hid the image's `vendor/`, and every PHP tool stopped with a missing `autoload.php`. The installer worked around it with an anonymous volume on `/opt/php-cli`, but Compose keeps such a volume when the image changes, so an update kept the old PHP tools.
- The image was 12.8 GB. About 4.4 GB was NVIDIA libraries and Triton, pulled in by the default Linux build of PyTorch. Only the optional reranker (@api/Python-Service/app/index/reranker.py) uses PyTorch, and no service in the Compose files requests a GPU.

`COPY . .` also copied local run data from a used checkout (`app/data`, `app/snapshots`, `app/tmp`), which can hold project source.

## Decision

- **The image has the same layout as the Compose mount.** `app/` is copied to `/app`, so the image starts with or without a checkout.
- **Compose mounts only PHP source**, `php/bin` and `php/src`. Dependencies always come from the image. The installer adds no volume for them.
- **PyTorch is the CPU build**, pinned in the Dockerfile and installed from PyTorch's CPU index before `requirements.txt`. The build fails if another package replaces it with a GPU build.
- **Local run data and `.env` files stay out of the image** through @api/Python-Service/.dockerignore.

## Alternatives

- **Keep the GPU build.** Rejected: containers here have no GPU, and it made the image almost three times larger.
- **Add the CPU index as an extra index in `requirements.txt`.** Rejected: pip would then look up every package in both indexes, and the `+cpu` version does not exist for macOS, where the file can also be installed.
- **Remove PyTorch and the reranker.** Not chosen: the reranker is a supported setting.
- **Mount all of `php/` and keep a volume over `vendor/`.** Rejected: the volume keeps old dependencies after an update.

## Consequences

- The image is 4.5 GB on ARM.
- Reranking on a GPU needs a different image.
- A PyTorch update is a change to `TORCH_VERSION` in the Dockerfile.
- A change to `php/composer.lock` needs an image rebuild; a change to PHP source does not.
- An installation made earlier keeps the old volume in its generated `docker-compose.override.yml` until the installer generates its configuration again.
- @api/Python-Service/app/tests/test_api_image.py and @tests/installer/test_compose.py check the layout, the mounts, the PyTorch source and the ignored paths.
