# 呆呆面板 · 百度贴吧自动签到脚本

> 专为 **[呆呆面板 (Daidai Panel)](https://github.com/linzixuanzz/daidai-panel)** 设计的百度贴吧自动签到脚本，单文件、低占用、跑完即退。

| 部署方式 | 运行环境 | 依赖 | 账号 | 通知渠道 |
| --- | --- | --- | --- | --- |
| 面板订阅拉取 | Python 3 | `requests` + 标准库 `urllib` | 多账号串行 | 6 种 webhook |

## 📑 目录

- [功能特性](#features)
- [部署（订阅拉取）](#deploy)
- [环境变量配置](#config)
- [定时任务](#schedule)
- [本地调试](#debug)
- [获取 BDUSS](#bduss)
- [常见问题](#faq)
- [许可](#license)

---

<a id="features"></a>

## ✨ 功能特性

- 🔑 **多账号自动扫描**：自动识别 `Ocn__Tieba_Cookie__0`、`__1`、`__2`… 直到不存在为止，串行签到
- 🔄 **Cookie 自动转 BDUSS**：变量值填完整 Cookie 时，脚本自动提取 BDUSS → 调登录接口取**昵称** → 通过面板 Open API 把变量**覆盖为 BDUSS**、并把**昵称写入备注 `remarks`**
- 👤 **账号显示名三级获取**：面板环境变量「备注」→ 登录态接口兜底 → 变量尾号（如「账号0」）
- 🎖️ **三层签到链路**（尽量多拿经验）：

  1. 成长值签到（sign_growth）
  2. 一键签到全部贴吧（sign_forums）
  3. 逐个补签（sign_forum，失败自动重试）

- 📌 **屏蔽名单**：`Ocn__Tieba_Skip` 逗号分隔，命中贴吧跳过
- 🔔 **多渠道结果推送**：脚本自建 webhook 推送，配了哪个推哪个、互不影响、全部同时推送，支持 **6 种渠道**（见下文）
- 🧩 **轻量依赖**：仅 `requests`（贴吧签到请求）+ 标准库 `urllib`（面板 API 与通知推送），无第三方重库，内存/CPU 占用极低

<a id="deploy"></a>

## 📦 部署（订阅拉取）

1. 打开呆呆面板 → **订阅管理** → 添加本仓库地址
2. 白名单填 `tieba_sign`（或留空拉全部）
3. 点击 **拉取** → **立即拉取**
4. 到 **依赖管理** 确认 `requests` 已安装（若缺失则手动添加）

<a id="config"></a>

## ⚙️ 环境变量配置

在面板 **环境变量** 页面新增：

| 变量名 | 必填 | 说明 |
| --- | --- | --- |
| `Ocn__Tieba_Cookie__0` | ✅ | 第 1 个账号，值为 **BDUSS** 或 **完整 Cookie**（多账号依次 `__1`、`__2`…） |
| `Ocn__Tieba_Skip` | ❌ | 屏蔽不签的贴吧名，逗号分隔，如 `某吧1,某吧2` |
| `Ocn__Tieba_Delay` | ❌ | 每个贴吧之间固定延时（秒），默认 `2` |
| `Ocn__Tieba_MaxRetry` | ❌ | 单吧签到失败最大重试次数，默认 `3` |

### 🔔 通知渠道

均为可选，填了哪个就推哪个：

| 渠道 | 变量名 | 说明 |
| --- | --- | --- |
| 钉钉 | `Ocn__Tieba_Dingtalk__Webhook` | 群机器人 webhook 地址 |
| 钉钉加签 | `Ocn__Tieba_Dingtalk__Secret` | 可选，机器人开启「加签」时填密钥 |
| 企业微信 | `Ocn__Tieba_Wecom__Webhook` | 群机器人 webhook（完整 URL 或仅 key） |
| PushPlus | `Ocn__Tieba_Pushplus__Token` | 微信推送令牌 |
| Bark | `Ocn__Tieba_Bark__Url` | iOS 推送地址，如 `https://api.day.app/xxx` |
| WxPusher | `Ocn__Tieba_Wxpusher__AppToken` | 应用令牌（`AT_` 开头） |
| WxPusher | `Ocn__Tieba_Wxpusher__Uid` | 用户 UID（`UID_` 开头，多个用逗号/分号分隔） |
| Server酱 | `Ocn__Tieba_Serverchan__Sendkey` | SendKey（`sctp` 开头自动走方糖专属通道） |

> [!NOTE]
> 未填写的渠道自动跳过，不影响其他渠道推送。

### 面板自动注入（无需手动配置）

以下变量由呆呆面板**执行任务时自动注入**：

- `DAIDAI_API_BASE` — 面板 API 根地址
- `DAIDAI_TOKEN` — 面板 Bearer 令牌

脚本靠它们完成「Cookie 回写为 BDUSS」「写入备注昵称」「读取备注昵称」三个面板交互功能。

### 首次使用（Cookie 自动转 BDUSS）

第一次把账号填成**完整 Cookie**（获取方式见下文「获取 BDUSS」），脚本第一次运行时：

1. 自动提取出 `BDUSS`
2. 调登录接口拿到你的**贴吧昵称**
3. 用面板 Open API 把该变量**覆盖成纯 BDUSS 值**，并在**备注**里写入昵称

之后这个变量就一直是持久化的 BDUSS，备注里能看到是哪个号，无需再手动更新 Cookie。

<a id="schedule"></a>

## 🕐 定时任务（上午/下午各一次冷门时间）

在面板 **定时任务** 新建任务，选 `tieba_sign.py`，填 cron 表达式。

呆呆面板支持 **两种 cron 格式**（按空格段数自动识别），推荐用 6 段（与面板官方预设一致）：

| 格式 | 段位含义 | 示例 |
| --- | --- | --- |
| 6 段（含秒） | `秒 分 时 日 月 周` | `0 23 10 * * *` |
| 5 段（无秒） | `分 时 日 月 周` | `23 10 * * *` |

推荐的两条定时规则（冷门时间，避开整点高峰）：

| 说明 | 6 段写法 | 5 段写法 |
| --- | --- | --- |
| 上午约 10:23 | `0 23 10 * * *` | `23 10 * * *` |
| 下午约 15:47 | `0 47 15 * * *` | `47 15 * * *` |

两次签到相隔约 5.5 小时，且脚本自带「运行即补签」逻辑——上午漏了下午会自动补上。

> [!WARNING]
> 想改时间：6 段 = `秒 分 时 日 月 周`；5 段 = `分 时 日 月 周`。注意**别多写或少写一段**，否则每段含义会整体平移（6 段的 `0 5 * * * *` 是每小时第 5 分钟，5 段的 `0 5 * * *` 却是每天 05:00）。

<a id="debug"></a>

## 🛠️ 本地调试

```bash
# 模拟面板注入的环境变量
export Ocn__Tieba_Cookie__0="你的BDUSS或完整Cookie"
export Ocn__Tieba_Delay=2
# 可选：模拟通知渠道
export Ocn__Tieba_Dingtalk__Webhook="https://oapi.dingtalk.com/robot/send?access_token=xxx"
python3 tieba_sign.py
```

本地无 `DAIDAI_API_BASE`/`DAIDAI_TOKEN` 时，脚本会跳过「回写环境变量」「读备注」等面板交互，仅打印签到结果（不影响签到本身）。

<a id="bduss"></a>

## 📝 获取 BDUSS

1. 浏览器登录 [百度贴吧](https://tieba.baidu.com)
2. 按 `F12` → `Application`（应用）→ `Cookies` → `https://tieba.baidu.com`
3. 找到 `BDUSS`，复制其 `Value`

> [!TIP]
> 若要填**完整 Cookie**（而非单个 BDUSS），可在控制台（Console）执行 `document.cookie`，复制整串结果；脚本会自动从中提取 BDUSS。

> [!CAUTION]
> **BDUSS 等同于登录凭证**，请勿提交到公开仓库、勿发给他人。本脚本所有凭证只存于你的呆呆面板环境变量中。

---

<a id="faq"></a>

## ❓ 常见问题

**Q：提示「BDUSS 失效」？**

A：重新获取 BDUSS 更新到环境变量即可。

**Q：回写环境变量失败？**

A：确认面板版本 ≥ 支持 Open API 的版本，且脚本是通过「定时任务」运行（只有任务执行时才会注入 `DAIDAI_API_BASE`/`DAIDAI_TOKEN`）。

**Q：账号显示名一直是「账号0」而非真实用户名？**

A：说明读备注/昵称未成功，可检查面板是否正常注入了 `DAIDAI_API_BASE`、`DAIDAI_TOKEN`。

**Q：通知没收到？**

A：确认对应渠道的环境变量名拼写正确（注意是 `Ocn__Tieba_` 前缀 + 双下划线分段），且渠道本身（如钉钉加签密钥）配置无误。

<a id="license"></a>

## 📄 许可

MIT（详见仓库根目录 `LICENSE` 文件）
