# 中育云笔记 AI 助手 · Linux VPS 版

个人 VPS 的首页就是原版管理台。已有用户用原管理员密码登录，直接查看原来的设置、会话和历史。首次安装使用安装器给出的一次性链接设置管理密码。每台 VPS 运行一个中育账号。

在「设置」的连接表单中填写中育账号、学校 API 地址和模型配置，点击「保存并同步到我的中育账号」。配置先在 VPS 生效，学生中心验证中育账密后保存加密的模型密钥。在教室一体机用同一中育账号登录即可载入。同步结果显示在连接表单下方，遇到网络故障仍可继续使用本机已保存的配置。[Windows 一体机使用说明](README.md#教室一体机)

入口：`app/ai_worker.py`。运行时只加载 `app/vps/`、`zy_client.py` 和 `zy_upload.py`；不加载原版 `control_bot.py`、托盘、tkinter、鼠标或屏幕操作模块。原 Windows 代码保留用于对照，但不会被安装器和 Docker 镜像打包进运行目录。

## 功能

- 每本笔记对应一个独立会话，在助手目录中直接新建笔记。每张新的问题页触发一轮回答。
- 新页预览交给视觉模型。回答以可编辑的图片页追加到原笔记，长回答自动分页。
- 键入问题默认尝试联网搜索，详见[平板使用指南](README.md#在平板上提问)。
- SQLite 持久化去重和发送队列；上传失败后继续发送已保存的回答。
- 问答历史长期保存在 SQLite；独立会话可跨天继续，默认只把当前会话最近 8 轮、最多 12,000 字符传给模型。
- 支持中文历史检索、全文查看、Markdown/JSON 导出，以及每日数据库备份。
- 独立的中文管理后台：运行状态、暂停/恢复、配置、同账号密码/模型密钥更新、会话管理、历史搜索和文件下载。
- 默认每日最多 200 次搜索/生成 API 请求尝试；失败的请求尝试也占本地限额。它是请求数上限，不是金额预算。余额查询不计入。
- 平板指令不执行系统命令，不截图，不控制 WorkBuddy，不提供桌面 agent。

按笔记对话需要开启页面识别。助手仅读取单个问题页的预览，跳过已知空白预览和助手回复页。使用 URL 传图时模型需能访问图片。使用内嵌图片的厂商时，服务器需要能通过 HTTPS 读取阿里云 OSS 页面。

## 环境

推荐 Debian 12/13 或 Ubuntu 24.04、Python 3.11+。单账号从 1 核 1 GB 起，图片和长回复建议 2 GB。无需 GPU、域名或入站业务端口；需要能直接访问中育 API、模型 API、笔记 OSS 对象存储。本版本沿用上游直连行为，不使用 HTTP_PROXY 等环境代理。

时间默认 `Asia/Shanghai`。中育协议密钥与本地日期相关，应与服务器日期时区一致。

## 一键安装与升级

需要运行 systemd 的 Linux、Python 3.9+（仅供安装向导使用）、curl、tar 和 CA 证书。Debian 12/13、Ubuntu 22.04/24.04 可使用。运行环境由安装器单独安装 Python 3.12，原系统 Python 保留供其他程序使用。root 模式在缺少基础命令时使用 apt 自动补齐；普通用户缺少这些基础工具时，先请管理员安装 `python3 curl tar ca-certificates`。

用实际部署账号执行：

```bash
curl -fsSL https://raw.githubusercontent.com/nickfox395/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash
```

安装器会解析 GitHub 分支对应的提交哈希，再下载该提交的源码，屏幕上会显示版本。源码与运行环境准备在独立版本目录；同一安装目录由文件锁保护。

首次安装只询问管理台入口与端口。用一次性链接设置管理员密码后，在管理台填写学校 API、账号、密码、模型服务地址和密钥。保存前助手等待配置。

| 模式 | 程序入口 | 数据目录 | 服务管理 |
| --- | --- | --- | --- |
| 普通用户 | `~/.local/opt/zhongyu-ai/current` | `~/.local/share/zhongyu-ai` | `systemctl --user` |
| root / system | `/opt/zhongyu-ai/current` | `/var/lib/zhongyu-ai` | `sudo systemctl` |

普通用户模式会检查并启用 linger，使退出 SSH 后服务仍继续运行。部分主机需要一次 sudo 授权；没有权限时，向导会给出需要管理员执行的 `loginctl enable-linger 用户名` 命令。

系统级首次安装可运行：

```bash
curl -fsSL https://raw.githubusercontent.com/nickfox395/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | sudo bash -s -- --mode system
```

### 管理台入口

向导默认创建本机 HTTP 入口，端口默认 18765。安装结束会输出一次性激活链接和 SSH 转发命令。在自己的电脑保持转发连接，然后打开链接即可使用后台。该连接只用于管理台，助手在服务器持续运行。

选择“已有 HTTPS 入口”时，填写已经配置好的公网 HTTPS 地址，并设置对应的监听地址、端口和可信代理 IP。域名、证书与反向代理需在服务器现有 Web 服务中配置好。向导会保存管理台的 Host、Origin、Cookie 与代理设置。首次安装会检查端口占用。

### 现有部署升级

**用户级部署请使用原账号，不加 sudo，重新执行同一条安装命令。** 安装器识别原来的 current 链接和 systemd 服务，保留管理台访问参数、账号、密钥、密码、提示词、每日次数、历史、队列和已导出文件。旧的系统级原地部署也可由 root 使用同一向导升级。

已有完整配置且需要无交互升级时执行：

```bash
curl -fsSL https://raw.githubusercontent.com/nickfox395/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash -s -- --non-interactive
```

版本切换前停止两项服务并完整备份数据和服务文件。通过管理台登录页、匿名接口鉴权及助手首轮运行检查后，才报告成功。失败时恢复原版本、数据快照与服务启用/运行状态。原来暂停的助手保留暂停设置。首次安装失败时保留已输入配置，可以再次运行向导。

备份位于程序目录的 `backups/时间戳-随机值/`，目录权限为 700，包含凭据，应按私有备份保管。版本目录暂时保留，便于恢复，也可供配置中原有字体路径继续使用。安装失败时请先查看服务日志；旧服务文件与 `state.json` 记录在备份中。

### 指定仓库、版本或使用本地源码

使用组织仓库：

```bash
curl -fsSL https://raw.githubusercontent.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash -s -- --repo Loshop-Studio/ZhongYu-note-AI-helper-VPS
```

可加 `--ref 提交哈希或分支名` 选择安装版本。源码已经下载时，在项目根目录运行 `bash deploy/install.sh --source "$PWD"`。这也适用于源码部署压缩包。

### 首次使用

首次保存连接后，等待总览显示运行正常，再同步平板。默认提问目录为 AI助手。在其中新建笔记，在第一页提问。同步后到同一本笔记末尾看回复。详情见 [平板与管理台指南](README.md)。

配置中可用 `control_dir` 指定目录 ID，或用 `work_dir` 指定父目录、`control_subdir` 指定名字。旧目录在平板上不可见时，可在管理台选择一个未用过的新目录名并清空旧 ID；下一轮创建新目录。已有绑定的目录改名后依然按 ID 关联。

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
- 会话管理显示最新创建的笔记会话，可修改后台名称、清空模型上下文和导出。清空上下文不会删除历史。
- 助手设置：模型、输出上限、思考强度、搜索开关、系统提示、上下文、请求限额、轮询、任务和文件夹等配置。
- 账号与密钥：更新同一中育账号的密码及模型密钥；已存密码/密钥不回显。账号与学校地址与历史库绑定，不在后台直接换成其他账号。
- 备份与导出：创建一致性备份、下载 SQLite、Markdown、JSON 文件。下载必须登录。

一键安装向导已经配置入口、启用服务并输出激活链接。后续直接打开原网址，用管理员密码登录。已有部署升级会保留原访问参数。

手动部署时可通过 `app/admin_server.py` 的 `--host`、`--port`、`--origin` 设置入口，HTTPS 反向代理应将端口转发到管理台。可信代理地址用 `ADMIN_TRUSTED_PROXY` 环境变量配置，只有代理与管理台在同机时填写 `127.0.0.1`。原有服务使用 `EnvironmentFile` 时，升级会继续读取该文件。入口必须为准确的协议和主机，可含端口。

首次链接有效期 24 小时，只能使用一次。打开后自行设置至少 12 个字符的管理员密码；链接中的令牌位于 URL fragment，页面读取后立即从地址栏移除，不放在 HTTP 查询参数或访问日志中。管理员密码与中育密码独立。后续使用普通后台网址和管理员密码登录。

密码使用带随机盐的 PBKDF2-SHA256（600,000 次迭代）保存。会话最长 8 小时，Cookie 使用 HttpOnly、SameSite=Strict，HTTPS 下启用 Secure；修改密码会注销其他会话。写操作校验 Origin 与 CSRF，登录失败次数持久化限流。操作记录只记动作名称，不记录密码、密钥或问答正文。

忘记密码时可重新生成激活链接，该操作会注销现有登录会话。用户级部署在服务器上运行以下命令，`--origin` 填实际管理台入口：

```bash
~/.local/opt/zhongyu-ai/current/runtime/bin/python   ~/.local/opt/zhongyu-ai/current/app/admin_server.py   --data-dir ~/.local/share/zhongyu-ai   --origin http://127.0.0.1:18765 --reset-access
```

系统级部署使用以下命令：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/admin_server.py --origin https://你的后台域名 --reset-access
```

更新密钥时若当前有任务正在处理，后台会提示稍后重试。可先暂停处理，待当前任务结束后保存；更新完成再恢复。更换模型服务地址必须同时输入新密钥，避免把已有密钥自动发送到新地址。后台配置带版本校验，冲突时刷新后重新保存。

暂停不会关闭服务或删除任务，当前任务会先完成；暂停后不会调用中育或模型接口，备份仍在服务运行时检查。配置和“立即检查”操作通常会在空闲等待阶段的约 2 秒内唤醒 worker，正在进行的请求仍受原超时限制。后台不提供任意系统命令、远程终端或在线覆盖恢复数据库。

本地开发可用 `http://127.0.0.1:8080`，远程绑定要求 HTTPS 入口。Docker 镜像也包含后台入口；额外运行后台容器时应覆盖 entrypoint 为 `python app/admin_server.py`，挂载同一数据卷，并通过 HTTPS 代理提供访问。

`admin.sqlite3` 保存后台密码哈希、会话和操作记录，**不会**进入问答数据库备份；完整迁移仍需备份整个私有数据目录。后台页面使用本地静态资源，不加载外部字体、统计或脚本。

## 每日使用次数与提示词

分发版每日固定 10 次、北京时间零点重置、提示词固定。旧的自定义值保存在配置中，解锁后恢复。开发版可在管理台“助手设置 → 记忆与处理节奏”中自定义为 1～10000 条，对应配置字段为 `daily_use_limit`，含普通提问、图片题、搜索和指令。一次任务的自动重试、多个分页共用一次额度，失败任务也占用额度。达到所设上限后静默跳过，不发送超限提示；已跳过的消息不会在次日补答。零点按配置的时区恢复，新问题重新计数，重启会保留计数。修改上限后，当日已用次数继续保留；上调后可处理新的笔记，已跳过消息保持跳过。

此限制与每日模型请求上限分别统计。一次搜索提问可能产生多个 API 请求，但只使用一次笔记额度。管理台总览显示今日使用次数，管理台查询和修改配置不占用笔记额度。此版本首次升级时从新的次数表开始记录，以前版本的问答不追溯计次。

开发版后台系统提示词保存到配置后，worker 在处理每条新任务前重读，下一条问题使用最新提示词作为模型 system 消息。保存前已经发出的模型请求和已经生成的回答保留原内容。

## 通知与旧会话归类（v2.9.0）

运行中的助手通过设备同步接收签名通知，按账号投递。首次收到通知时会创建「系统通知」。暂停助手期间通知留在队列中。只有云端确认写入笔记和页面资源后，助手才会在下次同步时回执。投递不调用语言模型。

升级前请先完成备份。每本笔记独立对话模式下，首次扫描按助手目录记录旧会话候选列表，每轮最多移动两个。整理只更新已确认的旧文件夹的上级目录。跳过共享、停用、有积压任务、含其他资料或无法匹配已完成问答的文件夹。归类后由用户自行移回的文件夹不会再次自动收纳。

若日志出现 `legacy_group_paused`，操作已暂停，检查同名目录、云端版本和子项后再处理。不要清空历史或删除云端笔记。归档后，运行端按文件夹编号跳过旧会话，即使改名、移回助手目录或切换为文件夹模式也不会回复。请在助手目录直接新建笔记提问。

## 页面提问与标题指令

默认启用 `notebook_mode`。只扫描助手目录直属笔记。普通笔记按新页面提问，键入内容可自动搜索。页面文字、图片和手写不会触发操作指令。管理员可在助手设置中调整联网开关 `web_search`。识别和网页搜索各自可能产生服务请求。

v2.9.1 起，两种模式都支持下表中的标题指令。在默认模式下，新建笔记并把指令写在笔记名里，正文可留空，结果追加到笔记末尾。每本笔记的同一指令只处理一次，重复查询请另建笔记。标题以斜杠开头时，页面内容不会作为提问发送。已被旧版处理过的同名笔记请重新新建。

| 标题 | 用途 |
| --- | --- |
| `/搜索 今天有什么相关进展` | 搜索后回答，附来源 |
| `/帮助` | 完整操作说明 |
| `/状态` | 模型、间隔、上限及任务统计 |
| `/余额` 或 `/DeepSeek余额` | 账户余额 |
| `/会话列表` 或 `/会话列表 2` | 分页查看会话编号、名称和问答数量 |
| `/清空记忆` | 重置当前会话的上下文起点，保留历史 |
| `/历史 二次函数` | 搜索所有会话的问题和回答；不填关键词则列出最新记录 |
| `/历史翻页 2 二次函数` | 查看检索结果第二页，每页最多 10 条 |
| `/查看历史 35` | 以图片笔记返回该记录的完整问答 |
| `/导出会话 12` | 在服务器生成 Markdown 和 JSON；省略编号则导出当前会话 |
| `/频率 3` | 设定 3 分钟的检查间隔，范围 1～60 |
| `/上限 4000` | 输出 token 上限，范围 200～8192；不是汉字数 |
| `/思考 关`、`低`、`标准`、`最高` | 思考强度；最高也不取消输出上限 |
| `/开启搜索`、`/关闭搜索` | 控制搜索指令是否启用 |

全角 `／` 也可使用。旧版文件夹模式下的普通标题提问需明确发送 `/搜索` 才会联网。不支持的斜杠指令直接返回说明，不会交给模型执行。回复前缀 `AI回复` 被跳过，防止机器人回复自己。

## 配置与状态

首次运行 `--configure` 会生成 `ai_config.json`，完整默认值也在 `app/vps/settings.py`。文件每轮重读，修改无需重启（等待当前请求结束）。无效 JSON 或字段会停止该轮，不会静默恢复默认值。常用字段：

```json
{
  "control_dir": "",
  "control_subdir": "AI助手",
  "work_dir": "0",
  "timezone": "Asia/Shanghai",
  "poll_interval_seconds": 15,
  "ignore_existing_on_first_run": true,
  "max_jobs_per_poll": 5,
  "max_ai_requests_per_day": 200,
  "daily_use_limit": 10,
  "max_tokens": 4000,
  "thinking": "off",
  "model": "deepseek-flash",
  "deepseek_base_url": "https://api.deepseek.com",
  "notebook_mode": true,
  "web_search": true
}
```

`deepseek_base_url` 是主机根地址，不要加 `/v1`。默认模型支持图片。若自行换模型或服务地址，需自行确认视觉、thinking 和搜索接口兼容。

数据目录可用 `--data-dir` 或 `ZY_DATA_DIR` 指定。密钥从 `DEEPSEEK_API_KEY` 环境变量或数据目录内 `deepseek_key.txt` 读取；systemd 默认采用文件。

| 文件 | 内容 |
| --- | --- |
| `zy_credentials.json` | `apiBase`、`userName`、`password` |
| `deepseek_key.txt` | 所选模型服务密钥 |
| `ai_config.json` | 后台和模型设置 |
| `worker.sqlite3`、`-wal`、`-shm` | 去重、请求限额、长期问答、会话、待发送页面 |
| `exports/session-*/` | 会话导出的 `conversation.md` 和 `conversation.json` |
| `backups/` | 最近 7 份日备份、4 份周备份及手动/升级前备份 |
| `token_cache.json` | 中育登录 token 缓存 |
| `worker.lock` | Linux 单实例文件锁 |
| `tmp/render-*` | 当前上传临时文件，成功或异常后清理；崩溃遗留下次启动清理 |

数据目录与同一个账号/服务器绑定，换账号应创建新目录。不同会话的模型上下文隔离；当前会话选择对本账号共享，不是多用户服务。

## 长期历史与迁移

在管理台确认删除会话后，后台移除该会话问答、搜索记录、待发送内容和模型记忆，保留额度及去重记录。停用对应的笔记，旧版模式下停用该会话文件夹。平板笔记、已有备份和导出不会被删除。助手处理任务期间如提示忙碌，请稍后重试。

历史记录不按天清理，也不受 20 轮限制。每轮记录提问、回答、时间、所属会话、模型、源笔记关联、当前图片链接、搜索来源和模型返回的用量。失败任务保留提问与失败说明，但不加入模型上下文；管理指令不计入问答历史。记录的上传状态关联持久化任务队列。

在后台清空记忆仅改变对应会话的上下文起点，不删除历史。跨天不再自动清空。延迟重试仍绑定原来的会话和上下文起点，避免切换会话或清空记忆后串入旧任务。生成的答案与待发送页面在同一数据库事务中保存。

历史保存原始回答文本，不只保存渲染图片；图片题目前仅保存原图片链接和源笔记关联，**不归档图片文件，不自动把历史图片重新发送给模型**。链接可能失效，追问需要原图时应再次附图。原图归档、自动摘要和语义向量检索不在这一版范围内。

首次启动新版时自动备份旧数据库并迁移尚存的历史到“旧版导入”会话。旧记录只有日期精度，没有可信的模型/笔记映射，不补造这些信息。迁移可重复启动，记录不会重复导入；原 `history` 表保留用于回滚，但新版不再读写它。此前已清理的旧问答无法从数据库恢复，云笔记中的旧回复不会被自动重新识别。

中文检索默认使用 SQLite FTS5 trigram 索引。少于 3 个字符的查询使用字面子串检索；不支持 trigram 的旧 SQLite 也会退回子串检索。查询内容按普通文字处理，不执行 FTS 表达式。

以下终端操作可以在服务运行中执行，不需要模型密钥，也不会调用模型：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --list-sessions
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --search-history '二次函数'
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --show-history 35
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --export-session 12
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
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --backup
```

自动备份包含历史、会话、队列、去重和请求计数，不包含外部的凭据文件、导出目录或原图。同机备份能应对数据库误操作，不能应对整机/磁盘丢失；需要时将备份复制到异地保存，本次不自动上传个人历史到第三方。

恢复数据库应先停止服务、保存当前完整数据目录，校验备份，再在服务停止时替换数据库并处理旧 WAL/SHM 文件；最后以服务用户启动。备份之后产生的记录无法从该备份恢复；恢复较旧的任务状态还可能重做其后处理过的云笔记，需先核对云端与去重状态。测试包含把备份恢复到独立目录、校验历史和去重记录，不对线上数据库做破坏性恢复演练。

## 故障恢复与保证边界

- 按笔记 ID 和页面标识去重。改名、修改旧页、调整页序都不会重复触发。请在新页追问。
- AI 回答和分页先事务落盘，之后上传。生成成功并落盘后，重启或上传失败不会再次调用模型。
- 如果进程在模型返回后、落盘前崩溃，该生成请求仍可能重做。外部 API 没有跨系统事务，不能承诺所有情形严格只调用一次。
- 每个回复页使用稳定标记。追加前复核笔记位置和页面清单，追加后核对预览、编辑资源及版本。上传回执丢失时先查已有回复页。
- 每轮优先补发积压页面（最多 10 页），失败时暂停生成更多回答，避免持续花模型费用。未发送页面不会因重启丢失。
- 模型/网络失败有退避和尝试上限；确定的 400/401/403 等错误直接生成失败说明。每日请求限额耗尽时保留任务到次日。
- 文件锁保护同一数据目录。不要复制数据后在两个机器上同时运行。
- 日志只输出任务短 ID、阶段和错误码，不打印账号、密钥、用户问题、图片 URL 或模型回答。journal/Compose 管理日志轮转。

看状态：

```bash
sudo -u zhongyu-ai /opt/zhongyu-ai/current/runtime/bin/python \
  /opt/zhongyu-ai/current/app/ai_worker.py --data-dir /var/lib/zhongyu-ai --status
sudo systemctl status zhongyu-ai --no-pager
```

备份前先停止服务，再完整备份数据目录（含凭据，妥善保存），然后启动；不要只复制一个正在写入的 SQLite 主文件。

## 验证

Linux 上运行离线测试，不需要真实账号或密钥：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-vps.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python app/ai_worker.py --render-demo render-demo
```

测试覆盖历史长期保留、跨天上下文、会话隔离、重试绑定、清空记忆边界、旧数据迁移、中文检索、导出、备份保留和恢复，以及任务去重、持久化请求限额、进程锁、上传失败/响应丢失、分页续传、图文和搜索请求、命令过滤、动态配置、中文渲染。真实账号登录、图片 URL 可达性、中育回传在填写服务器凭据后单独验收。

部署前验收步骤：启动并等待首次扫描；在 AI助手 中新建笔记，在不同页面分别打字提问、插入图片和结合上文追问；确认收到回答及分页；重启服务后确认旧问题不重复处理。

## 在线升级与离线授权

用户级服务首次升级到 v2 后，管理台可以检查个人仓库的主分支。确认后会固定本次提交，通过独立的 systemd 用户任务运行安装器。升级完成后刷新并再次检查版本。故障可查询 `journalctl --user -u zhongyu-online-upgrade`。系统级部署继续使用 root 安装命令。容器需重建镜像，保留原数据卷。

分发者在持有签发密钥的本机用项目运行环境执行 `python app/vps/edition.py 申请码`，将输出的解锁码私下交给申请人。程序仅内置公钥。私钥需离线备份，不能上传仓库。复制含授权文件的整个数据目录也会复制授权。

函数作图使用 plot 代码块，内容为 JSON，例如 `{"functions":["x^2","2*x"],"x":[-3,3]}`。可用 y 字段指定纵轴范围。助手只解释允许的数学表达式，不执行模型代码。流程图使用 flow 代码块，每行一个节点。支持范围和图片设置见 [使用指南](README.md)。
