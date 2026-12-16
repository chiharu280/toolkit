#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$0")"
dest="$HOME/.local/bin/onnxops"
py=$("${PYTHON:-python3}" -I -c '
import sys
if sys.version_info < (3,10):
    sys.exit("需要 Python 3.10 或更高版本")
try:
    import onnx, inspect
    assert "format" in inspect.signature(onnx.load).parameters
except (ImportError, AssertionError):
    sys.exit("请按 README 配置 ONNX 并用 PYTHON 指定解释器")
print(sys.executable)')
if [[ "$py" =~ [[:space:]] || ${#py} -gt 120 ]]; then
    echo '请使用不含空白且较短的 Python 路径' >&2
    exit 1
fi
mkdir -p "$HOME/.local/bin"
tmp=$(mktemp "$HOME/.local/bin/.onnxops.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
{ printf '#!%s -I\n' "$py"; tail -n +2 onnxops.py; } >"$tmp"
chmod 755 "$tmp"
"$tmp" --help >/dev/null
found=$(command -v onnxops || true)
if [[ -n "$found" && "$found" != "$dest" ]]; then
    echo "已有同名命令 $found，停止安装" >&2
    exit 1
fi
if [[ -L "$dest" || -e "$dest" ]]; then
    if [[ -L "$dest" || ! -f "$dest" || ! -x "$dest" ]] || ! cmp -s "$tmp" "$dest"; then
        echo "拒绝覆盖 $dest" >&2
        exit 1
    fi
else
    ln -T "$tmp" "$dest"
fi
echo "已就绪 $dest"
if ! command -v onnxops >/dev/null; then
    echo '请执行 export PATH="$HOME/.local/bin:$PATH"'
fi
