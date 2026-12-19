# Lab 02 — Containerizing the DevOps Info Service

All commands were run on Windows 10 in PowerShell (Docker Desktop, BuildKit, Trivy 0.77), so `curl.exe` is used instead of `curl` and `$LASTEXITCODE` instead of `$?`.

## 1. Dockerfile decisions

[`app_python/Dockerfile`](../Dockerfile):

```dockerfile
# syntax=docker/dockerfile:1
FROM python:3.15.2-slim
WORKDIR /app
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
USER 10001
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=2).status == 200 else 1)"]
CMD ["python", "app.py"]
```

Why each value:

- **`FROM python:3.15.2-slim`** — slim drops compilers and extra tools (fewer packages, fewer CVEs, smaller pull), and the exact version pin keeps builds reproducible and matches the Python I tested with locally.
- **`WORKDIR /app`** — a dedicated absolute directory keeps app files separate from system dirs; `/` would mix them with the OS and `~` depends on which user is active.
- **`RUN useradd --uid 10001 ...`** — a numeric non-root user limits damage if the app is compromised, and a UID ≥ 10000 cannot collide with real users on the host.
- **`COPY requirements.txt .` first** — dependencies change rarely, so this layer and the `pip install` below stay cached when only the code changes.
- **`pip install --no-cache-dir`** — pip's download cache is useless inside an image and would only add megabytes to the layer.
- **`COPY app.py .` last** — the code changes most often, so an edit rebuilds only this tiny layer instead of reinstalling all dependencies.
- **`USER 10001`** — a numeric UID (not a name) lets Kubernetes `runAsNonRoot` verify the container is not root.
- **`EXPOSE 5000`** — documents the port the Lab 1 app listens on by default (`PORT=5000`).
- **`HEALTHCHECK` with Python `urllib`** — slim has no curl/wget, and the Python interpreter is already there, so no extra package (and attack surface) is added.
- **`CMD ["python", "app.py"]` (exec form)** — Python runs as PID 1 and receives SIGTERM directly; shell form would put `/bin/sh` at PID 1, which does not forward the signal and forces a hard kill after 10 s.

[`app_python/.dockerignore`](../.dockerignore):

```
# VCS metadata — never ship git history (secrets can hide in old commits)
.git/
.gitignore

# Python caches
__pycache__/
*.pyc

# Virtualenvs
venv/
.venv/

# Local env files (may contain secrets)
.env

# Editor dirs
.vscode/
.idea/

# Not needed at runtime
docs/
tests/
*.md
*.log
Dockerfile
.dockerignore
```

It keeps `.git/` (secrets can hide in history — the Toyota 2022 leak), `.env`, virtualenvs, caches and editor dirs out of the build context, so nothing sensitive is shipped, the context stays tiny (`transferring context: 63B`) and builds are fast.

## 2. Multi-stage results

[`app_python/Dockerfile.multi`](../Dockerfile.multi):

```dockerfile
# syntax=docker/dockerfile:1
# ---------- Stage 1: builder ----------
FROM python:3.15.2-slim AS builder
WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

# ---------- Stage 2: runtime ----------
FROM python:3.15.2-slim AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY app.py .
USER 10001
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=2).status == 200 else 1)"]
CMD ["python", "app.py"]
```

- **Builder `FROM python:3.15.2-slim AS builder`** — the same slim base is enough because every dependency ships as a pure-Python wheel, so no gcc is needed.
- **`WORKDIR /build`** — a throwaway build location that never reaches the final image.
- **`python -m venv /opt/venv && /opt/venv/bin/pip install ...`** — all deps land in one isolated directory that can be copied with a single `COPY --from`.
- **Runtime `FROM python:3.15.2-slim AS runtime`** — the same base (same Python path) so the copied venv works; it starts clean, without anything left over in the builder.
- **`useradd` again** — stages share nothing except what is copied explicitly, so the user must be recreated.
- **`COPY --from=builder /opt/venv /opt/venv`** — only the finished dependency directory is taken from the builder, at the same path because venv scripts hard-code it.
- **`ENV PATH="/opt/venv/bin:$PATH"`** — `python` now resolves to the venv interpreter that has Flask, i.e. a permanent "activate".
- **`COPY app.py .`, `USER 10001`, `EXPOSE 5000`, exec-form `CMD`** — same reasons as in section 1.

Sizes:

```
PS> docker images devops-info-service --format "{{.Tag}}\t{{.Size}}"
lab02-multi	208MB
lab02	205MB
1.0.0	205MB
```

(`1.0.0` is the copy of `lab02-multi` pulled back from GHCR in section 4 — same digest `sha256:c10d2195…`.)

**Takeaway:** multi-stage grew the image slightly, from 205 MB to 208 MB (+3 MB). All my dependencies (Flask, Werkzeug, Jinja2, click, blinker, itsdangerous, markupsafe) are pure-Python wheels, so neither build ever installed a build toolchain (gcc, headers): the builder stage has nothing heavy to leave behind, and the copied venv even brings its own pip on top of the base image's pip. Multi-stage pays off when packages ship C extensions without prebuilt wheels and must be compiled with gcc in the builder, or for compiled languages like Go where the final stage needs no interpreter at all. I keep the multi-stage layout anyway because dependencies live in one isolated directory and the runtime stage never runs pip.

The multi-stage container answers exactly like the single-stage one and is also non-root:

```
PS> docker run -d --rm -p 8081:5000 --name lab02multi devops-info-service:lab02-multi
a878c8e7730c967db6afb890d6263249175e3b47dc7cdfce03866c0045e294e5

PS> curl.exe -s http://localhost:8081/health | jq -c .
{"status":"healthy","timestamp":"2026-12-19T14:31:36.237159+00:00","uptime_seconds":2}

PS> docker run --rm devops-info-service:lab02-multi id -u
10001
```

## 3. Trivy scan

Full scan of the multi-stage image (complete output: [`trivy-lab02-multi.txt`](trivy-lab02-multi.txt)):

```
PS> trivy image -o trivy-full.txt devops-info-service:lab02-multi

devops-info-service:lab02-multi (debian 13.8)
Total: 262 (UNKNOWN: 11, LOW: 89, MEDIUM: 100, HIGH: 62, CRITICAL: 0)

Python (python-pkg)
Total: 8 (UNKNOWN: 0, LOW: 1, MEDIUM: 2, HIGH: 5, CRITICAL: 0)

opt/venv/.../{blinker,click,flask,itsdangerous,jinja2,markupsafe,pip,werkzeug}  → 0 each
usr/local/.../pip-26.2.2                                                        → 0
```

| Severity | Debian (OS) | Python pkgs | Count |
|----------|------------:|------------:|------:|
| CRITICAL | 0   | 0 | 0   |
| HIGH     | 62  | 5 | 67  |
| MEDIUM   | 100 | 2 | 102 |
| LOW      | 89  | 1 | 90  |
| UNKNOWN  | 11  | 0 | 11  |
| **Total** | **262** | **8** | **270** |

262 of 270 findings come from the Debian base layer of `python:3.15.2-slim`; my own dependencies (Flask, Werkzeug, Jinja2, click, blinker, itsdangerous, markupsafe) have zero findings.

Gated (CI-style) scan:

```
PS> trivy image --severity HIGH,CRITICAL --exit-code 1 devops-info-service:lab02-multi
...
devops-info-service:lab02-multi (debian 13.8)
Total: 62 (HIGH: 62, CRITICAL: 0)
...
Python (python-pkg)
Total: 5 (HIGH: 5, CRITICAL: 0)
...
PS> echo "exit code: $LASTEXITCODE"
exit code: 1
```

The gate fails as intended: 67 HIGH findings → non-zero exit, which would stop a CI pipeline before the image is pushed.

**Finding:** `libssl3t64 3.5.9-1~deb13u1` — CVE-2026-107494 (HIGH), status `fixed`, fixed in `3.5.10-1~deb13u1`.

The upstream advisory describes a Denial of Service in OpenSSL: QUIC frames are queued without a limit, so a malicious peer can make the process allocate memory until it crashes. My service does not use QUIC (Flask serves plain HTTP), so the practical risk today is low, but the library is in the image and any future code doing outbound HTTP/3 or QUIC would be exposed. Because Debian has already shipped the patched version, the fix is to rebuild on a fresh base image (`docker build --pull --no-cache ...`), which picks up `python:3.15.2-slim` once it is rebuilt with the new Debian packages; if the base image is not refreshed yet, a temporary `apt-get install --only-upgrade libssl3t64 openssl` in the runtime stage (with apt lists removed afterwards) would close it. Longer term, a distroless base would remove most of the 262 Debian findings, because it does not ship the package manager, shell and utilities they come from. I did not hide anything with `.trivyignore`.

## 4. Build / run / push evidence

### Build (log tail)

```
PS> docker build -t devops-info-service:lab02 ./app_python
...
#9 [1/6] FROM docker.io/library/python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e
#9 DONE 0.1s
#10 [2/6] WORKDIR /app                                                    CACHED
#13 [3/6] RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser   CACHED
#11 [4/6] COPY requirements.txt .                                         CACHED
#12 [5/6] RUN pip install --no-cache-dir -r requirements.txt              CACHED
#14 [6/6] COPY app.py .                                                   CACHED

#15 exporting to image
#15 exporting layers 0.0s done
#15 exporting manifest sha256:657c776253f28e61059471da16bceca256bf26dc7914b5e049340e61a957d7c5 done
#15 exporting config sha256:b952ca1b594db16ae2583e0f9b2c742ac3987602449c2ae65bca9a1e31cf56f5 done
#15 exporting attestation manifest sha256:f96dd7d04a9d8fc1d7cc65031781ecb8417174a618ea8767294391636b0f2467 0.0s done
#15 exporting manifest list sha256:318eb29471e9a5720a29e3771651691b8f4f64453cb66821f9010351d64b12f8 0.0s done
#15 naming to docker.io/library/devops-info-service:lab02 done
#15 unpacking to docker.io/library/devops-info-service:lab02 0.0s done
#15 DONE 0.2s
```

(Rebuild — every step came from the layer cache.)

### Run + both endpoints

Port mapping `8080:5000`: host port 8080 → container port 5000, where Flask listens.

```
PS> docker run -d --rm -p 8080:5000 --name lab02 devops-info-service:lab02
34fd3a47f25b1a3a7f3abd174413f9fd3be6387e14a1786792336c1510e56e26

PS> curl.exe -s http://localhost:8080/ | jq .
{
  "endpoints": [
    {
      "description": "Service, system and runtime information",
      "method": "GET",
      "path": "/"
    },
    {
      "description": "Health check",
      "method": "GET",
      "path": "/health"
    }
  ],
  "request": {
    "client_ip": "172.17.0.1",
    "method": "GET",
    "path": "/",
    "user_agent": "curl/8.13.0"
  },
  "runtime": {
    "current_time": "2026-12-19T14:31:31.187161+00:00",
    "timezone": "UTC",
    "uptime_human": "0 hours, 0 minutes",
    "uptime_seconds": 2
  },
  "service": {
    "description": "DevOps course info service",
    "framework": "Flask",
    "name": "devops-info-service",
    "version": "1.0.0"
  },
  "system": {
    "architecture": "x86_64",
    "cpu_count": 2,
    "hostname": "34fd3a47f25b",
    "platform": "Linux",
    "platform_version": "#1 SMP PREEMPT_DYNAMIC Tue Oct 27 00:24:11 UTC 2026",
    "python_version": "3.15.2"
  }
}

PS> curl.exe -s http://localhost:8080/health | jq -c .
{"status":"healthy","timestamp":"2026-12-19T14:31:31.282921+00:00","uptime_seconds":2}
```

Same JSON shape as Lab 1; `hostname` is now the container ID, `platform` is `Linux` and `client_ip` is the Docker bridge gateway — proof it runs inside the container.

### Non-root

```
PS> docker run --rm devops-info-service:lab02 id -u
10001
```

### Image size and layers

```
PS> docker images devops-info-service --format "{{.Tag}}\t{{.Size}}"
lab02-multi	208MB
lab02	205MB
1.0.0	205MB

PS> docker history devops-info-service:lab02
IMAGE          CREATED       CREATED BY                                      SIZE      COMMENT
318eb29471e9   4 hours ago   CMD ["python" "app.py"]                         0B        buildkit.dockerfile.v0
<missing>      4 hours ago   HEALTHCHECK {Test:[CMD python -c import urll…   0B        buildkit.dockerfile.v0
<missing>      4 hours ago   EXPOSE 5000/tcp                                 0B        buildkit.dockerfile.v0
<missing>      4 hours ago   USER 10001                                      0B        buildkit.dockerfile.v0
<missing>      4 hours ago   COPY app.py . # buildkit                        12.3kB    buildkit.dockerfile.v0
<missing>      4 hours ago   RUN /bin/sh -c pip install --no-cache-dir -r…   17.5MB    buildkit.dockerfile.v0
<missing>      4 hours ago   COPY requirements.txt . # buildkit              12.3kB    buildkit.dockerfile.v0
<missing>      4 hours ago   RUN /bin/sh -c useradd --uid 10001 --no-crea…   49.2kB    buildkit.dockerfile.v0
<missing>      4 hours ago   WORKDIR /app                                    8.19kB    buildkit.dockerfile.v0
<missing>      3 weeks ago   CMD ["python3"]                                 0B        buildkit.dockerfile.v0
<missing>      3 weeks ago   RUN /bin/sh -c set -eux;  for src in idle3 p…   16.4kB    buildkit.dockerfile.v0
<missing>      3 weeks ago   RUN /bin/sh -c set -eux;   savedAptMark="$(a…   45.1MB    buildkit.dockerfile.v0
<missing>      3 weeks ago   ENV PYTHON_SHA256=8b5536d280142ecf6cdfe15d12…   0B        buildkit.dockerfile.v0
<missing>      3 weeks ago   ENV PYTHON_VERSION=3.15.2                       0B        buildkit.dockerfile.v0
<missing>      3 weeks ago   RUN /bin/sh -c set -eux;  apt-get update;  a…   4.93MB    buildkit.dockerfile.v0
<missing>      3 weeks ago   ENV LANG=C.UTF-8                                0B        buildkit.dockerfile.v0
<missing>      3 weeks ago   ENV PATH=/usr/local/bin:/usr/local/sbin:/usr…   0B        buildkit.dockerfile.v0
<missing>      3 weeks ago   # debian.sh --arch 'amd64' out/ 'trixie' '@1…   87.7MB    debuerreotype 0.17
```

**Biggest layer:** the 87.7 MB Debian trixie root filesystem from the `python:3.15.2-slim` base image, followed by the Python interpreter itself (45.1 MB); my own layers are small (Flask deps 17.5 MB, `app.py` 12.3 kB), so the base image choice dominates the final size.

### Push to GHCR

Tag strategy: **SemVer `1.0.0`** — the first real release of the service, immutable, unlike `:latest` which silently moves to whatever was built last.

```
PS> docker tag devops-info-service:lab02-multi ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
PS> docker push ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
The push refers to repository [ghcr.io/nazarkomarko2009-eng/devops-info-service]
...
ffc78f2f3d71: Pushed
31c254aef842: Pushed
699ccd477a27: Pushed
1.0.0: digest: sha256:c10d219578d9521ba3f8439e27e854a436921b664339a689f63195da83d4a279 size: 856
```

### Anonymous pull from a clean state

```
PS> docker logout ghcr.io
Removing login credentials for ghcr.io
PS> docker rmi ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
Untagged: ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
PS> docker pull ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
1.0.0: Pulling from nazarkomarko2009-eng/devops-info-service
Digest: sha256:c10d219578d9521ba3f8439e27e854a436921b664339a689f63195da83d4a279
Status: Downloaded newer image for ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0
```

The pulled digest matches the pushed one, and it worked without credentials, so the package is public.

- Registry: <https://github.com/users/nazarkomarko2009-eng/packages/container/package/devops-info-service>
- Image: `ghcr.io/nazarkomarko2009-eng/devops-info-service:1.0.0`
- README Docker section: [app_python/README.md](../README.md#docker)

## 5. Challenges & Solutions

**Docker daemon not running.** The first `docker build` failed with `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine ... The system cannot find the file specified`. The `docker` CLI was installed, but on Windows the engine only runs inside Docker Desktop; starting Docker Desktop and waiting for "Engine running" fixed it.

**GHCR push denied twice.** First the push returned `denied` because I had put the token in a variable but skipped `docker login`. After logging in, the push failed with `permission_denied: The token provided does not match expected scopes` — my classic PAT did not have `write:packages`. Adding that scope to the token (the token value stays the same) fixed the push. An earlier token was accidentally visible in a screenshot, so I deleted it and created a new one; the token is read with `Read-Host -AsSecureString` so it never lands in the shell history.

**PowerShell vs bash.** The lab's `echo "exit code: $?"` prints `True`/`False` in PowerShell, not the number, so the gate result has to be read from `$LASTEXITCODE`; likewise `curl` is an alias in Windows PowerShell, so I call `curl.exe`.

**slim has no curl.** I knew this before writing the HEALTHCHECK, so it uses Python's `urllib` instead of installing curl; `docker logs` shows the probe hitting `GET /health` every 30 s with `200`.
