#!/bin/sh
# Cài chương trình "copy nhiều ảnh" cho tài khoản hiện tại (không cần sudo), tự chạy mỗi khi đăng nhập.
#   ./copy-anh/install.sh             cài hoặc cập nhật
#   ./copy-anh/install.sh --remove    gỡ
set -e
UNIT="$HOME/.config/systemd/user/zalo-copy-anh.service"
if [ "$1" = "--remove" ]; then
  systemctl --user disable --now zalo-copy-anh.service || true
  rm -f "$UNIT"; systemctl --user daemon-reload
  echo "Đã gỡ."; exit 0
fi
DIR=$(cd "$(dirname "$0")" && pwd)
/usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null \
  || { echo "Thiếu GTK cho Python. Chạy: sudo apt install python3-gi gir1.2-gtk-3.0"; exit 1; }
mkdir -p "$(dirname "$UNIT")"
cat > "$UNIT" <<EOF
[Unit]
Description=Copy nhiều ảnh đã chấm vào clipboard (Zalo Grader)
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=0

[Service]
ExecStart=/usr/bin/python3 "$DIR/copy_helper.py"
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable zalo-copy-anh.service
systemctl --user restart zalo-copy-anh.service
sleep 2
if systemctl --user is-active --quiet zalo-copy-anh.service; then echo "Đã cài và đang chạy."
else echo "Chưa chạy được:"; journalctl --user -u zalo-copy-anh.service -n 15 --no-pager; exit 1; fi
