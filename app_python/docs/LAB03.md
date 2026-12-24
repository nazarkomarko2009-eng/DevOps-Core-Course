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

## 5. Challenges & Solutions

**Workflow never ran.** After pushing, the Actions tab showed 0 runs and the PR had 0 checks. `git check-ignore -v .github/workflows/python-ci.yml` showed that line 9 of the course repo's root `.gitignore` ignores `.github/workflows/`, so `git add` silently skipped the file and it never reached GitHub. Adding it with `git add -f` fixed it.
I use SHA tags on every build plus SemVer from git tags. Every image gets an immutable `git-<sha>` tag, so any deployment can be traced back to the exact commit, and a SemVer tag (`1.0.0`, `1.1.0`, ...) marks real releases, continuing the `1.0.0` I published by hand in Lab 2 and giving Lab 9's Kubernetes Deployment a stable version to pin. CalVer would fit a service nobody pins, but here the version number is the contract the cluster relies on; `latest` only follows `master` as a convenience pointer and is never deployed. 