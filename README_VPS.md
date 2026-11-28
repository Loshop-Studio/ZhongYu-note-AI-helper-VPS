# 中育云笔记 AI 助手 · Linux VPS 版

入口：`app/ai_worker.py`。运行时只加载 `app/vps/`、`zy_client.py` 和 `zy_upload.py`；不加载原版 `control_bot.py`、托盘、tkinter、鼠标或屏幕操作模块。原 Windows 代码保留用于对照，但不会被安装器和 Docker 镜像打包进运行目录。

## 功能

- 在专用云笔记文件夹中读取笔记标题，调用 DeepSeek 回答。
- 读取笔记的图片素材，交给支持视觉的模型，默认最多 3 张。
- `/搜索 问题` 调用搜索接口，再根据检索材料生成回答并附来源。
- 中文回答按像素宽度折行，固定可读字号，长回复以“AI回复-问题名称”为标题，在同一本云笔记内自动分页。
- SQLite 持久化去重和发送队列；上传失败后继续发送已保存的回答。
- 问答历史长期保存在 SQLite；独立会话可跨天继续，默认只把当前会话最近 8 轮、最多 12,000 字符传给模型。
- 支持中文历史检索、全文查看、Markdown/JSON 导出，以及每日数据库备份。
- 独立的中文管理后台：运行状态、暂停/恢复、配置、同账号密码/模型密钥更新、会话管理、历史搜索和文件下载。
- 默认每日最多 200 次搜索/生成 API 请求尝试；失败的请求尝试也占本地限额。它是请求数上限，不是金额预算。余额查询不计入。
- 不执行系统命令，不截图，不控制 WorkBuddy，不提供桌面 agent。

对话输入是**笔记标题和附图**，不是笔记正文的全部手写内容。`screenshot.png` 可能是上游占位图，因此跳过；请直接插入题目照片。图片 URL 由 DeepSeek 服务读取，必须能被外部访问。文字长文可拆成多条提问。

## 环境

推荐 Debian 12/13 或 Ubuntu 24.04、Python 3.11+。单账号从 1 核 1 GB 起，图片和长回复建议 2 GB。无需 GPU、域名或入站业务端口；需要能直接访问中育 API、DeepSeek API、笔记 OSS 对象存储。本版本沿用上游直连行为，不使用 HTTP_PROXY 等环境代理。

时间默认 `Asia/Shanghai`。中育协议密钥与本地日期相关，应与服务器日期时区一致。

## Debian / Ubuntu 安装

在已解压的部署包或本仓库目录执行：

```bash
sudo bash deploy/install.sh
```

安装器创建专用 `zhongyu-ai` 用户，安装到 `/opt/zhongyu-ai`，数据目录为 `/var/lib/zhongyu-ai`。不自动启用或启动服务。升级时会先停止旧服务并保留数据；验证后手动启动。

在**服务器终端**配置，中育密码和 DeepSeek 密钥输入时不回显：

`--configure` 是程序参数，不能单独执行。首次配置可直接复制下面这一整行：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --configure
```

中育服务器地址应填写学校的 **API 地址**，不是云笔记网站地址；例如 `*.school.zykj.org` 与 `*.api.zykj.org` 用途不同。地址和 HTTP/HTTPS 协议应以学校服务发现结果为准，不能仅凭网站域名猜测。

配置完成后检查并启动：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python \
  /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --check

sudo systemctl enable --now zhongyu-ai
sudo journalctl -u zhongyu-ai -n 50 --no-pager
```

`--check` 是离线检查：仅验证配置格式、凭据是否存在、字体和模板，不代表账号鉴权成功。服务启动后才会实际登录、读笔记、调用模型和上传。

首次启动会查找或创建根目录下的 **AI助手** 子文件夹。默认首次扫描仅登记已有笔记，不回答旧问题；看到日志 `initial_snapshot ... folder_ready=true` 后再创建新笔记并移动到该文件夹。新笔记若留在根目录，程序不会处理。若你确实想处理第一次扫描到的旧问题，启动前把 `ignore_existing_on_first_run` 改为 `false`。

配置中可用 `control_dir` 指定文件夹 ID，或用 `work_dir` 指定父目录、`control_subdir` 指定文件夹名。不允许 `control_dir="0"`，找不到子文件夹也不会退回扫描根目录。解析成功后把文件夹 ID 保存到配置；以后改名不会丢失关联。换文件夹时需清空旧 `control_dir`。

如果旧版自动创建的目录在平板上不可见，升级后在 `ai_config.json` 中清空 `control_dir`，把 `control_subdir` 改为同一父目录下未用过的名字，例如 `AI助手新版`，并启用 `create_folder`。只清空 ID 会按旧名重新选中原目录。下一轮会创建新目录。换目录后，旧队列仍归旧目录，旧回复需在新目录重新提问才能生成可见副本。

## Docker Compose

```bash
docker compose build
docker compose run --rm ai --configure
docker compose run --rm ai --check
docker compose up -d
docker compose logs --tail 50 ai
```

使用非 root 用户运行，只有 `/data` 数据卷和 `/tmp` 可写，不发布端口。命名卷保存凭据、配置、SQLite 和 token 缓存。不要执行 `docker compose down -v`，这会删除数据卷。

不要同时启动 systemd 版和 Docker 版来处理同一个云笔记账号/文件夹；各自的数据目录和锁无法协调不同部署。

## 网页管理后台

后台入口为 `app/admin_server.py`，独立服务名 `zhongyu-admin`，默认端口 8080，直接使用现有数据目录。不会迁移到其他网站托管平台，也不会将历史复制给第三方。

页面包含：

- 总览：运行心跳、最近扫描、任务数量、当前模型、会话、近 14 天请求数量；可暂停/恢复处理、通知服务立即检查。
- 历史记录：中文搜索、分页、按会话筛选、完整问答与来源、复制回答。
- 会话管理：新建、重命名、切换、清空模型上下文、导出。清空上下文不会删除历史。
- 助手设置：模型、输出上限、思考强度、搜索开关、系统提示、上下文、请求限额、轮询、任务和文件夹等配置。
- 账号与密钥：更新同一中育账号的密码及 DeepSeek 密钥；已存密码/密钥不回显。账号与学校地址与历史库绑定，不在后台直接换成其他账号。
- 备份与导出：创建一致性备份、下载 SQLite、Markdown、JSON 文件。下载必须登录。

先配置实际 HTTPS 入口。在 InstaBox 可给 8080 端口发布 HTTPS 地址；此端口显示登录页，数据接口另有后台鉴权。普通 VPS 使用 HTTPS 反向代理，并限制源站端口访问。将真实地址写入 `/etc/zhongyu-ai-admin.env`：

```text
ADMIN_PUBLIC_ORIGIN=https://你的后台域名
```

InstaBox 端口代理从本机回环地址转发请求，并通过转发头携带原始域名。在该部署中，还需在同一环境文件设置 `ADMIN_TRUSTED_PROXY=127.0.0.1`。其他 VPS 只填写实际可信代理的地址，不使用通配符；未配置时不信任转发头。

地址只能包含协议和主机（可含端口），不能带路径。后台严格校验 Host、Origin；不要把中育学校网址填到这里。安装后生成首次激活链接并启动：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/admin_server.py --origin https://你的后台域名 --setup-link
sudo systemctl enable --now zhongyu-admin
```

首次链接有效期 24 小时，只能使用一次。打开后自行设置至少 12 个字符的管理员密码；链接中的令牌位于 URL fragment，页面读取后立即从地址栏移除，不放在 HTTP 查询参数或访问日志中。管理员密码与中育密码独立。后续使用普通后台网址和管理员密码登录。

密码使用带随机盐的 PBKDF2-SHA256（600,000 次迭代）保存。会话最长 8 小时，Cookie 使用 HttpOnly、SameSite=Strict，HTTPS 下启用 Secure；修改密码会注销其他会话。写操作校验 Origin 与 CSRF，登录失败次数持久化限流。操作记录只记动作名称，不记录密码、密钥或问答正文。

忘记密码可在服务器终端重新生成激活链接；该命令会注销现有会话，新链接激活后替换密码：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/admin_server.py --origin https://你的后台域名 --reset-access
```

更新密钥时若当前有任务正在处理，后台会提示稍后重试。可先暂停处理，待当前任务结束后保存；更新完成再恢复。更换模型服务地址必须同时输入新密钥，避免把已有密钥自动发送到新地址。后台配置带版本校验，冲突时刷新后重新保存。

暂停不会关闭服务或删除任务，当前任务会先完成；暂停后不会调用中育或模型接口，备份仍在服务运行时检查。配置和“立即检查”操作通常会在空闲等待阶段的约 2 秒内唤醒 worker，正在进行的请求仍受原超时限制。后台不提供任意系统命令、远程终端或在线覆盖恢复数据库。

本地开发可用 `http://127.0.0.1:8080`，远程绑定要求 HTTPS 入口。Docker 镜像也包含后台入口；额外运行后台容器时应覆盖 entrypoint 为 `python app/admin_server.py`，挂载同一数据卷，并通过 HTTPS 代理提供访问。

`admin.sqlite3` 保存后台密码哈希、会话和操作记录，**不会**进入问答数据库备份；完整迁移仍需备份整个私有数据目录。后台页面使用本地静态资源，不加载外部字体、统计或脚本。

## 每日使用次数与提示词

每日使用上限默认 6 条笔记，可在管理台“助手设置 → 记忆与处理节奏”中自定义为 1～10000 条，对应配置字段为 `daily_use_limit`，含普通提问、图片题、搜索和指令。一次任务的自动重试、多个分页共用一次额度，失败任务也占用额度。达到所设上限后静默跳过，不发送超限提示；已跳过的消息不会在次日补答。零点按配置的时区恢复，新问题重新计数，重启会保留计数。修改上限后，当日已用次数继续保留；上调后可处理新的笔记，已跳过消息保持跳过。

此限制与每日模型请求上限分别统计。一次搜索提问可能产生多个 API 请求，但只使用一次笔记额度。管理台总览显示今日使用次数，管理台查询和修改配置不占用笔记额度。此版本首次升级时从新的次数表开始记录，以前版本的问答不追溯计次。

后台系统提示词保存到配置后，worker 在处理每条新任务前重读，下一条问题使用最新提示词作为模型 system 消息。保存前已经发出的模型请求和已经生成的回答保留原内容。

## 云笔记指令

| 标题 | 用途 |
| --- | --- |
| 普通问题 | 文字问答，含图片时一起理解 |
| `/搜索 今天有什么相关进展` | 搜索后回答，附来源 |
| `/帮助` | 完整操作说明 |
| `/状态` | 模型、间隔、上限及任务统计 |
| `/余额` 或 `/DeepSeek余额` | 账户余额 |
| `/新对话 数学错题` | 创建并切换到独立会话 |
| `/会话列表` 或 `/会话列表 2` | 分页查看会话编号、名称和问答数量 |
| `/切换会话 12` | 恢复指定会话，后续问题进入该会话 |
| `/清空记忆` | 重置当前会话的上下文起点，保留历史 |
| `/历史 二次函数` | 搜索所有会话的问题和回答；不填关键词则列出最新记录 |
| `/历史翻页 2 二次函数` | 查看检索结果第二页，每页最多 10 条 |
| `/查看历史 35` | 以图片笔记返回该记录的完整问答 |
| `/导出会话 12` | 在服务器生成 Markdown 和 JSON；省略编号则导出当前会话 |
| `/频率 3` | 本轮结束后等待 3 分钟，范围 1～60 |
| `/上限 4000` | 输出 token 上限，范围 200～8192；不是汉字数 |
| `/思考 关`、`低`、`标准`、`最高` | 思考强度；最高也不取消输出上限 |
| `/开启搜索`、`/关闭搜索` | 控制搜索指令是否启用 |

全角 `／` 也可使用。普通聊天不自动搜索，需明确发送 `/搜索`。不支持的斜杠指令直接返回说明，不会交给模型执行。回复前缀 `AI回复` 被跳过，防止机器人回复自己。

## 配置与状态

首次运行 `--configure` 会生成 `ai_config.json`，完整默认值也在 `app/vps/settings.py`。文件每轮重读，修改无需重启（等待当前请求结束）。无效 JSON 或字段会停止该轮，不会静默恢复默认值。常用字段：

```json
{
  "control_dir": "",
  "control_subdir": "AI助手",
  "work_dir": "0",
  "timezone": "Asia/Shanghai",
  "poll_interval_seconds": 60,
  "ignore_existing_on_first_run": true,
  "max_jobs_per_poll": 5,
  "max_ai_requests_per_day": 200,
  "daily_use_limit": 6,
  "max_tokens": 4000,
  "thinking": "off",
  "model": "deepseek-flash",
  "deepseek_base_url": "https://api.deepseek.com",
  "web_search": true
}
```

`deepseek_base_url` 是主机根地址，不要加 `/v1`。默认模型支持图片。若自行换模型或服务地址，需自行确认视觉、thinking 和搜索接口兼容。

数据目录可用 `--data-dir` 或 `ZY_DATA_DIR` 指定。密钥从 `DEEPSEEK_API_KEY` 环境变量或数据目录内 `deepseek_key.txt` 读取；systemd 默认采用文件。

| 文件 | 内容 |
| --- | --- |
| `zy_credentials.json` | `apiBase`、`userName`、`password` |
| `deepseek_key.txt` | DeepSeek API 密钥 |
| `ai_config.json` | 后台和模型设置 |
| `worker.sqlite3`、`-wal`、`-shm` | 去重、请求限额、长期问答、会话、待发送页面 |
| `exports/session-*/` | 会话导出的 `conversation.md` 和 `conversation.json` |
| `backups/` | 最近 7 份日备份、4 份周备份及手动/升级前备份 |
| `token_cache.json` | 中育登录 token 缓存 |
| `worker.lock` | Linux 单实例文件锁 |
| `tmp/render-*` | 当前上传临时文件，成功或异常后清理；崩溃遗留下次启动清理 |

数据目录与同一个账号/服务器绑定，换账号应创建新目录。不同会话的模型上下文隔离；当前会话选择对本账号共享，不是多用户服务。

## 长期历史与迁移

历史记录不按天清理，也不受 20 轮限制。每轮记录提问、回答、时间、所属会话、模型、源笔记关联、当前图片链接、搜索来源和模型返回的用量。失败任务保留提问与失败说明，但不加入模型上下文；管理指令不计入问答历史。记录的上传状态关联持久化任务队列。

`/清空记忆` 仅改变当前会话的上下文起点，不删除历史。跨天不再自动清空。延迟重试仍绑定原来的会话和上下文起点，避免切换会话或清空记忆后串入旧任务。生成的答案与待发送页面在同一数据库事务中保存。

历史保存原始回答文本，不只保存渲染图片；图片题目前仅保存原图片链接和源笔记关联，**不归档图片文件，不自动把历史图片重新发送给模型**。链接可能失效，追问需要原图时应再次附图。原图归档、自动摘要和语义向量检索不在这一版范围内。

首次启动新版时自动备份旧数据库并迁移尚存的历史到“旧版导入”会话。旧记录只有日期精度，没有可信的模型/笔记映射，不补造这些信息。迁移可重复启动，记录不会重复导入；原 `history` 表保留用于回滚，但新版不再读写它。此前已清理的旧问答无法从数据库恢复，云笔记中的旧回复不会被自动重新识别。

中文检索默认使用 SQLite FTS5 trigram 索引。少于 3 个字符的查询使用字面子串检索；不支持 trigram 的旧 SQLite 也会退回子串检索。查询内容按普通文字处理，不执行 FTS 表达式。

以下终端操作可以在服务运行中执行，不需要模型密钥，也不会调用模型：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --list-sessions
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --search-history '二次函数'
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --show-history 35
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --export-session 12
```

导出从一致性快照生成，包含该会话所有记录，不受上下文长度限制。云笔记只返回导出位置；文件位于私有服务目录，需要通过有 sudo 权限的服务器终端取出。例如将下例中的实际导出目录替换后执行，再从个人目录下载：

```bash
umask 077
sudo cat /var/lib/zhongyu-ai/exports/session-12-实际导出编号/conversation.json > ~/conversation.json
sudo cat /var/lib/zhongyu-ai/exports/session-12-实际导出编号/conversation.md > ~/conversation.md
```

导出文件与数据库包含个人对话；不包含配置文件中的账号密码或 API 密钥。历史、导出和手动备份不自动删除，应留意磁盘容量。

## 数据库备份

服务在每轮处理后检查备份，当天第一次检查时生成日备份，每周第一次检查时生成周备份，按配置时区划分日期。仅服务运行时执行；机器暂停期间不产生备份，恢复后补当天的备份，不伪造停机日期的快照。

备份使用 SQLite 在线备份接口，校验完整性和外键，再以单文件原子发布。保留最近 7 份日备份和 4 份周备份；升级前备份 `pre-history-v2.sqlite3` 和手动备份不自动清理。日/周备份是该周期首次检查时的快照，若要保存最新内容，执行：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --backup
```

自动备份包含历史、会话、队列、去重和请求计数，不包含外部的凭据文件、导出目录或原图。同机备份能应对数据库误操作，不能应对整机/磁盘丢失；需要时将备份复制到异地保存，本次不自动上传个人历史到第三方。

恢复数据库应先停止服务、保存当前完整数据目录，校验备份，再在服务停止时替换数据库并处理旧 WAL/SHM 文件；最后以服务用户启动。备份之后产生的记录无法从该备份恢复；恢复较旧的任务状态还可能重做其后处理过的云笔记，需先核对云端与去重状态。测试包含把备份恢复到独立目录、校验历史和去重记录，不对线上数据库做破坏性恢复演练。

## 故障恢复与保证边界

- 任务按文件夹、笔记 ID、更新时间、标题构造指纹，永久保留精简去重记录，不再限制 300 条。图片更新依赖中育返回的笔记 `updateTime`；只改图片却不更新这个字段时，请同时改标题。
- AI 回答和分页先事务落盘，之后上传。生成成功并落盘后，重启或上传失败不会再次调用模型。
- 如果进程在模型返回后、落盘前崩溃，该生成请求仍可能重做。外部 API 没有跨系统事务，不能承诺所有情形严格只调用一次。
- 每条回复使用稳定的云端文件 ID。上传超时后，助手按 ID 回读笔记、页面资源和发布版本，再确认发送完成。同名问题可以分别收到回答。
- 每轮优先补发积压页面（最多 10 页），失败时暂停生成更多回答，避免持续花模型费用。未发送页面不会因重启丢失。
- 模型/网络失败有退避和尝试上限；确定的 400/401/403 等错误直接生成失败说明。每日请求限额耗尽时保留任务到次日。
- 文件锁保护同一数据目录。不要复制数据后在两个机器上同时运行。
- 日志只输出任务短 ID、阶段和错误码，不打印账号、密钥、用户问题、图片 URL 或模型回答。journal/Compose 管理日志轮转。

看状态：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/.venv/bin/python \
  /opt/zhongyu-ai/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --status
sudo systemctl status zhongyu-ai --no-pager
```

备份前先停止服务，再完整备份数据目录（含凭据，妥善保存），然后启动；不要只复制一个正在写入的 SQLite 主文件。

## InstaBox 部署说明

InstaBox 是可暂停的云机器。2026-11-15 对目标账号的只读检查显示为 Free，机器 `lynn` 为 4 vCPU / 8 GiB / 20 GiB，空闲暂停 1800 秒，当前 `maxRunMinutes=120`。机器暂停后，内部 systemd 服务无法继续轮询；中育里的新笔记也不会主动唤醒它。

这套配置可以安装、测试和在机器运行时使用，但不等于 24×7 服务。要持续在线，需要支持关闭空闲暂停和运行上限的方案，或迁移到常开 VPS。此次安装不修改套餐、不购买额度、不设置保活或规避平台限制。

官方说明：
- https://instabox.sh/docs/machines/auto-pause
- https://instabox.sh/docs/account/limits

## 验证

Linux 上运行离线测试，不需要真实账号或密钥：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-vps.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python app/ai_worker.py --render-demo render-demo
```

测试覆盖历史长期保留、跨天上下文、会话隔离、重试绑定、清空记忆边界、旧数据迁移、中文检索、导出、备份保留和恢复，以及任务去重、持久化请求限额、进程锁、上传失败/响应丢失、分页续传、图文和搜索请求、命令过滤、动态配置、中文渲染。真实账号登录、图片 URL 可达性、中育回传在填写服务器凭据后单独验收。

部署前验收步骤：启动并等待首次扫描；在 AI助手 文件夹新建文字提问、带题目照片的提问、`/搜索` 三条笔记；确认收到回答及分页；重启服务后确认旧问题不重复处理。
