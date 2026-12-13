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
- **Built-in terminal** for running quick shell commands.
- **Responsive UI** that works on phones and desktops.
- **No dependencies:** Python standard library only, with no `pip install` and no build step.

## Quick install

Run this one-liner. It installs Python and git if they are missing, downloads the project and adds a `telemetra` command:

```bash
curl -fsSL https://raw.githubusercontent.com/Ydnerr/telemetra/main/install.sh | bash
```

Then start it:

```bash
telemetra
```

Open <http://localhost:8080> in your browser.

The installer supports `apt` (Debian, Ubuntu, proot distros), `pkg` (Termux), `apk`, `dnf` and `pacman`. If `~/.local/bin` is not on your `PATH`, the installer prints the line to add.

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
| `HOST` | `127.0.0.1` | Address to bind to. Use `0.0.0.0` to allow other devices (see Security). |
| `TERMINAL_CWD` | `/` | Starting directory for the built-in terminal. |
| `DISABLE_TERMINAL` | `0` | Set to `1` to disable the terminal endpoint. |

The port is the first argument: `python3 server.py 9000`.

Example:

```bash
DISABLE_TERMINAL=1 TERMINAL_CWD=/home/me python3 server.py 9000
```

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/telemetry` | Full telemetry snapshot (CPU, memory, disk, processes, temperature). |
| GET | `/api/health` | Health check. |
| POST | `/api/process/signal` | Body: `{"pid": 123, "action": "stop" \| "cont" \| "term"}`. |
| POST | `/api/terminal/exec` | Body: `{"cmd": "uname -a"}`. Runs with an 8-second timeout. |

POST requests must use `Content-Type: application/json`.

## Security

> **This dashboard can run shell commands and send signals to processes.** Treat it like an open shell.

- By default it listens on **127.0.0.1 only**, so only the local machine can reach it.
- POST endpoints reject non-JSON requests and unexpected `Host` headers, which blocks cross-site requests from web pages and DNS rebinding.
- There is **no authentication**. If you set `HOST=0.0.0.0`, anyone on your network can execute commands as the user running the server. Only do this on a network you fully trust, or put the server behind a reverse proxy with authentication.
- Run it as a normal user, not root, unless you need to.
- Set `DISABLE_TERMINAL=1` if you only need monitoring.
- The process manager refuses to signal PID 1, itself, and a few protected process names (`init`, `sh`, `bash`, `libproot.so`).

## Project structure

```
index.html            Frontend markup and JavaScript
style.css             Styles
server.py             HTTP server and API
telemetry.py          /proc parsing
tests/                Unit tests
install.sh            One-line installer
```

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
