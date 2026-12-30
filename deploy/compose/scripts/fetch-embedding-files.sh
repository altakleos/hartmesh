#!/usr/bin/env bash
# Run from a trusted bundle. An optional previous model directory can supply files offline.
set -euo pipefail
root=$(cd "$(dirname "$0")/../embeddings" && pwd)
old=${1:-}
tmp=
trap 'if [[ -n "$tmp" ]]; then unlink "$tmp"; fi' EXIT

valid() {
    [[ -f "$1" && $(wc -c <"$1") == "$size" && $(sha256sum <"$1" | cut -d' ' -f1) == "$digest" ]]
}

while read -r name size digest url; do
    case "$name" in
        tokenizer.json|onnx/model_q4.onnx|onnx/model_q4.onnx_data) ;;
        *) echo "Unexpected file in embeddings/files.txt" >&2; exit 1 ;;
    esac
    target="$root/model/$name"
    if valid "$target"; then continue; fi
    mkdir -p "$(dirname "$target")"
    tmp=$(mktemp "$target.XXXXXXXX")
    if [[ -n "$old" ]] && valid "$old/$name"; then
        cat "$old/$name" > "$tmp"
    else
        curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-time 900 --max-filesize "$size" "$url" > "$tmp"
    fi
    if ! valid "$tmp"; then
        echo "Wrong size or checksum for $name" >&2
        exit 1
    fi
    chmod 0644 "$tmp"
    mv -fT "$tmp" "$target"
    tmp=
done < "$root/files.txt"
