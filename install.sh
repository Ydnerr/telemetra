#!/usr/bin/env bash
# One-line installer for Telemetra.
#   curl -fsSL https://raw.githubusercontent.com/Ydnerr/telemetra/main/install.sh | bash
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/Ydnerr/telemetra.git}"
INSTALL_DIR="${INSTALL_DIR:-$HOME/telemetra}"
# Termux already has $PREFIX/bin on PATH; elsewhere use ~/.local/bin.
if [ -n "${PREFIX:-}" ] && [ -d "$PREFIX/bin" ] && [ -w "$PREFIX/bin" ]; then
  DEFAULT_BIN="$PREFIX/bin"
else
  DEFAULT_BIN="$HOME/.local/bin"
fi
BIN_DIR="${BIN_DIR:-$DEFAULT_BIN}"

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

SUDO=""
if [ "$(id -u)" -ne 0 ] && have sudo; then SUDO="sudo"; fi

python_ok() {
  have python3 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'
}

install_packages() {
  say "Installing missing packages: $*"
  if   have pkg;     then pkg install -y "$@"
  elif have apt-get; then $SUDO apt-get update -y && $SUDO apt-get install -y "$@"
  elif have apk;     then $SUDO apk add --no-cache "$@"
  elif have dnf;     then $SUDO dnf install -y "$@"
  elif have pacman;  then $SUDO pacman -Sy --noconfirm "$@"
  else die "No supported package manager found. Install $* manually and re-run."
  fi
}

[ "$(uname -s)" = "Linux" ] || die "This dashboard reads /proc and only runs on Linux (or Android via Termux)."

missing=""
python_ok || missing="python3"
have git  || missing="$missing git"
if [ -n "$missing" ]; then
  # shellcheck disable=SC2086
  install_packages $missing
fi
python_ok || die "Python 3.10 or newer is required."

# Use the current checkout if the script is run from inside the repo.
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$SELF_DIR" ] && [ -f "$SELF_DIR/server.py" ]; then
  INSTALL_DIR="$SELF_DIR"
  say "Using existing checkout at $INSTALL_DIR"
elif [ -d "$INSTALL_DIR/.git" ]; then
  say "Updating $INSTALL_DIR"
  git -C "$INSTALL_DIR" pull --ff-only
else
  say "Cloning into $INSTALL_DIR"
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/telemetra" <<LAUNCHER
#!/usr/bin/env bash
exec python3 "$INSTALL_DIR/server.py" "\$@"
LAUNCHER
chmod +x "$BIN_DIR/telemetra"

say "Installed."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    LINE="export PATH=\"$BIN_DIR:\$PATH\""
    for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
      if [ -f "$rc" ] || [ "$rc" = "$HOME/.bashrc" ]; then
        grep -qxF "$LINE" "$rc" 2>/dev/null || echo "$LINE" >> "$rc"
      fi
    done
    export PATH="$BIN_DIR:$PATH"
    say "Added $BIN_DIR to PATH in your shell profile. Open a new terminal or run: source ~/.bashrc"
    ;;
esac
cat <<MSG

Start it with:   telemetra        (default port 8080)
Custom port:     telemetra 9000
Then open:       http://localhost:8080
MSG
