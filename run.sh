#!/usr/bin/env bash
# Install a launcher that checks the latest release on every invocation.
set -eu

INSTALL_DIR="${HOME}/.local/share/agy-patcher"
BIN_DIR="${HOME}/.local/bin"
mkdir -p "$INSTALL_DIR" "$BIN_DIR"
cat > "$BIN_DIR/agy-patcher" <<'EOF'
#!/usr/bin/env bash
set -u
repo="${AGY_REPO:-MickeyPickey/agy-patcher}"
dir="${HOME}/.local/share/agy-patcher"
script="$dir/patcher.py"
mkdir -p "$dir"
if ! command -v python3 >/dev/null 2>&1; then
    echo 'Python 3 is required to run agy-patcher on this platform.' >&2
    exit 1
fi
tag=$(curl -fsSL --connect-timeout 5 --max-time 10 -H 'User-Agent: agy-patcher' \
    "https://api.github.com/repos/$repo/releases/latest" 2>/dev/null | \
    python3 -c 'import json,re,sys; v=json.load(sys.stdin).get("tag_name", ""); print(v if re.fullmatch(r"v\d+\.\d+\.\d+", v) else "")' 2>/dev/null || true)
if [ -n "$tag" ]; then
    tmp=$(mktemp "$dir/patcher.XXXXXXXX")
    if curl -fsSL --connect-timeout 5 --max-time 15 "https://raw.githubusercontent.com/$repo/$tag/patcher.py" -o "$tmp" && \
       python3 -c 'import ast,sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$tmp" && \
       [ "$(python3 "$tmp" --version 2>/dev/null)" = "Antigravity Patcher $tag" ]; then
        mv -f "$tmp" "$script"
    else
        echo 'Could not refresh the release script; using the cached copy if available.' >&2
    fi
    rm -f "$tmp"
fi
if [ ! -f "$script" ]; then
    echo 'No cached release script is available.' >&2
    exit 1
fi
exec python3 "$script" "$@"
EOF
chmod +x "$BIN_DIR/agy-patcher"
case ":${PATH}:" in
    *:"$BIN_DIR":*) ;;
    *)
        export PATH="$BIN_DIR:$PATH"
        for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
            if [ -f "$rc" ] && ! grep -Fq '# agy-patcher PATH' "$rc"; then
                printf '\n# agy-patcher PATH\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$rc"
            fi
        done
        ;;
esac
exec "$BIN_DIR/agy-patcher" "$@"
