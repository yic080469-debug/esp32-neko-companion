#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# One-click frpc installer & Termux:Boot autostart for OPPO PHJ110
# Usage:
#   FRP_SERVER="47.238.187.41" FRP_TOKEN="<your-token>" bash setup_frpc_termux.sh
# Optional env vars:
#   FRP_PORT=7000  FRP_VERSION=0.72.0

FRP_SERVER="${FRP_SERVER:-${1:-}}"
FRP_TOKEN="${FRP_TOKEN:-${2:-}}"
FRP_PORT="${FRP_PORT:-7000}"
FRP_VERSION="${FRP_VERSION:-0.72.0}"

if [ -z "$FRP_SERVER" ] || [ -z "$FRP_TOKEN" ]; then
  echo "Usage: FRP_SERVER=<ip> FRP_TOKEN=<token> bash $0"
  exit 1
fi

mkdir -p "$HOME/neko_hub/bin" "$HOME/neko_hub_data" "$HOME/.termux/boot"

FRPC_BIN="$HOME/neko_hub/bin/frpc"
if [ ! -x "$FRPC_BIN" ]; then
  echo "[1/3] Downloading frpc v${FRP_VERSION} (linux_arm64)..."
  if curl -fsSL --max-time 20 -o "$FRPC_BIN.tmp" "http://${FRP_SERVER}/sites/dl/frpc_arm64" && [ -s "$FRPC_BIN.tmp" ]; then
    mv "$FRPC_BIN.tmp" "$FRPC_BIN"
    chmod 755 "$FRPC_BIN"
  else
    rm -f "$FRPC_BIN.tmp"
    if command -v frpc >/dev/null 2>&1; then
      FRPC_BIN="$(command -v frpc)"
    elif command -v pkg >/dev/null 2>&1 && pkg install -y frp >/dev/null 2>&1; then
      FRPC_BIN="$(command -v frpc)"
    else
      TMP_DIR="$(mktemp -d)"
      curl -fsSL -o "$TMP_DIR/frp.tar.gz" "https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/frp_${FRP_VERSION}_linux_arm64.tar.gz"
      tar -xzf "$TMP_DIR/frp.tar.gz" -C "$TMP_DIR"
      cp "$TMP_DIR/frp_${FRP_VERSION}_linux_arm64/frpc" "$FRPC_BIN"
      chmod 755 "$FRPC_BIN"
      rm -rf "$TMP_DIR"
    fi
  fi
fi

echo "Using frpc: $FRPC_BIN ($("$FRPC_BIN" --version 2>/dev/null || echo unknown))"

echo "[2/3] Writing $HOME/neko_hub_data/frpc.toml..."
cat > "$HOME/neko_hub_data/frpc.toml" <<EOF
serverAddr = "${FRP_SERVER}"
serverPort = ${FRP_PORT}

auth.method = "token"
auth.token = "${FRP_TOKEN}"

transport.tls.enable = true
transport.heartbeatInterval = 30
transport.heartbeatTimeout = 90
loginFailExit = false

[[proxies]]
name = "neko-hub"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8091
remotePort = 18091

[[proxies]]
name = "xiaomusic"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8090
remotePort = 18090
EOF
chmod 600 "$HOME/neko_hub_data/frpc.toml"

echo "[3/3] Writing Termux:Boot script & starting frpc..."
cat > "$HOME/.termux/boot/start-frpc-boot.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock || true
sleep 10
FRPC_BIN="$HOME/neko_hub/bin/frpc"
[ -x "$FRPC_BIN" ] || FRPC_BIN="$(command -v frpc || true)"
if [ -x "$FRPC_BIN" ] && [ -f "$HOME/neko_hub_data/frpc.toml" ]; then
  pgrep -f "frpc.*frpc.toml" >/dev/null 2>&1 || nohup "$FRPC_BIN" -c "$HOME/neko_hub_data/frpc.toml" >> "$HOME/neko_hub_data/frpc.log" 2>&1 &
fi
EOF
chmod 755 "$HOME/.termux/boot/start-frpc-boot.sh"

pkill -f "frpc.*frpc.toml" >/dev/null 2>&1 || true
sleep 1
nohup "$FRPC_BIN" -c "$HOME/neko_hub_data/frpc.toml" >> "$HOME/neko_hub_data/frpc.log" 2>&1 &
sleep 3

echo "=== Recent frpc.log ==="
tail -n 15 "$HOME/neko_hub_data/frpc.log" || true
