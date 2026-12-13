#!/usr/bin/env bash
# One-line installer for Telemetra.
#   curl -fsSL https://raw.githubusercontent.com/Ydnerr/telemetra/v1.0.0/install.sh | bash
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/Ydnerr/telemetra.git}"
# Pinned to a release tag by default. Override with TELEMETRA_REF=<tag|branch|commit>.
REF="${TELEMETRA_REF:-v1.0.0}"
INSTALL_DIR="${INSTALL_DIR:-$HOME/telemetra}"
# Termux already has $PREFIX/bin on PATH; elsewhere use ~/.local/bin.
if [ -n "${PREFIX:-}" ] && [ -d "$PREFIX/bin" ] && [ -w "$PREFIX/bin" ]; then
  DEFAULT_BIN="$PREFIX/bin"
else
  DEFAULT_BIN="$HOME/.local/bin"
fi
BIN_DIR="${BIN_DIR:-$DEFAULT_BIN}"

valid_ref()  { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]]; }
valid_path() { [[ "$1" = /* && "$1" != *[$'\n\r']* ]]; }

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

valid_ref "$REF" || die "Invalid TELEMETRA_REF: $REF"
case "$REPO_URL" in -*) die "Invalid REPO_URL";; esac
valid_path "$INSTALL_DIR" || die "INSTALL_DIR must be an absolute path"
valid_path "$BIN_DIR" || die "BIN_DIR must be an absolute path"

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

if [ "$(id -u)" -eq 0 ]; then
  echo "warning: running as root. Telemetra can pause/kill processes; prefer a normal user." >&2
fi

verify_checksums() {
  # $1 = directory, $2 = "strict" (abort on mismatch) or "warn"
  have sha256sum || { echo "warning: sha256sum not found, skipping integrity check." >&2; return 0; }
  [ -f "$1/SHA256SUMS" ] || { [ "$2" = strict ] && die "SHA256SUMS missing, refusing to install."; return 0; }
  if (cd "$1" && sha256sum -c SHA256SUMS >/dev/null 2>&1); then
    say "Integrity check passed (SHA256SUMS)."
  elif [ "$2" = strict ]; then
    die "Checksum mismatch. The downloaded files do not match SHA256SUMS; aborting."
  else
    echo "warning: local files differ from SHA256SUMS (modified checkout?)." >&2
  fi
}

# Use the current checkout if the script is run from inside the repo.
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$SELF_DIR" ] && [ -f "$SELF_DIR/server.py" ]; then
  INSTALL_DIR="$SELF_DIR"
  say "Using existing checkout at $INSTALL_DIR"
  verify_checksums "$INSTALL_DIR" warn
else
  if [ -d "$INSTALL_DIR/.git" ]; then
    say "Updating $INSTALL_DIR to $REF"
  else
    say "Cloning $REPO_URL into $INSTALL_DIR"
    git init -q "$INSTALL_DIR"
    git -C "$INSTALL_DIR" remote add origin "$REPO_URL"
  fi
  git -C "$INSTALL_DIR" fetch -q --depth 1 origin -- "$REF"
  git -C "$INSTALL_DIR" checkout -q --force FETCH_HEAD
  say "Installed ref $REF at commit $(git -C "$INSTALL_DIR" rev-parse --short HEAD)"
  verify_checksums "$INSTALL_DIR" strict
fi

mkdir -p "$BIN_DIR"
{
  printf '#!/usr/bin/env bash\n'
  printf 'exec python3 %q "$@"\n' "$INSTALL_DIR/server.py"
} > "$BIN_DIR/telemetra"
chmod +x "$BIN_DIR/telemetra"

say "Installed."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    LINE="$(printf 'export PATH=%q:"$PATH"' "$BIN_DIR")"
    # .profile covers login shells (ash/sh on Alpine, bash login); .bashrc/.zshrc cover interactive ones.
    for rc in "$HOME/.profile" "$HOME/.bashrc" "$HOME/.zshrc"; do
      if [ -f "$rc" ] || [ "$rc" = "$HOME/.profile" ] || [ "$rc" = "$HOME/.bashrc" ]; then
        grep -qxF "$LINE" "$rc" 2>/dev/null || echo "$LINE" >> "$rc"
      fi
    done
    export PATH="$BIN_DIR:$PATH"
    say "Added $BIN_DIR to PATH in your shell profile. Open a new terminal, or run: . ~/.profile"
    ;;
esac
cat <<MSG

Start it with:   telemetra        (default port 8080)
Custom port:     telemetra 9000
Then open the link it prints (it includes a one-off access token).
MSG
