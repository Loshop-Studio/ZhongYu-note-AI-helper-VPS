# 中育云笔记 AI 助手

在平板原有的中育云笔记里提问，回答会写回同一文件夹。程序可运行在 Linux VPS 或常开的 Windows 电脑上。它直接调用中育云笔记 API，写入平板原生的多页笔记，使用仓库内的 Toolbox 文件模板。平板无需安装插件。

[安装](#选择安装方式) · [首次连接](#首次连接) · [厂商与模型](#厂商与模型) · [平板提问](#在平板上提问) · [升级和排查](#升级和排查)

## 回复长什么样

| 同图比较两条函数 | 分式、积分和知识点流程图 |
| :---: | :---: |
| [![紫色抛物线和橙色直线的同图比较](docs/images/functions.png)](docs/images/functions.png) | [![中育笔记页面内的公式与三步流程图](docs/images/formulas.png)](docs/images/formulas.png) |

左图来自模型返回的绘图数据，右图是排版样张。点图可放大。曲线、公式和流程图都在运行助手的机器上绘制。

## 选择安装方式

### Windows 64 位

从 [个人仓库 Releases](https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS/releases/latest) 或 [Loshop Studio Releases](https://github.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/releases/latest) 下载 `ZhongYuAI-Setup-x64.exe`。运行安装程序，可勾选登录后自动启动。首次启动会打开管理台激活页。也可解压便携包，运行 `ZhongYuAI.exe`。

- 无需 Docker 或 Python。保持电脑通电、联网，登录 Windows 后将程序窗口最小化。关闭窗口、注销、关机或强制休眠会停止服务。
- 本机管理台为 [127.0.0.1:18765](http://127.0.0.1:18765)。数据在 `%USERPROFILE%\.zhongyu-ai`。忘记密码时，在程序目录运行 `.\ZhongYuAI.exe --reset-access`。
- 便携版可用 `autostart.ps1` 创建登录启动及失败重试任务。移除时运行 `.\autostart.ps1 -Remove`。已有登录启动项时不要重复配置。

### Linux VPS

用实际运行助手的账号执行。已有用户级部署请继续用原账号，不加 sudo。

```sh
curl -fsSL https://raw.githubusercontent.com/nickfox395/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash
```

从组织仓库安装可用以下命令。

```sh
curl -fsSL https://raw.githubusercontent.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash -s -- --repo Loshop-Studio/ZhongYu-note-AI-helper-VPS
```

向导只配置管理台入口和端口。默认使用 SSH 转发。按终端提示在自己的电脑建立隧道，打开一次性激活链接。程序在 VPS 常驻运行，关闭家中的电脑不影响助手。[详细运维指南](README_VPS.md) 包含系统级安装、HTTPS、备份和恢复。

## 首次连接

1. 打开激活链接，设置至少 12 个字符的管理员密码。
2. 在 **助手设置 → 连接中育与模型** 填学校提供的完整 API 地址、中育账号和密码。首次连接后，学校和账号与本地历史绑定。
3. 选择厂商，填入该厂商的 API 密钥。点 **获取模型列表** 选择模型，也可以手填模型 ID 或接入点 ID。
4. 使用视觉模型时保留页面识别。纯文本模型请关闭，此时只读取标题。保存并启动，等待总览显示 **运行正常**。已保存的密码和密钥不回显。
5. 管理台主题可选紫色、白色或自定义色，保存在当前浏览器，深浅模式随系统切换。

下图为首次连接页面，以 Claude 为例。上方的学校地址用于同步笔记，下方的模型地址用于生成回答。

![管理台首次连接，显示厂商选择、模型密钥、获取模型列表和页面识别开关](docs/images/connect.png)

## 厂商与模型

| 接口 | 可选厂商或平台 |
| --- | --- |
| Chat Completions | DeepSeek、阿里云百炼、Kimi、智谱 GLM、腾讯混元 Hy、小米 MiMo、火山方舟豆包、百度千帆、MiniMax、硅基流动、Mistral、OpenRouter |
| Responses | [OpenAI GPT](https://developers.openai.com/api/reference/python/resources/responses/methods/create)、[xAI Grok](https://docs.x.ai/developers/rest-api-reference/inference/chat) |
| Messages | [Anthropic Claude](https://platform.claude.com/docs/en/api/messages/create) |
| generateContent | [Google Gemini](https://ai.google.dev/api/generate-content) |
| 自定义 | 使用 Chat Completions 的兼容服务，地址填到 `/chat/completions` 前，可包含 `/v1` |

- **选择模型**　预设提供基础地址，一些厂商也提供示例模型。获取列表只对预设地址开放。列表可能包含无权限的模型或非对话模型。厂商不提供列表、使用专属地址或需要接入点时，按控制台填写 ID。保存前不会切换正在使用的模型。
- **切换厂商**　一次使用一家。更换厂商或地址须重新输入对应的 API 密钥。OpenAI 选项使用 API 平台密钥，不能用 ChatGPT 网页密码登录。腾讯混元使用 [TokenHub](https://cloud.tencent.com/document/product/1823/130079)。专属套餐的地址以厂商控制台为准。
- **手写和图片**　选择支持视觉的模型，并勾选页面识别。Kimi、MiMo、Claude、Gemini、GPT 和 Grok 会先从阿里云 OSS 下载页面并转为 JPEG，其余接口向模型提供页面链接。图片过大或站点不受支持时可关闭视觉，用标题提问。联网搜索和余额指令仅接入 DeepSeek。

## 在平板上提问

```mermaid
flowchart TD
    A["同步云笔记 · 打开助手目录"] --> B{"继续还是新开对话？"}
    B -->|继续| C["回到原来的目录"]
    B -->|新对话| D["在助手目录下新建一级文件夹"]
    C --> E["新建笔记 · 标题提问或在页面手写"]
    D --> E
    E --> F["保存并同步 · 等待助手处理"]
    F --> G["再次同步 · 在同一目录打开 AI 回复"]
```


首次同步后，打开 **AI助手** 或管理员指定的目录。默认忽略首次扫描时已有的笔记。

- **直接提问**　在助手目录新建笔记，用标题提问，或在页面插入文字、手写问题、附图。保存并同步。助手读取最多 3 页预览或图片，由所选视觉模型识别。预览必须同步完成。
- **开启新对话**　在助手目录内新建一级子文件夹，然后在里面新建问题笔记。首次普通问答后，助手按知识点命名文件夹。同一个文件夹的后续笔记延续该会话。已有目录保留名称，二级及更深的子目录不扫描。
- **读回复**　再次同步，打开同目录下的 `AI回复-问题名称`。长回答自动分页。标题、强调、列表、常见数学公式和配图在页面中排版。复制原文可用管理台的历史记录。
- **画函数**　试问“画出 y=x² 和 y=2x 在 −3 到 3 的图像，解释两者的变化趋势”。一张图最多 4 条显式函数曲线，支持幂、根式、三角、指数、对数、绝对值。坐标图和流程图在本地计算，不需要外部绘图密钥。
- **外部配图**　默认关闭。在助手设置中启用并指定可信域名后，支持 Markdown 引用 HTTPS 的 PNG、JPEG、WebP，每条最多 3 张。外部网站会收到图片请求。历史预览不重新下载外图。

模型需按约定返回绘图数据。函数采用数值采样，不能保证捕获极窄峰值或所有断点。复杂 TeX 宏和含中文的公式可能保留原文。模型无法辨认手写时，请写大一些，或用标题补充说明。

## 分发版与开发版

分发版预置高中知识点答疑提示词，要求模型拒绝代做题和非学习问答。每天最多 **10 次**，北京时间零点恢复。所有文件夹共用额度，指令和失败任务也占一次，自动重试和多页回复不会重复计次。超额消息静默跳过，次日不补答。

**助手设置 → 申请开发版** 会生成离线申请码。交给分发者，经审批后填入对应解锁码。开发版可设置提示词、时区和每日上限。签名无到期日，迁移时请保留数据目录中的 `edition.json`。这些限制由程序执行，模型回答仍可能偏离提示词。公开源码的自行修改版不受发行程序约束。

## 升级和排查

- **助手设置 → 检查更新**。脚本管理的 Linux 用户级服务从个人仓库主分支升级，停服前准备环境，切换前备份，健康检查失败自动恢复。Windows 安装版下载并校验发行签名后，由用户在本机完成安装。系统级服务和容器按运维指南升级。
- **旧版首次升级**。重跑原安装命令。凭据、问答历史、后台密码和旧设置保留。未解锁时固定规则生效，解锁后恢复原有自定义值。同一账号与目录只运行一套助手。
- **等待较长**。新安装每 15 秒检查一次，已有部署保留原间隔。可在管理台调整或点击 **立即检查**。模型生成、逐页上传、平板同步都需要时间。总览显示最近检查时间、今日使用量和错误状态。
- **没有回复**。检查同步目录、剩余额度、模型 ID、视觉能力和服务状态。正文修改若没有更新云端版本或时间，请改标题或重新建笔记。
- **备份**。后台可以下载问答数据库和会话导出。迁移整套助手应在停服后复制整个数据目录，单份问答数据库不包含密钥、管理员密码和授权。

[原 Windows 桌面控制程序说明](README_WINDOWS.md) 仅适用于仓库保留的旧程序。新版 Windows 助手没有电脑控制功能。
