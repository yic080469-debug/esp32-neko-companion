#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock || true
pgrep -x sshd >/dev/null 2>&1 || sshd
sleep 8
pgrep -f "cam_bridge.py" >/dev/null 2>&1 || nohup python3 "$HOME/neko_hub/cam_bridge.py" >> "$HOME/neko_hub_data/cam_bridge.log" 2>&1 &
pgrep -f "start-neko-hub.sh" >/dev/null 2>&1 || nohup "$HOME/neko_hub/start-neko-hub.sh" >> "$HOME/neko_hub_data/neko_hub_boot.log" 2>&1 &
