#!/bin/bash
# Nhấp đúp file này trên macOS để chạy web app booktrans (xem README.md, mục "Install and run").
# Cổng khác: BOOKTRANS_PORT=9000 ./booktrans.command

cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH:/usr/sbin"
PORT="${BOOKTRANS_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"

# Giữ cửa sổ lại để kịp đọc lỗi.
fail() {
    echo
    echo "LỖI: $1"
    read -r -p "Nhấn Enter để đóng..."
    exit 1
}

command -v uv >/dev/null 2>&1 ||
    fail "Chưa cài uv. Cài theo https://docs.astral.sh/uv/ rồi nhấp đúp lại."

# Cổng đang có chương trình nghe: nếu là booktrans thì chỉ mở trình duyệt.
if lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN >/dev/null 2>&1; then
    if curl -s --max-time 5 "${URL}" | grep -q "<title>booktrans"; then
        echo "booktrans đã chạy sẵn tại ${URL}"
        case " $* " in *" --no-browser "*) ;; *) open "${URL}" ;; esac
        exit 0
    fi
    fail "Cổng ${PORT} đang bị chương trình khác dùng."
fi

echo "Đang kiểm tra thư viện (lần đầu có thể mất vài phút)..."
uv sync || fail "Cài đặt thất bại, xem thông báo phía trên."

echo "Giữ cửa sổ này mở khi đang dùng. Nhấn Ctrl-C để tắt."
uv run booktrans serve --port "${PORT}" "$@"
status=$?
# 130 = người dùng nhấn Ctrl-C, không phải lỗi.
[ "${status}" -eq 0 ] || [ "${status}" -eq 130 ] || fail "booktrans dừng đột ngột (mã ${status})."
