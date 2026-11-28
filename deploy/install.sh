#!/usr/bin/env bash
# Download one immutable source revision, then run its interactive installer.
set -euo pipefail
umask 077
repo=nickfox395/ZhongYu-note-AI-helper-VPS
ref=main
source_dir=
args=("$@")
while (($#)); do
  case "$1" in
    --repo|--ref|--source)
      (($# >= 2)) || { echo "参数 $1 缺少值" >&2; exit 2; }
      case "$1" in --repo) repo=$2;; --ref) ref=$2;; --source) source_dir=$2;; esac
      shift 2;;
    --help|-h)
      echo '用法：bash install.sh [--mode auto|user|system] [--repo owner/name] [--ref main]'
      echo '普通用户使用 ~/.local，root 使用 /opt；已有配置自动升级。'
      echo '--non-interactive 仅支持已有完整配置；--source PATH 使用已下载源码。'
      exit 0;;
    *) shift;;
  esac
done
for program in python3 curl tar; do
  if ! command -v "$program" >/dev/null; then
    if [[ $EUID == 0 ]] && command -v apt-get >/dev/null; then
      apt-get update
      apt-get install -y python3 curl tar ca-certificates
      break
    fi
    echo "缺少 $program，请先安装 python3、curl、tar、ca-certificates。" >&2
    exit 1
  fi
done
python3 -c 'import sys; assert sys.version_info >= (3, 9), "安装向导需要 Python 3.9+；运行时将自动安装 Python 3.12"'
if [[ -n $source_dir ]]; then
  exec python3 "$source_dir/deploy/setup.py" "${args[@]}"
fi
[[ $repo =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ && $ref =~ ^[a-zA-Z0-9_./-]+$ ]] || { echo '仓库或版本无效' >&2; exit 2; }
download_dir=$(mktemp -d -t zhongyu-install.XXXXXXXX)
trap 'rm -rf -- "$download_dir"' EXIT
encoded_ref=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$ref")
curl -fLsS --retry 3 --connect-timeout 15 --max-time 90 --proto '=https' \
  "https://api.github.com/repos/$repo/commits/$encoded_ref" -o "$download_dir/commit.json"
revision=$(python3 -c 'import json,re,sys; s=json.load(open(sys.argv[1]))["sha"]; assert re.fullmatch("[0-9a-f]{40}",s); print(s)' "$download_dir/commit.json")
echo "下载 $repo 的提交 $revision"
curl -fLsS --retry 3 --connect-timeout 15 --max-time 300 --proto '=https' \
  "https://codeload.github.com/$repo/tar.gz/$revision" -o "$download_dir/source.tar.gz"
python3 - "$download_dir" <<'PY'
import pathlib, sys, tarfile
root = pathlib.Path(sys.argv[1]) / 'source'
root.mkdir()
with tarfile.open(root.parent / 'source.tar.gz') as archive:
    for member in archive.getmembers():
        target = (root / member.name).resolve()
        if root.resolve() not in target.parents or not (member.isfile() or member.isdir()):
            raise SystemExit('源码归档包含不支持的路径或文件类型')
    archive.extractall(root)
PY
sources=("$download_dir"/source/*)
[[ ${#sources[@]} == 1 && -f ${sources[0]}/deploy/setup.py ]] || { echo '安装向导缺失' >&2; exit 1; }
python3 "${sources[0]}/deploy/setup.py" "${args[@]}" --source "${sources[0]}" --revision "$revision"
