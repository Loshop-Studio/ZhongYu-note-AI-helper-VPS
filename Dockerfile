FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai ZY_DATA_DIR=/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fonts-dejavu-core tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 zhongyu \
    && useradd --uid 10001 --gid zhongyu --no-create-home zhongyu \
    && mkdir /data && chown zhongyu:zhongyu /data

WORKDIR /app
COPY requirements-vps.txt ./
RUN pip install --no-cache-dir -r requirements-vps.txt
# Deliberately exclude all Windows remote-control modules from the runtime image.
COPY app/ai_worker.py app/admin_server.py app/zy_client.py app/zy_upload.py ./app/
COPY app/vps ./app/vps/
COPY app/admin_static ./app/admin_static/
COPY ZhongYuToolBox_Rev/public/example ./ZhongYuToolBox_Rev/public/example/

USER 10001:10001
VOLUME ["/data"]
ENTRYPOINT ["python", "app/ai_worker.py"]
