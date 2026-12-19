# 中育云笔记 AI 助手

在中育平板上，把一门课或一个知识点放进一个文件夹，在里面新建笔记提问。助手把回答写回同一个文件夹。长回答自动分页，公式、插图和函数图像可以随笔记同步到平板。

**Windows 用户可以直接下载 Setup.exe。** 安装程序自带运行环境，打开后选择「个人电脑」或「教室一体机」即可。两个仓库提供相同的文件。

| 下载 | 适用设备 | 个人仓库 | Loshop Studio |
| --- | --- | --- | --- |
| **Setup.exe** | 自动选择系统版本，个人电脑和一体机通用 | [下载安装程序](https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS/releases/latest/download/Setup.exe) | [下载安装程序](https://github.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/releases/latest/download/Setup.exe) |
| Windows 7 SP1 离线 ZIP | 32 位、64 位均可，内含两种安装程序和中文说明 | [下载 Win7 包](https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS/releases/latest/download/ZhongYu-Offline-Win7-x86.zip) | [下载 Win7 包](https://github.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/releases/latest/download/ZhongYu-Offline-Win7-x86.zip) |
| Windows 10 / 11 离线 ZIP | 64 位，内含两种安装程序和中文说明 | [下载 x64 包](https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS/releases/latest/download/ZhongYu-Offline-x64.zip) | [下载 x64 包](https://github.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/releases/latest/download/ZhongYu-Offline-x64.zip) |

离线包适合提前下载到 U 盘。安装时无需下载 Python 或依赖；使用时，运行助手的电脑需要联网访问学校、用户中心和所选模型厂商。

## 选择运行方式

| 你在哪里运行助手 | 从哪里进入 | 设置和数据放在哪里 |
| --- | --- | --- |
| 教室里共用的一体机 | 在一体机上打开 `http://127.0.0.1:18766/`，用中育账号登录 | 每位学生独立保存本机会话，已配置的账号可同时运行 |
| 自己的 Windows 电脑 | 在这台电脑打开 `http://127.0.0.1:18765/`，输入本机管理密码 | 一台电脑管理一个中育账号，助手设置、会话和备份保存在本机 |
| 自己的 Linux VPS | 安装完成后，打开向导给出的地址，输入该 VPS 的管理密码 | 一台 VPS 管理一个中育账号，助手设置、会话和备份保存在服务器 |

### 教室一体机

1. **在家准备模型。** 登录用户中心，填学校 API 地址和中育账号、密码。学校首次验证成功后即可进入。选择模型厂商，填写模型 ID 和 API Key，保存。[打开用户中心](https://zyai.spacy.top/)
2. **在教室安装。** 管理员运行 `Setup.exe`，选择「教室一体机」。用 ZIP 时，先完整解压，运行文件名以 `ZhongYuHub-Setup` 开头的程序。安装器会注册开机任务。
3. **到教室使用。** 在一体机首页输入同一中育账号和密码，点「登录我的助手」。页面显示已同步的模型，助手在后台开始工作。此后可在用户中心的「我的设备」查看这台一体机的名称和在线状态。
4. **给下一位同学使用。** 点击「退出 / 切换账号」。上一位同学已启动的助手继续运行，下一位同学登录后只能管理自己的工作区。要停止自己账号的处理，使用「暂停本人的助手」。

### Windows 个人版与 VPS

Windows 安装时选择「个人电脑」；用 ZIP 时运行 `ZhongYuAI-Setup` 开头的程序。首次启动按提示设置本机管理密码。旧用户覆盖安装后用原密码登录。[Windows 安装、升级和数据目录](README_WINDOWS.md)

Linux 用户在支持 systemd 的 VPS 上，以计划运行助手的账号执行以下命令。已有用户级部署请用原账号再次运行。

```sh
curl -fsSL https://raw.githubusercontent.com/nickfox395/ZhongYu-note-AI-helper-VPS/main/deploy/install.sh | bash
```

个人端进入「设置」，填写学校 API 地址、中育账密、模型厂商、模型 ID 和密钥，点「保存并同步到我的中育账号」。设置页会显示同步结果。在用户中心修改模型后，在线设备会定期取回。学生的问答历史留在产生这些记录的机器上。[Linux 安装与运维](README_VPS.md)

![个人管理台的学校、模型厂商和密钥配置页面](docs/images/connect.png)

## 在平板上提问

1. 同步中育云笔记，打开助手目录。默认名称为「AI助手」，以本机设置为准。
2. 在助手目录下**新建一级文件夹**，再进入文件夹**新建笔记**。把问题写进标题即可。要识别笔记内键入的文字、手写内容或图片，请选择支持视觉的模型，并开启页面识别。
3. 保存笔记并同步。助手处理后，再同步一次，打开同文件夹里的「AI回复-问题名称」。
4. 追问就回到原会话文件夹新建笔记。换话题就在助手目录下另建一级文件夹。直接写在助手根目录的笔记会被跳过。

**自动命名**　保留「新建文件夹」等默认名称，助手会在首次从新提问中识别出主题后给会话命名。重新绑定助手目录后，已有的默认名会话也能继续使用这项功能。

笔记名为「新建笔记」等默认名称时，助手会根据键入的文字或插入的图片给提问笔记命名，回复使用「AI回复-同一标题」。只有手写内容时，助手可以给会话和回复命名，保留原笔记名。已手动取名的文件夹和笔记会保留原名。

| 函数图像 | 公式与图解 |
| --- | --- |
| ![同一坐标系下的抛物线与直线](docs/images/functions.png) | ![笔记内排版的数学公式与流程图](docs/images/formulas.png) |

可以试问「请画出 y=x² 和 y=2x 的图像，解释它们的变化趋势」。函数图像由助手在运行设备上绘制。开启「AI 自动搜图」后，助手也能按主题从维基共享资源检索配图，回复中会标注来源。

## 厂商与模型

内置预设包括 DeepSeek、Kimi、智谱 GLM、腾讯混元、小米 MiMo、通义、豆包、百度千帆、MiniMax、硅基流动、OpenAI、Claude、Gemini、Grok、Mistral 和 OpenRouter，也支持自定义兼容接口。请使用厂商控制台签发的 API Key，以及该密钥可访问的模型 ID。锡中使用的学校 API 地址为 `http://sxz.api.zykj.org`；其他学校请填写自己的地址。

### MiniMax 和认证失败

在学生中心或助手设置中选择对话模型，例如 `MiniMax-M4`。H3 用于视频生成，无法用于笔记问答。按密钥所属平台选择[国内站](https://platform.minimax.cn/docs/api-reference/text-openai-api)的 `https://api.minimax.cn/v1` 或[国际站](https://platform.minimax.io/docs/api-reference/text-openai-api)的 `https://api.minimax.io/v1`。

遇到 `http_401` 时先核对密钥和区域，确认使用所选模型支持的密钥类型。更换地址要重新输入该平台的 API Key，只填密钥本身。一体机用户请在学生中心保存后，在一体机确认模型已同步，再新建笔记提问。旧配置不会自动切换到别的地区或付费模型。

### 管理员能看到什么

管理员能查看学生中心的当前模型、每台设备上报的厂商与模型、密钥配置状态、最近调用时间和结果码。设备默认同步分发版预设和管理员指定的提示词。个人自定义提示词由用户在助手设置中勾选共享，取消后下次成功同步会清除该设备上报的内容。设备状态上报不含明文 API Key、笔记或回复。

## 会话与备份

| 想做什么 | 在哪里操作 |
| --- | --- |
| 保存几段对话 | 在「会话管理」勾选多个会话并导出，之后可以一次导入整包 |
| 在后台恢复可查阅的问答 | 在「备份与导出」选取会话包，点「仅导入用户端历史」 |
| 在平板重建目录和笔记 | 先同步平板，再备份原始笔记；恢复时选择「导入并在平板新建」。新目录沿用原名并使用新编号 |
| 迁移整套助手 | 停止助手后复制完整数据目录。单独的数据库备份包含问答及处理记录，账号凭据、密钥和管理密码保存在其他文件中 |

分发版默认每天可用 10 次，内置高中知识点答疑提示词。开发版可自定义额度和提示词；在支持的管理台内点「申请开发版」获取申请码。账号如有管理员单独设置的策略，以页面显示为准。

## 常见问题

- **一体机的 API Key 输入框空着。** 已保存的密钥不会回显。登录后先看「当前模型」和用户中心的设备状态；只有更新密钥时才需重新输入。
- **平板没有回复。** 确认问题笔记位于一级会话文件夹并已同步，再看运行设备是否在线、是否暂停、今日额度是否用完。首次扫描默认跳过原有笔记，可新建一条知识点问题验证。
- **同一问题出现两次回复。** 查看用户中心是否有两台设备同时运行同一中育账号。每个平板助手目录保留一个运行端即可。
- **要升级。** Windows 在原设备选择原来的版本覆盖安装；Linux 用户级部署可在后台检查更新，或重跑安装命令。各版安装文件、独立安装程序及 SHA-256 校验值见发行页。[个人仓库](https://github.com/nickfox395/ZhongYu-note-AI-helper-VPS/releases/latest) · [工作室仓库](https://github.com/Loshop-Studio/ZhongYu-note-AI-helper-VPS/releases/latest)
