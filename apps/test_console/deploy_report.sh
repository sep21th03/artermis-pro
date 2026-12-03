#!/bin/sh
# Xuất báo cáo lịch sử chạy rồi đưa lên VPS (ssh hỏi mật khẩu, không lưu ở đâu).
#
#   sh apps/test_console/deploy_report.sh            # cập nhật nội dung
#   sh apps/test_console/deploy_report.sh --setup    # lần đầu: cấu hình nginx (xem công khai, không đăng nhập)
#
# Biến môi trường (tuỳ chọn):
#   REPORT_HOST=root@103.199.18.222  REPORT_DIR=/var/www/hunonic-report  REPORT_PORT=8090
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
HOST=${REPORT_HOST:-root@103.199.18.222}
DIR=${REPORT_DIR:-/var/www/hunonic-report}
PORT=${REPORT_PORT:-8090}
OUT="$HERE/data/report"
# Một kết nối ssh dùng chung cho mọi lệnh bên dưới: chỉ nhập mật khẩu một lần.
SOCK=${REPORT_SSH_SOCK:-"${TMPDIR:-/tmp}/hunonic-report-ssh-%r@%h"}
SSH="ssh -o ControlMaster=auto -o ControlPath=$SOCK -o ControlPersist=120"

"$ROOT/.venv/bin/python" "$HERE/publish_report.py" --out "$OUT"

if [ "${1:-}" = "--setup" ]; then
  $SSH "$HOST" "sh -s '$DIR' '$PORT'" <<'REMOTE'
set -eu
DIR=$1 PORT=$2
CONF=/etc/nginx/conf.d/hunonic-report.conf
command -v nginx >/dev/null || { echo "VPS chưa có nginx: apt-get install -y nginx rồi chạy lại."; exit 1; }
if [ -e "$CONF" ]; then echo "Đã có $CONF, giữ nguyên (xoá file đó nếu muốn tạo lại)."; else
  if ss -ltn | awk '{print $4}' | grep -q ":$PORT\$"; then echo "Cổng $PORT đang bận: đặt REPORT_PORT khác."; exit 1; fi
  mkdir -p "$DIR"
  cat > "$CONF" <<EOF
server {
    listen $PORT;
    server_name _;
    root $DIR;
    index index.html;
    add_header X-Robots-Tag "noindex, nofollow" always;
    location / { try_files \$uri \$uri/ =404; }
}
EOF
  nginx -t && systemctl reload nginx
  command -v ufw >/dev/null && ufw status | grep -q "Status: active" && ufw allow "$PORT/tcp" || true
  echo "Đã cấu hình nginx: cổng $PORT, thư mục $DIR (không cần đăng nhập)."
fi
REMOTE
fi

$SSH "$HOST" "mkdir -p '$DIR'"
rsync -az --delete -e "$SSH" "$OUT/" "$HOST:$DIR/"
[ -n "${REPORT_SSH_SOCK:-}" ] || $SSH -O exit "$HOST" 2>/dev/null || true
echo "Xong: http://${HOST#*@}:$PORT/"
