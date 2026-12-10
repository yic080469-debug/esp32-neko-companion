#!/data/data/com.termux/files/usr/bin/bash
set -u

termux-wake-lock || true
pgrep -x sshd >/dev/null 2>&1 || sshd

ROOTFS="$HOME/ubuntu-rootfs"
CODE_DIR="$HOME/neko_hub"
DATA_DIR="$HOME/neko_hub_data"
mkdir -p "$DATA_DIR/captures"

# Start host Termux camera/battery HTTP bridge if not running
if ! pgrep -f "cam_bridge.py" >/dev/null 2>&1; then
  nohup python3 "$CODE_DIR/cam_bridge.py" >> "$DATA_DIR/cam_bridge.log" 2>&1 &
fi

USER_STOP=0
CHILD_PID=""

handle_stop() {
  USER_STOP=1
  if [ -n "$CHILD_PID" ]; then
    kill -TERM "$CHILD_PID" 2>/dev/null || true
    wait "$CHILD_PID" 2>/dev/null || true
  fi
  exit 0
}
trap handle_stop INT TERM

while true; do
  unset LD_PRELOAD
  proot --link2symlink -0 \
    -r "$ROOTFS" \
    -b /dev -b /proc -b /sys \
    -b "$ROOTFS/tmp:/dev/shm" \
    -b "$CODE_DIR:/neko_hub" \
    -b "$DATA_DIR:/neko_hub_data" \
    -w /neko_hub \
    /usr/bin/env -i \
      HOME=/root \
      PATH=/root/xiaomusic-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
      LANG=C.UTF-8 \
      TZ=Asia/Shanghai \
      NEKO_HUB_DATA_DIR=/neko_hub_data \
      NEKO_HUB_PORT=8091 \
      XIAOMUSIC_URL=http://127.0.0.1:8090 \
      CAM_BRIDGE_URL=http://127.0.0.1:8092 \
      /root/xiaomusic-venv/bin/python /neko_hub/app.py &
  CHILD_PID=$!
  wait "$CHILD_PID" || true
  [ "$USER_STOP" -eq 1 ] && break
  sleep 5
done
