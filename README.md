# Telemetra

A lightweight, zero-dependency server monitoring dashboard that reads live telemetry straight from `/proc`. It runs on any Linux machine, and on Android through Termux or any proot-based distro. The backend is a single Python script and the frontend is plain HTML and CSS.

## Preview

![Telemetra desktop dashboard](docs/preview-desktop.png)

<p align="center">
  <img src="docs/preview-mobile.png" alt="Telemetra on mobile" width="320">
</p>

*Screenshots use sample data.*

## Features

- **Live metrics:** CPU, RAM, swap, uptime and load average, refreshed every 1.2 seconds.
- **Charts:** CPU and memory trend, and a memory breakdown donut.
- **Process manager:** list processes, pause, resume or terminate them.
- **Per-core CPU view,** SoC temperature and root filesystem usage.
- **Responsive UI** that works on phones and desktops.
- **No dependencies:** Python standard library only, with no `pip install` and no build step.

## Quick install

The installer is pinned to a release tag, so you always get the exact version you read, not whatever is on `main` today:

```bash
curl -fsSL https://raw.githubusercontent.com/Ydnerr/telemetra/v1.0.0/install.sh | bash
```

Then start it:

```bash
telemetra
```

Open <http://localhost:8080> in your browser.

### Safer: inspect before running

Piping a script from the internet into a shell means trusting it blindly. If you prefer to read it first:

```bash
curl -fsSLO https://raw.githubusercontent.com/Ydnerr/telemetra/v1.0.0/install.sh
less install.sh
bash install.sh
```

What the installer does: installs Python 3.10+ and git if missing, fetches the pinned tag, verifies the downloaded files against `SHA256SUMS` (it aborts on any mismatch), and adds a `telemetra` launcher to your `PATH`. It supports `apt`, `pkg` (Termux), `apk`, `dnf` and `pacman`. Set `TELEMETRA_REF=<tag|branch|commit>` to install a different version. Run it as a normal user when possible; it warns if you are root.

## Manual install

```bash
git clone https://github.com/Ydnerr/telemetra.git
cd telemetra
python3 server.py
```

**Requirements:** Linux with `/proc`, and Python 3.10 or newer.

## Configuration

Set these environment variables before starting the server:

| Variable | Default | Description |
|---|---|---|
| `TELEMETRA_TOKEN` | *(empty)* | Shared secret (16+ chars). When set, the API requires `Authorization: Bearer <token>`; the dashboard asks for it once per browser session. **Required** if `HOST` is not loopback. |
| `DISABLE_PROCESS_CONTROL` | `0` | Set to `1` for a read-only dashboard: pause/resume/kill are disabled on the server and hidden in the UI. |
| `ALLOWED_HOSTS` | *(empty)* | Comma-separated extra `Host` headers accepted in loopback mode, e.g. your tunnel hostname. |
| `HOST` | `127.0.0.1` | Address to bind to. Use `0.0.0.0` to allow other devices (see Security). |

The port is the first argument: `python3 server.py 9000`.

Example:

```bash
HOST=127.0.0.1 python3 server.py 9000
```

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/telemetry` | Full telemetry snapshot (CPU, memory, disk, processes, temperature). |
| GET | `/api/health` | Health check. |
| POST | `/api/process/signal` | Body: `{"pid": 123, "action": "stop" \| "cont" \| "term"}`. |

With `TELEMETRA_TOKEN` set, `/api/telemetry` and `/api/process/signal` require the bearer token (`/api/health` stays open for health checks). POST requests must use `Content-Type: application/json`.

## Security

> **Telemetra can pause and terminate processes.** Treat it as a privileged tool.

- By default it listens on **127.0.0.1 only**, so only the local machine can reach it.
- Authentication is **optional** (`TELEMETRA_TOKEN`). The server refuses to listen on a non-loopback address unless a token is set. A token is a single shared secret over plain HTTP, so only use it on a trusted network or behind HTTPS (for example a tunnel or reverse proxy).
- POST endpoints reject non-JSON requests, unexpected `Host` headers and bodies larger than 4 KB, which blocks cross-site requests from web pages and DNS rebinding.
- Only `index.html` and `style.css` are served; other project files are not reachable over HTTP.
- The process manager refuses to signal PID 1, itself, and a few protected process names (`init`, `sh`, `bash`, `libproot.so`).
- There is no shell access: the project has no terminal or command-execution endpoint.
- For anything reachable from outside your device, also set `DISABLE_PROCESS_CONTROL=1` unless you really need remote kill/pause.
- Run it as a normal user, not root, unless you need to manage other users' processes.

## Remote access with Cloudflare Tunnel

A tunnel lets you open the dashboard from outside your network without port forwarding. **The tunnel is only a connection, not security**: a random URL is not access control. Combine three layers: Cloudflare Access (who may reach it), `TELEMETRA_TOKEN` (the origin checks too) and Telemetra bound to `127.0.0.1`.

1. Start Telemetra locally with a token, read-only, and your public hostname allowed:

   ```bash
   export TELEMETRA_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(24))")
   echo "$TELEMETRA_TOKEN"   # save it, you will type it in the browser once
   DISABLE_PROCESS_CONTROL=1 ALLOWED_HOSTS=telemetra.example.com telemetra
   ```

2. Create a named tunnel (needs a domain on Cloudflare):

   ```bash
   cloudflared tunnel login
   cloudflared tunnel create telemetra
   cloudflared tunnel route dns telemetra telemetra.example.com
   ```

   `~/.cloudflared/config.yml`:

   ```yaml
   tunnel: telemetra
   credentials-file: /home/you/.cloudflared/<TUNNEL-ID>.json
   ingress:
     - hostname: telemetra.example.com
       service: http://127.0.0.1:8080
     - service: http_status:404
   ```

3. In the Cloudflare Zero Trust dashboard, add a **Self-hosted Access application** for `telemetra.example.com` with a policy that allows only your own email or identity.
4. Keep the tunnel alive with automatic restarts and backoff:

   ```bash
   scripts/tunnel.sh telemetra
   ```

For a quick throwaway test, `scripts/tunnel.sh quick` gives a random `trycloudflare.com` URL. It is public, so still use a token, and add that hostname to `ALLOWED_HOSTS`.

Notes:
- Telemetra checks its own token but does **not** validate Cloudflare Access JWTs (that needs a crypto library, and this project has no dependencies). Access at the edge plus the token at the origin gives two independent layers.
- Cloudflare proxies your traffic, so it can see it.
- On Android, disable battery optimization for Termux, run `termux-wake-lock`, and consider Termux:Boot so Telemetra and the tunnel survive restarts. Android may still kill background processes.

## Project structure

```
index.html            Frontend markup and JavaScript
style.css             Styles
server.py             HTTP server and API
telemetry.py          /proc parsing
tests/                Unit tests
install.sh            Pinned, checksum-verified installer
SHA256SUMS            Hashes of the runtime files
scripts/tunnel.sh     Cloudflare tunnel runner with restart backoff
```

## Releasing (maintainers)

After changing `server.py`, `telemetry.py`, `index.html` or `style.css`, refresh the checksums (a unit test fails if you forget):

```bash
sha256sum server.py telemetry.py index.html style.css > SHA256SUMS
git add . && git commit -m "Release v1.0.1"
git tag v1.0.1 && git push origin main v1.0.1
```

Then update the version in the install URLs and in `install.sh` (`REF`) to the new tag.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Troubleshooting

- **Blank or unstyled page:** hard refresh to bypass the browser cache.
- **Install fails with "Python 3.10 or newer is required":** upgrade Python, or install a newer one through your package manager.
- **Dashboard shows "SIM MODE" or every core has the same value:** the server could not read `/proc/stat` (common on native Android/Termux). Telemetra then falls back to per-process CPU, so all cores show the same share. For full per-core data, run it inside a proot distro or on a regular Linux machine.
- **Some process or temperature values are zero:** the kernel or container may not expose them in `/proc` or `/sys`. This is common inside proot and containers.
- **Port already in use:** start on another port, e.g. `telemetra 9000`.

## License

[MIT](LICENSE)
