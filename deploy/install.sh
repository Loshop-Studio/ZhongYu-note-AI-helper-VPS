#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo '请用 sudo bash deploy/install.sh 执行。' >&2
  exit 1
fi
if ! command -v apt-get >/dev/null || ! command -v systemctl >/dev/null; then
  echo '安装器面向带 systemd 的 Debian/Ubuntu；其他系统请使用 Docker。' >&2
  exit 1
fi
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
target_dir=/opt/zhongyu-ai
data_dir=/var/lib/zhongyu-ai
if [[ "${source_dir}" == "${target_dir}" ]]; then
  echo '请从其他目录的源码或安装包执行安装器，避免覆盖安装源。' >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv fonts-noto-cjk fonts-dejavu-core tzdata ca-certificates
getent group zhongyu-ai >/dev/null || groupadd --system zhongyu-ai
id zhongyu-ai >/dev/null 2>&1 || useradd --system --gid zhongyu-ai --home-dir "${data_dir}" --shell /usr/sbin/nologin zhongyu-ai

# Never replace source files while an old worker may still be running.
if systemctl is-active --quiet zhongyu-ai.service; then
  systemctl stop zhongyu-ai.service
fi
if systemctl is-active --quiet zhongyu-admin.service; then
  systemctl stop zhongyu-admin.service
fi
install -d -m 755 "${target_dir}/app/vps" "${target_dir}/ZhongYuToolBox_Rev/public/example"
install -d -m 700 -o zhongyu-ai -g zhongyu-ai "${data_dir}"
install -m 644 "${source_dir}/requirements-vps.txt" "${target_dir}/requirements-vps.txt"
for module in ai_worker.py admin_server.py zy_client.py zy_upload.py; do
  install -m 644 "${source_dir}/app/${module}" "${target_dir}/app/${module}"
done
install -m 644 "${source_dir}"/app/vps/*.py "${target_dir}/app/vps/"
install -d -m 755 "${target_dir}/app/admin_static"
install -m 644 "${source_dir}"/app/admin_static/* "${target_dir}/app/admin_static/"
cp -R -- "${source_dir}/ZhongYuToolBox_Rev/public/example/." "${target_dir}/ZhongYuToolBox_Rev/public/example/"
python3 -m venv "${target_dir}/.venv"
"${target_dir}/.venv/bin/pip" install -r "${target_dir}/requirements-vps.txt"
install -m 644 "${source_dir}/deploy/zhongyu-ai.service" /etc/systemd/system/zhongyu-ai.service
install -m 644 "${source_dir}/deploy/zhongyu-admin.service" /etc/systemd/system/zhongyu-admin.service
systemctl daemon-reload

echo '安装完成。不会自动联网、启用或启动服务。升级前后都保留 /var/lib/zhongyu-ai。'
echo '首次配置：'
echo 'sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --configure'
echo '离线检查：'
echo 'sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --check'
echo '确认配置后启动：sudo systemctl enable --now zhongyu-ai'
