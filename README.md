# Paper news

New arXiv papers each weekday, with picks for your research: each weekday's arXiv listing of your
categories (cs.AI and cs.DB unless you change them), fetched on a schedule just after arXiv's feed has it, days
missed caught up, and shown in its panel. Its own agent (made with it, named "Paper news") writes a summary of your
interests; each day's papers related to your research are picked by a job -- a new agent of the app's own ("Paper news
· picks") that closes once it has picked, so the picking never waits behind what you ask its agent, nor fills its
context -- and you are told of them. On a Galaxia older than its apps protocol 1.19 the day goes to its agent, as
before. Every agent of its group reads the listings.

An app of [Galaxia](https://github.com/galaxia-hq/Galaxia) (`app.toml`: what it is, its tools, what it may do). Its
backend is the Python package `galaxia_paper_news` (`python -m galaxia_paper_news.backend`), its panel `panel/`.

## Install

From Galaxia's Apps page, or:

```sh
galaxia apps install https://github.com/galaxia-hq/galaxia-paper-news
```

Galaxia shows what the app may do and asks before it installs it.

## Develop

A venv with Galaxia and this app installed (Python 3.11 or newer), and the browser tests' Node packages (Node 22,
pnpm through corepack):

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install "galaxia @ git+https://github.com/galaxia-hq/Galaxia"   # or: pip install -e ../Galaxia
pip install -e .
corepack pnpm install --frozen-lockfile
corepack pnpm exec playwright install chromium firefox webkit
```

Galaxia installed with `-e` from a checkout builds its platform's page when the platform first starts; build it once
before the browser tests: `node build.mjs` in the Galaxia checkout. To try the app in a platform of your
own, add the folder holding this one to `GALAXIA_APPS_PATH` and restart the platform.

## Test

With the venv active (Galaxia's `galaxia/testing/README.md` says how each works):

```sh
python -m unittest discover -s tests                                                # its Python tests
python -m galaxia_app.conformance --app . -- python -m galaxia_paper_news.backend   # its backend against the protocol
python -m galaxia.testing.lint_panels                                               # its panel, linted
corepack pnpm e2e                                                                   # its browser tests: Chromium, Firefox, WebKit
```

`corepack pnpm e2e --project=firefox` runs one engine; `GALAXIA_E2E_PORT` sets the test platform's port.

## CI

`.github/workflows/tests.yml` runs all of these on each pull request and push to `main` (and by hand, against a
Galaxia branch if given). Galaxia's repository is private, so CI checks it out with a deploy key:

1. `ssh-keygen -t ed25519 -N "" -C galaxia-paper-news-ci -f galaxia_deploy_key`
2. In galaxia-hq/Galaxia, Settings > Deploy keys: add `galaxia_deploy_key.pub`, read-only.
3. Here, Settings > Secrets and variables > Actions: a secret `GALAXIA_DEPLOY_KEY` holding `galaxia_deploy_key` (the
   private key). Then delete both files.

With the secret missing, a run says so in a notice and runs no tests.
