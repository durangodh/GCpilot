#!/usr/bin/env bash
# Set a Jetson Orin Nano Super (JetPack 6.2 or newer) up to run comma's big model for the phone. See README.md.
# Run it again to update; it is safe to repeat.
set -euo pipefail

SRC=$(realpath "$(dirname "${BASH_SOURCE[0]}")/../..")
ROOT=/opt/bigmodel
OWNER=${SUDO_USER:-}

fail() { echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] && [ -n "$OWNER" ] && [ "$OWNER" != root ] || fail "run it as: sudo bash tools/jetson/install.sh"
[ -f /etc/nv_tegra_release ] || fail "this is not a Jetson"
[ -f "$SRC/third_party/jetlink/jetlink/server/main.py" ] || fail "third_party/jetlink is missing"
[ -f "$SRC/selfdrive/modeld/big_model.json" ] || fail "selfdrive/modeld/big_model.json is missing"

echo "== 1/6 packages"
python3 -c 'import tensorrt' 2>/dev/null && ldconfig -p | grep libnvrtc >/dev/null || { apt-get update; apt-get install -y nvidia-jetpack; }
python3 -c 'import tensorrt' || fail "TensorRT for Python is missing (sudo apt install nvidia-jetpack)"
apt-get install -y python3-venv gcc dnsmasq-base network-manager

echo "== 2/6 program"
systemctl stop bigmodel.service 2>/dev/null || true
mkdir -p "$ROOT/cache"
rm -rf "$ROOT/jetlink" && cp -R "$SRC/third_party/jetlink/jetlink" "$ROOT/jetlink"
cp "$SRC/selfdrive/modeld/big_model.json" "$SRC/tools/jetson/power_setup.py" "$SRC/tools/jetson/get_model.py" \
  "$SRC/tools/jetson/big_model_graph.onnx.gz" "$ROOT/"
chown -R "$OWNER" "$ROOT"
[ -x "$ROOT/venv/bin/python" ] || sudo -u "$OWNER" python3 -m venv --system-site-packages "$ROOT/venv"
sudo -u "$OWNER" "$ROOT/venv/bin/pip" install -q numpy==1.26.4 onnx==1.23.0 cuda-python==12.9.0

echo "== 3/6 model (770 MB)"
sudo -u "$OWNER" "$ROOT/venv/bin/python" "$ROOT/get_model.py" "$ROOT/big_model.json" "$ROOT/big_driving_supercombo.onnx"

echo "== 4/6 power mode"
python3 "$ROOT/power_setup.py" || echo "WARNING: not at full speed, see above"

echo "== 5/6 building the engine (takes several minutes, once)"
cd "$ROOT"
sudo -u "$OWNER" env PYTHONPATH="$ROOT" "$ROOT/venv/bin/python" -m jetlink.server.main --backend trt --cache "$ROOT/cache" \
  --build "$ROOT/big_driving_supercombo.onnx"

echo "== 6/6 LAN and services"
LAN=$(for d in /sys/class/net/*; do n=$(basename "$d"); [ -e "$d/device" ] && [ ! -e "$d/wireless" ] && [ "$(cat "$d/type")" = 1 ] &&
  case "$n" in e*) echo "$n";; esac; done | head -1 || true)
[ -n "$LAN" ] || fail "no wired LAN port found"
# the port to the phone: a fixed address, and never the way to the internet. Used from the next boot, so that an
# internet connection over this port keeps working until then
nmcli -t -f NAME connection show | grep -x bigmodel-phone >/dev/null && nmcli connection delete bigmodel-phone
nmcli connection add type ethernet ifname "$LAN" con-name bigmodel-phone autoconnect yes save yes \
  connection.autoconnect-priority 100 ipv4.method manual ipv4.addresses 198.18.77.2/24 ipv4.never-default yes ipv6.method disabled

cat > /etc/systemd/system/bigmodel-power.service <<EOF
[Unit]
Description=Full speed for the big driving model
After=nvpmodel.service
Before=bigmodel.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $ROOT/power_setup.py
RemainAfterExit=yes
TimeoutStartSec=60

[Install]
WantedBy=multi-user.target
EOF

# listens on the phone's LAN address only; it starts loading the model before the cable is up. It serves one connection
# at a time: a pulled cable has to end the old one within seconds, or the phone could not connect again
cat > /etc/systemd/system/bigmodel.service <<EOF
[Unit]
Description=comma's big driving model for the phone
After=local-fs.target bigmodel-power.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=$OWNER
SupplementaryGroups=video render
WorkingDirectory=$ROOT
Environment=PYTHONUNBUFFERED=1 PYTHONPATH=$ROOT OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
ExecStartPre=+/sbin/sysctl -q -w net.ipv4.ip_nonlocal_bind=1
ExecStartPre=+/sbin/sysctl -q -w net.ipv4.tcp_keepalive_time=5 net.ipv4.tcp_keepalive_intvl=2 net.ipv4.tcp_keepalive_probes=3 net.ipv4.tcp_retries2=6
ExecStart=$ROOT/venv/bin/python -m jetlink.server.main --backend trt --transport tcp --host 198.18.77.2 --port 5599 --cache $ROOT/cache
Restart=always
RestartSec=3
TimeoutStopSec=15
KillSignal=SIGINT

[Install]
WantedBy=multi-user.target
EOF

# gives the phone its address (198.18.77.1) and no gateway or name server, so its internet stays as it is
cat > /etc/systemd/system/bigmodel-dhcp.service <<EOF
[Unit]
Description=Address for the phone on the LAN
After=NetworkManager.service

[Service]
ExecStart=/usr/sbin/dnsmasq --keep-in-foreground --conf-file=/dev/null --port=0 --interface=$LAN --bind-dynamic --no-ping \\
  --dhcp-range=198.18.77.1,198.18.77.1,255.255.255.0,infinite --dhcp-option=3 --dhcp-option=6 --dhcp-authoritative --leasefile-ro
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable bigmodel-power.service bigmodel.service bigmodel-dhcp.service
echo
echo "Done. Connect the LAN cable to the phone's hub and reboot: sudo reboot"
