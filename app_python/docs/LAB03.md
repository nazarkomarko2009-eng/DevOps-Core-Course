# Lab 03 — Continuous Integration with GitHub Actions

## 1. Unit tests (pytest)

**Why pytest over unittest:** tests are plain functions with plain `assert` instead of classes and `self.assertEqual` boilerplate, and on failure pytest shows actual vs expected values automatically. Fixtures let me create the Flask test client once and inject it into every test, and pytest-cov adds coverage with a single `--cov` flag.

What each test locks in:
- `test_index_returns_full_info` — `GET /` returns 200 JSON with all five Lab 1 sections and lists both endpoints.
- `test_health_reports_healthy` — the health contract (200 + `status: "healthy"` + numeric uptime) that Kubernetes probes will rely on in Lab 9.
- `test_unknown_route_returns_json_404` — unknown paths get a JSON 404 from my handler, not Flask's HTML page.

```
PS> pytest -q
...                                                   [100%]
3 passed

PS> ruff check .
All checks passed!
```

    ## 2. CI workflow
- PR run (tests pass, docker job skipped on pull_request — no publishing from PRs): https://github.com/nazarkomarko2009-eng/DevOps-Core-Course/actions/runs/51562957089
- Green run: https://github.com/nazarkomarko2009-eng/DevOps-Core-Course/actions/runs/51320212652
- Workflow file: [.github/workflows/python-ci.yml](../../.github/workflows/python-ci.yml)

**Trigger filter (`paths:`):** CI runs only when something that can change the build or test result changes: the app code, its requirements, tests, Dockerfiles or the workflow file itself. Docs and Markdown under `app_python` are excluded because they cannot break the service, so editing a report does not burn runner minutes.

**Cache:** Install dependencies took 3 s on the first (cold) run and X s on the re-run (warm, pip cache restored).
## 3. Docker build & publish (GHCR)

**Tagging:** I use SHA tags on every build plus SemVer from git tags. Every image gets an immutable `git-<sha>` tag, so any deployment can be traced to the exact commit, and SemVer (`1.0.0`, `1.1.0`, ...) marks real releases, continuing the `1.0.0` I pushed by hand in Lab 2 and giving Lab 9's Deployment a stable version to pin. `latest` only follows `master` as a convenience pointer and is never deployed.

- Green `docker` job run (push to master after merging PR #2): (ВСТАВ посилання на запуск #8)
- Package: https://github.com/users/nazarkomarko2009-eng/packages/container/package/devops-info-service
- Tags produced by `docker/metadata-action`:
```
(ВСТАВ блок "Docker tags" з логу кроку metadata-action)
```

The `docker` job runs only when `github.event_name != 'pull_request'`, so PRs (including fork PRs) can never publish an image with my `GITHUB_TOKEN`; on PR #2 it shows as skipped. It authenticates with the per-run `GITHUB_TOKEN` (`packages: write` only on this job) — no PAT.

## 4. Trivy gate & branch protection

Trivy runs as a separate `scan` job (filesystem scan of `app_python`, so once instead of once per Python version), and `docker` has `needs: [test, scan]`, so a vulnerable dependency cannot reach a published image. The action is pinned to a full commit SHA (`ed142fd… # v0.36.0`) because it is third-party.

```
(ВСТАВ вивід кроку "Trivy dependency scan (gate)")
```

- **Severity threshold:** `HIGH,CRITICAL` block the merge; LOW/MEDIUM are reported but not blocking, because blocking on every low-risk finding would stop all work and teach people to ignore the gate.
- **`ignore-unfixed: true` trade-off:** the gate only fails on CVEs I can fix by upgrading; findings with no upstream patch don't block, so they must be tracked separately (GitHub issue with CVE ID and date) instead of being forgotten.

**Branch protection:** the classic branch protection form kept failing with "Rule is invalid", so I protected `master` with an equivalent repository ruleset (`protect-master`, Active, empty bypass list = no admin bypass): PR required with 1 approval, required status checks `test (3.12)`, `test (3.13)`, `test (3.15)`, `scan`, `docker`, branch must be up to date before merging.

![Branch protection ruleset](branch-protection.png)

## 5. Challenges & Solutions

**Workflow never ran.** After pushing, the Actions tab showed 0 runs and the PR had 0 checks. `git check-ignore -v .github/workflows/python-ci.yml` showed that line 9 of the course repo's root `.gitignore` ignores `.github/workflows/`, so `git add` silently skipped the file and it never reached GitHub. Adding it with `git add -f` fixed it.
I use SHA tags on every build plus SemVer from git tags. Every image gets an immutable `git-<sha>` tag, so any deployment can be traced back to the exact commit, and a SemVer tag (`1.0.0`, `1.1.0`, ...) marks real releases, continuing the `1.0.0` I published by hand in Lab 2 and giving Lab 9's Kubernetes Deployment a stable version to pin. CalVer would fit a service nobody pins, but here the version number is the contract the cluster relies on; `latest` only follows `master` as a convenience pointer and is never deployed. 
ghcr.io/nazarkomarko2009-eng/devops-info-service:latest
  ghcr.io/nazarkomarko2009-eng/devops-info-service:git-41e1c27
  https://github.com/nazarkomarko2009-eng/DevOps-Core-Course/pkgs/container/devops-info-service