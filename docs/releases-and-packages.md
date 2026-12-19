# Releases & Packages, explained simply

New to GitHub and wondering what the **Releases**, **Packages**, and
**Actions** sections of this repo are for? Short answer: **Releases** is
where you'd download a finished version of WinTune, **Packages** is
empty here and that's completely normal, and **Actions** is the robot
that runs the tests. Here's the friendly long version.

## The one-minute version

| GitHub section | What it is | For WinTune |
|---|---|---|
| **Releases** | Versioned snapshots of the project, with notes and downloadable files | ✅ The place to get a known version (e.g. v1.1.1) as a ZIP, plus extras like the explainer videos |
| **Packages** | Published software libraries other *developers* install as a dependency (npm, Docker, NuGet, …) | ⬜ Not used — WinTune is a tool you run, not a library other code imports. Empty is normal |
| **Actions** | Automation that runs on GitHub's machines (CI) | ✅ Runs the Python tests on Linux and the Pester tests on Windows on every push |

## Releases: "give me version X, please"

The code in the repo changes commit by commit. A **release** is the
project saying: *"this exact state is version 1.1.1 — here it is,
frozen, with notes on what changed."*

A release page typically has:

- **A version tag** (like `v1.1.1`) pointing at one specific commit, so
  everyone who downloads it gets byte-for-byte the same code.
- **Release notes** — what was added, fixed, or changed since the last
  version, in human language. (The running history also lives in
  [CHANGELOG.md](../CHANGELOG.md).)
- **Assets** — extra downloadable files attached to that version. This
  is where things that shouldn't live in the code repo go: for WinTune,
  that's the rendered explainer videos (the scripts are in
  [`video/`](../video/), but the `.mp4` files would bloat every clone),
  and possibly a ready-made ZIP.
- **Source code archives** (`.zip` / `.tar.gz`) that GitHub generates
  automatically for every release.

### How to download and use a release

1. On the repo's main page, look for **Releases** (right-hand sidebar)
   and click the latest version.
2. Under **Assets**, download the ZIP — either an attached asset or
   GitHub's automatic "Source code (zip)".
3. Unzip it somewhere simple, e.g. `C:\WinTune2`.
4. Open PowerShell in that folder and follow the
   [Quickstart](../README.md#quickstart-beginners-windows) —
   `.\collect-results.ps1` for the network check,
   `.\collect-memory-storage.ps1` for memory/storage/processes.

That's it — no git needed. The difference from the green **Code →
Download ZIP** button on the main page: that gives you the *latest
commit on the branch*, which might be mid-experiment. A release gives
you a *named, tested version* whose notes tell you exactly what you're
getting. When in doubt, prefer the release.

> Note: this repo is public, so anyone can download its releases
> from `Ayan1302/WinTune2` — no GitHub account needed.

## Packages: a shop shelf for developers (empty here — fine!)

**GitHub Packages** is a hosting service for software *packages*:
reusable libraries and images that other projects pull in as
dependencies. Depending on the ecosystem, that might be:

- an **npm** package (JavaScript),
- a **Docker / container image**,
- a **NuGet** package (.NET),
- a Ruby gem, a Maven artifact, and so on.

If WinTune were a library that other people's code imported — say, a
Python package you'd `pip install` — it might publish to a package
registry so developers could depend on a specific version.

It isn't. WinTune is a tool you download and run on your own machine:
PowerShell scripts plus a Python core with zero third-party
dependencies. There's nothing for another project to import, so there's
nothing to publish, and the Packages section sits empty. **That is not
a missing feature or a broken setup** — plenty of healthy projects
never publish a package.

Quick way to remember the difference:

- **Release** = "here's the finished thing, download it and use it."
  For *users*.
- **Package** = "here's a building block, add it to your own project."
  For *developers building on top*.

## Actions: the test robot (CI)

**Actions** is GitHub's automation: scripts that run on GitHub's
machines when something happens, like a push. WinTune uses it for
**CI** (continuous integration) — every push automatically runs the
Python test suite on Linux and the PowerShell lint + Pester tests on
Windows, so a change that breaks something gets caught immediately
instead of on your laptop. A green tick next to a commit means "the
robot ran everything and it passed." You never need to touch it to
*use* WinTune; it's there so you can trust the download a bit more.

## So, what should I click?

| You want to… | Go to… |
|---|---|
| Run WinTune on your laptop | **Releases** → latest version → download the ZIP (or **Code → Download ZIP** if there's no release yet) |
| See what changed in each version | Release notes, or [CHANGELOG.md](../CHANGELOG.md) |
| Watch the explainer video | The release's **Assets**, if attached; scripts in [`video/`](../video/) |
| Check the tests pass | **Actions** tab — look for the green tick |
| Find a library to depend on | **Packages** — empty here, and that's expected |
