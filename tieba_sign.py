#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
呆呆面板专用 · 百度贴吧自动签到脚本
=====================================

功能：
  1. 自动扫描环境变量 Ocn__Tieba_Cookie__0 / __1 ... 直到不存在为止（多账号，串行处理）
  2. 智能识别变量值：完整 Cookie 或纯 BDUSS
       - 若是完整 Cookie，自动提取 BDUSS -> 调登录接口取昵称 -> 通过呆呆面板 Open API
         把该变量「覆盖为 BDUSS 值」并在「备注 remarks」写入昵称
  3. 账号显示名（用户名）三级获取：
       面板环境变量「备注」-> 登录态接口兜底 -> 变量尾号（如「账号0」）
  4. 三层签到链路（尽量多拿经验）：
       - 成长值签到（sign_growth）
       - 一键签到（sign_forums）
       - 逐个补签（sign_forum，失败自动重试）
  5. 多渠道结果推送（配了哪个推哪个，互不影响、全部同时推送）：
       钉钉 / 企业微信 / PushPlus / Bark / WxPusher / Server酱

设计目标：占用最低（仅 requests 标准库内建会话）、跑完即退、日志仅标准输出。

环境变量说明（全部由呆呆面板注入或你在面板里配置）：
  Ocn__Tieba_Cookie__N         第 N 个账号，值为 BDUSS 或完整 Cookie（N 从 0 开始连续编号）
  Ocn__Tieba_Skip              要屏蔽不签的贴吧名，逗号分隔，如 "吧1,吧2"
  Ocn__Tieba_Delay             每个贴吧之间的固定延时（秒），默认 2
  Ocn__Tieba_MaxRetry          单吧签到失败的最大重试次数，默认 3
  Ocn__Tieba_Dingtalk__Webhook 钉钉机器人 webhook 地址（用于推送结果）
  Ocn__Tieba_Dingtalk__Secret  钉钉机器人加签密钥（可选，若机器人开启了「加签」安全设置）
  Ocn__Tieba_Wecom__Webhook    企业微信群机器人 webhook（完整 URL 或仅 key）
  Ocn__Tieba_Pushplus__Token   PushPlus 推送令牌（微信推送）
  Ocn__Tieba_Bark__Url         Bark 推送地址（iOS），如 https://api.day.app/xxxxxxxx
  Ocn__Tieba_Wxpusher__AppToken WxPusher 应用令牌（AT_ 开头）
  Ocn__Tieba_Wxpusher__Uid     WxPusher 用户 UID（UID_ 开头，多个用逗号/分号分隔）
  Ocn__Tieba_Serverchan__Sendkey Server酱 SendKey（sctp 开头自动走方糖专属通道）
  （以下由呆呆面板自动注入，无需手动配置：）
  DAIDAI_API_BASE      面板 API 根地址
  DAIDAI_TOKEN         面板 Bearer 令牌（任务运行时自动注入）

提示：通知渠道均为可选，只需填写你想用渠道对应的变量，未填写的自动跳过。
     仅 Ocn__Tieba_Cookie__0 为必填（你的贴吧账号）。
"""

import os
import re
import sys
import time
import json
import random
import hmac
import base64
import hashlib
import urllib.parse
import urllib.request

import requests

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
TBS_URL = "http://tieba.baidu.com/dc/common/tbs"
LIKE_URL = "http://c.tieba.baidu.com/c/f/forum/like"
SIGN_FORUM_URL = "http://c.tieba.baidu.com/c/c/forum/sign"
SIGN_FORUMS_URL = "http://c.tieba.baidu.com/c/c/forum/sign_add"      # 一键签到
SIGN_GROWTH_URL = "http://tieba.baidu.com/sign/add"                  # 成长值签到
USER_PROFILE_URL = "https://tieba.baidu.com/mo/q/getuserinfo"        # 用户信息兜底接口

SIGN_KEY = "tiebaclient!!!"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Connection": "keep-alive",
    "Accept-Encoding": "gzip, deflate",
    "Cache-Control": "no-cache",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}

# 客户端签到基础参数（移动端 wap 内核，经验相对更多）
SIGN_DATA = {
    "_client_type": "2",
    "_client_id": "wappc_1534235498291_488",
    "_client_version": "9.7.8.0",
    "_phone_imei": "000000000000000",
    "model": "MI+5",
    "net_type": "1",
}

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def log(msg):
    """统一日志输出（仅标准输出）。"""
    print(msg, flush=True)


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def encode_data(data):
    """生成贴吧接口签名（按 key 排序拼接后 md5 + SIGN_KEY，转大写）。"""
    s = ""
    for key in sorted(data.keys()):
        s += "%s=%s" % (key, data[key])
    data["sign"] = hashlib.md5((s + SIGN_KEY).encode("utf-8")).hexdigest().upper()
    return data


def make_session(bduss):
    """创建带 BDUSS Cookie 的 requests Session。"""
    s = requests.Session()
    s.headers.update(HEADERS)
    s.cookies.set("BDUSS", bduss)
    return s


# ---------------------------------------------------------------------------
# 面板 Open API（使用面板任务运行时自动注入的 DAIDAI_API_BASE + DAIDAI_TOKEN）
# ---------------------------------------------------------------------------
def panel_api(method, path, payload=None):
    """调用呆呆面板 Open API。令牌由面板在执行任务时自动注入。

    返回解析后的 JSON dict；网络失败或未注入令牌时返回 None。
    业务成功与否由调用方根据返回里的 code 字段自行判断。
    """
    base = os.environ.get("DAIDAI_API_BASE", "").rstrip("/")
    token = os.environ.get("DAIDAI_TOKEN", "").strip()
    if not base or not token:
        return None
    url = base + path
    data = None
    headers = {"Authorization": "Bearer " + token}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        log("[面板API] 调用失败 %s %s: %s" % (method, path, e))
        return None


def _api_ok(result):
    """判断面板 Open API 返回是否成功：兼容 {code:0} 与无 code 字段两种。"""
    if result is None:
        return False
    if not isinstance(result, dict):
        return True
    code = result.get("code", 0)
    return code in (0, "0", 200)


def upsert_env(name, value, remarks=None):
    """按名字写回/更新环境变量，返回是否成功。remarks 省略则不改动。"""
    payload = {"name": name, "value": value}
    if remarks is not None:
        payload["remarks"] = remarks
    return _api_ok(panel_api("PUT", "/envs/by-name", payload))


# ---------------------------------------------------------------------------
# 通知（多渠道 webhook 推送）
# 每个渠道函数只负责构造 (url, payload, 成功判断函数)，统一由 push() 发请求。
# ---------------------------------------------------------------------------
def _dingtalk_sign(secret):
    """钉钉加签：timestamp + secret 做 HMAC-SHA256，base64 后 urlencode。"""
    timestamp = str(round(time.time() * 1000))
    string_to_sign = "{}\n{}".format(timestamp, secret)
    hmac_code = hmac.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256
    ).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    return timestamp, sign


def _http_post_json(url, payload, timeout=15):
    """发送 JSON POST 请求，返回解析后的 JSON dict；失败抛异常。"""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _build_dingtalk(title, content):
    """钉钉群机器人（支持加签）。"""
    webhook = os.environ.get("Ocn__Tieba_Dingtalk__Webhook", "").strip()
    if not webhook:
        return None
    secret = "".join(os.environ.get("Ocn__Tieba_Dingtalk__Secret", "").split())
    url = webhook
    if secret:
        timestamp, sign = _dingtalk_sign(secret)
        url = webhook + ("&" if "?" in webhook else "?") + \
              "timestamp=%s&sign=%s" % (timestamp, sign)
    # 钉钉 markdown 单个 \n 不换行，需统一成 \n\n
    text = re.sub(r"\n+", "\n\n", content)
    payload = {
        "msgtype": "markdown",
        "markdown": {"title": title, "text": "### %s\n\n%s" % (title, text)},
    }
    return url, payload, lambda r: r.get("errcode") == 0


def _build_wecom(title, content):
    """企业微信群机器人。"""
    raw = os.environ.get("Ocn__Tieba_Wecom__Webhook", "").strip()
    if not raw:
        return None
    url = raw if raw.startswith("http") else \
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + raw
    payload = {
        "msgtype": "text",
        "text": {"content": "**%s**\n%s" % (title, content)},
    }
    return url, payload, lambda r: r.get("errcode") == 0


def _build_pushplus(title, content):
    """PushPlus 微信推送。"""
    token = os.environ.get("Ocn__Tieba_Pushplus__Token", "").strip()
    if not token:
        return None
    payload = {
        "token": token, "title": title, "content": content, "template": "txt",
    }
    return "http://www.pushplus.plus/send", payload, lambda r: r.get("code") == 200


def _build_bark(title, content):
    """Bark iOS 推送。"""
    url = os.environ.get("Ocn__Tieba_Bark__Url", "").strip()
    if not url:
        return None
    url = url.rstrip("/")
    payload = {"title": title, "body": content}
    return url, payload, lambda r: r.get("code") == 200


def _build_wxpusher(title, content):
    """WxPusher 微信推送。"""
    app_token = os.environ.get("Ocn__Tieba_Wxpusher__AppToken", "").strip()
    uid_raw = os.environ.get("Ocn__Tieba_Wxpusher__Uid", "").strip()
    if not app_token or not uid_raw:
        return None
    uids = [u.strip() for u in re.split(r"[,;，；]", uid_raw) if u.strip()]
    payload = {
        "appToken": app_token,
        "content": "%s\n\n%s" % (title, content),
        "contentType": 1,
        "uids": uids,
    }
    return "https://wxpusher.zjiecode.com/api/send/message", payload, lambda r: r.get("code") == 1000


def _build_serverchan(title, content):
    """Server酱（方糖）微信推送。"""
    sendkey = os.environ.get("Ocn__Tieba_Serverchan__Sendkey", "").strip()
    if not sendkey:
        return None
    if sendkey.lower().startswith("sctp"):
        m = re.match(r"^sctp(\d+)t(.+)$", sendkey)
        if m:
            url = "https://%s.push.ft07.com/send/%s.send" % (m.group(1), m.group(2))
        else:
            url = "https://sctp.ftqq.com/" + sendkey + ".send"
    else:
        url = "https://sctapi.ftqq.com/" + sendkey + ".send"
    payload = {"title": title, "desp": content}
    return url, payload, lambda r: r.get("code") == 0


# 渠道注册表：(显示名, 构造函数)
_CHANNELS = [
    ("钉钉", _build_dingtalk),
    ("企业微信", _build_wecom),
    ("PushPlus", _build_pushplus),
    ("Bark", _build_bark),
    ("WxPusher", _build_wxpusher),
    ("Server酱", _build_serverchan),
]


def push(title, content):
    """多渠道推送：每个渠道函数返回 (url, payload, 成功判断)，统一发请求。"""
    for name, builder in _CHANNELS:
        try:
            result = builder(title, content)
            if result is None:
                continue
            url, payload, check = result
            resp = _http_post_json(url, payload)
            if check(resp):
                log("[通知] 📢 %s 推送成功" % name)
            else:
                log("[通知] 📢 %s 推送失败: %s" % (name, resp))
        except Exception as e:  # noqa: BLE001
            log("[通知] 📢 %s 推送异常: %s" % (name, e))


# ---------------------------------------------------------------------------
# Cookie / BDUSS 处理
# ---------------------------------------------------------------------------
def extract_bduss(raw):
    """从原始值中提取 BDUSS（兼容纯 BDUSS 或完整 Cookie 字符串）。"""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if "=" not in raw and ";" not in raw and " " not in raw:
        return raw
    for seg in raw.split(";"):
        seg = seg.strip()
        if seg.lower().startswith("bduss="):
            return seg.split("=", 1)[1].strip()
    if raw.lower().startswith("bduss="):
        return raw.split("=", 1)[1].strip()
    return ""


def get_nickname(session):
    """通过登录态接口获取昵称/用户名。失败返回空。"""
    try:
        r = session.get(TBS_URL, timeout=15)
        j = r.json()
        if j.get("is_login") == 1:
            user = j.get("user") or {}
            for key in ("name", "name_show", "uname", "user_name"):
                if user.get(key):
                    return str(user[key])
            if j.get("user_name"):
                return str(j["user_name"])
    except Exception:  # noqa: BLE001
        pass
    # 兜底：getuserinfo 接口
    try:
        r = session.get(USER_PROFILE_URL, timeout=15)
        j = r.json()
        for key in ("name", "name_show", "uname", "user_name", "user", "nickname"):
            if isinstance(j.get(key), str) and j[key].strip():
                return j[key].strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def get_remark(name):
    """从面板环境变量备注读取昵称。失败返回空。"""
    try:
        query = urllib.parse.urlencode({"keyword": name, "all": "1"})
        data = panel_api("GET", "/envs?" + query)
        if not data:
            return ""
        records = data.get("data") or []
        for item in records:
            if isinstance(item, dict) and item.get("name") == name:
                return str(item.get("remarks") or "").strip()
        return ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# 贴吧签到核心
# ---------------------------------------------------------------------------
class TiebaSigner:
    def __init__(self, bduss):
        self.bduss = bduss
        self.session = make_session(bduss)

    def _get_tbs(self):
        r = self.session.get(TBS_URL, timeout=15).json()
        is_login = r.get("is_login")
        if is_login != 1:
            if is_login == 0:
                raise RuntimeError("BDUSS 失效，请重新获取")
            raise RuntimeError("登录态校验接口响应异常，无法获取 tbs")
        return r.get("tbs", "")

    def _get_favorite(self):
        """分页拉取关注的全部贴吧。"""
        forums = []
        page_no = 1
        while True:
            data = dict(SIGN_DATA)
            data.update({
                "BDUSS": self.bduss,
                "from": "1008621y",
                "page_no": str(page_no),
                "page_size": "200",
                "timestamp": str(int(time.time())),
                "vcode_tag": "11",
            })
            data = encode_data(data)
            res = self.session.post(LIKE_URL, data=data, timeout=15).json()
            if "forum_list" in res:
                for ft in ("non-gconforum", "gconforum"):
                    if ft in res["forum_list"]:
                        items = res["forum_list"][ft]
                        if isinstance(items, list):
                            forums.extend(items)
                        elif isinstance(items, dict):
                            forums.append(items)
            if res.get("has_more") != "1":
                break
            page_no += 1
            time.sleep(random.uniform(1, 2))
        return forums

    def _sign_growth(self):
        """成长值签到。"""
        try:
            return self.session.post(SIGN_GROWTH_URL, timeout=15).json()
        except Exception:  # noqa: BLE001
            return None

    def _sign_forums_all(self, tbs):
        """一键签到全部贴吧。"""
        data = dict(SIGN_DATA)
        data.update({"BDUSS": self.bduss, "tbs": tbs,
                     "timestamp": str(int(time.time()))})
        data = encode_data(data)
        try:
            return self.session.post(SIGN_FORUMS_URL, data=data, timeout=15).json()
        except Exception:  # noqa: BLE001
            return None

    def _sign_forum(self, tbs, forum):
        """对单个贴吧签到，返回响应 dict。"""
        data = dict(SIGN_DATA)
        data.update({
            "BDUSS": self.bduss,
            "fid": forum.get("id", ""),
            "kw": forum.get("name", ""),
            "tbs": tbs,
            "timestamp": str(int(time.time())),
        })
        data = encode_data(data)
        return self.session.post(SIGN_FORUM_URL, data=data, timeout=15).json()

    def run(self, skip_set, delay, max_retry):
        """执行单个账号的完整签到，返回统计字典（含逐吧明细）。"""
        stats = {
            "success": 0, "already": 0, "failed": 0, "skipped": 0,
            "error": None,
            "best_forum": None, "best_level": 0,
            "details": [],
        }

        tbs = self._get_tbs()

        # 1) 成长值签到
        self._sign_growth()

        # 2) 一键签到
        self._sign_forums_all(tbs)

        # 3) 逐个补签
        forums = self._get_favorite()
        if not forums:
            stats["error"] = "未获取到关注贴吧（可能未关注或登录异常）"
            return stats

        total = len(forums)

        # 先确定最高等级吧
        def _level(f):
            try:
                return int(f.get("level_id") or 0)
            except (TypeError, ValueError):
                return 0
        for f in forums:
            lv = _level(f)
            if lv > stats["best_level"]:
                stats["best_level"] = lv
                stats["best_forum"] = f.get("name", "")

        for idx, forum in enumerate(forums, 1):
            name = forum.get("name", "")
            level = _level(forum)
            if name in skip_set:
                stats["skipped"] += 1
                stats["details"].append((idx, name, level, "skip", ""))
                log("  ⏭️  [%d/%d] %s —— 已屏蔽跳过" % (idx, total, name))
                continue
            if idx > 1:
                time.sleep(delay)

            res = self._sign_forum(tbs, forum)
            code = str(res.get("error_code", ""))

            if code == "0":
                stats["success"] += 1
                stats["details"].append((idx, name, level, "success", ""))
                log("  ✅  [%d/%d] %s —— 签到成功" % (idx, total, name))
            elif code == "160002":
                stats["already"] += 1
                stats["details"].append((idx, name, level, "already", ""))
                log("  📌  [%d/%d] %s —— 今日已签" % (idx, total, name))
            elif code == "340006":
                stats["skipped"] += 1
                stats["details"].append((idx, name, level, "skip", ""))
                log("  🚫  [%d/%d] %s —— 贴吧被屏蔽" % (idx, total, name))
            else:
                ok = False
                last_retry = 0
                for retry in range(1, max_retry + 1):
                    time.sleep(delay)
                    res2 = self._sign_forum(tbs, forum)
                    code2 = str(res2.get("error_code", ""))
                    if code2 == "0":
                        stats["success"] += 1
                        stats["details"].append((idx, name, level, "success", "第 %d 次重试成功" % retry))
                        log("  ✅  [%d/%d] %s —— 第%d次重试成功" % (idx, total, name, retry))
                        ok = True
                        break
                    elif code2 == "160002":
                        stats["already"] += 1
                        stats["details"].append((idx, name, level, "already", ""))
                        log("  📌  [%d/%d] %s —— 今日已签" % (idx, total, name))
                        ok = True
                        break
                    last_retry = retry
                if not ok:
                    stats["failed"] += 1
                    stats["details"].append((idx, name, level, "failed", "重试 %d 次仍失败" % last_retry))
                    log("  ❌  [%d/%d] %s —— 签到失败" % (idx, total, name))
        return stats


# ---------------------------------------------------------------------------
# 账号扫描
# ---------------------------------------------------------------------------
def scan_accounts():
    """自动扫描 Ocn__Tieba_Cookie__0 / __1 ... 直到不存在，返回 [(变量名, 原始值)]。"""
    accounts = []
    i = 0
    while True:
        name = "Ocn__Tieba_Cookie__%d" % i
        val = os.environ.get(name)
        if not val:
            break
        accounts.append((name, val.strip()))
        i += 1
    return accounts


# ---------------------------------------------------------------------------
# 报告构造
# ---------------------------------------------------------------------------
_SEP = "━" * 22
_IND = "   "

_STATUS_ICON = {
    "success": "✅", "already": "📌", "skip": "⏭️", "failed": "❌",
}
_STATUS_TEXT = {
    "success": "签到成功", "already": "今日已签",
    "skip": "已屏蔽跳过", "failed": "失败",
}


def build_report(total_summary):
    """根据每个账号的统计构造最终通知文本，返回 (report, title)。"""
    lines = []

    normal = 0
    abnormal = 0
    for _, _, stats in total_summary:
        if stats and not stats.get("error"):
            normal += 1
        else:
            abnormal += 1

    if normal == 0 and abnormal > 0:
        title = "❌ 贴吧签到全部失败 · 请检查"
    elif abnormal > 0:
        title = "⚠️ 贴吧签到完成 · %d 正常 %d 异常" % (normal, abnormal)
    else:
        title = "✅ 贴吧签到完成 · %d/%d 账号正常" % (normal, normal + abnormal)

    g_follow = g_success = g_already = g_failed = g_skip = 0

    for name, nick, stats in total_summary:
        lines.append(_SEP)

        if not stats or stats.get("error"):
            lines.append("👤 %s （%s）" % (nick or "账号", name))
            lines.append(_IND + "⚠️ 账号处理失败：%s" % stats.get("error", "未知"))
            lines.append("")
            continue

        follow = len(stats.get("details", []))
        success = stats["success"]
        already = stats["already"]
        failed = stats["failed"]
        skipped = stats["skipped"]

        g_follow += follow
        g_success += success
        g_already += already
        g_failed += failed
        g_skip += skipped

        lines.append("👤 %s （%s）" % (nick or "账号", name))
        stat_parts = [
            "🔔关注 %d" % follow,
            "✅ 新签 %d" % success,
            "📌 已签 %d" % already,
            "⏭️ 跳过 %d" % skipped,
            "❌ 失败 %d" % failed,
        ]
        lines.append(_IND + " ｜ ".join(stat_parts))

        best_forum = stats.get("best_forum") or "—"
        best_level = stats.get("best_level") or 0
        lines.append(_IND + "🎖️ 最高等级 %s Lv%d" % (best_forum, best_level))
        lines.append("")

        details = sorted(stats.get("details", []), key=lambda d: -d[2])
        for new_idx, (idx, fname, level, code, note) in enumerate(details, 1):
            icon = _STATUS_ICON.get(code, "•")
            lv = " Lv%d" % level if level else ""
            text = _STATUS_TEXT.get(code, code)
            if note:
                text = note if code == "success" else "%s（%s）" % (text, note)
            lines.append(_IND + "%s [%d/%d] %s%s —— %s" % (icon, new_idx, follow, fname, lv, text))

        lines.append("")

    lines.append(_SEP)
    total_parts = [
        "关注 %d" % g_follow, "新签 %d" % g_success,
        "已签 %d" % g_already, "跳过 %d" % g_skip, "失败 %d" % g_failed,
    ]
    if abnormal:
        total_parts.append("异常 %d" % abnormal)
    lines.append("📊 合计：" + " · ".join(total_parts))

    if normal == 0 and abnormal > 0:
        lines.append("共 %d 个账号均未签到成功，请及时更新 Cookie" % abnormal)

    lines.append("🕐 " + time.strftime("%Y-%m-%d %H:%M:%S"))

    return "\n".join(lines), title


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def process_account(name, raw, skip_set, delay, max_retry):
    """处理单个账号：提取 BDUSS、Cookie 转换、签到、昵称获取。
    返回 (变量名, 昵称, stats)。
    """
    log("-" * 56)
    log("🔑 处理账号变量：%s" % name)

    bduss = extract_bduss(raw)
    if not bduss:
        log("  ❌ 无法从值中提取 BDUSS，跳过")
        return name, None, {"error": "无法提取 BDUSS"}

    session = make_session(bduss)
    nickname = ""

    # 完整 Cookie → 自动转 BDUSS + 回写 + 备注昵称
    if bduss != raw:
        log("  🔄 检测到完整 Cookie，自动转换为 BDUSS ...")
        nickname = get_nickname(session)
        ok = upsert_env(name, bduss, remarks=nickname if nickname else None)
        if ok:
            log("  💾 已回写环境变量：值覆盖为 BDUSS，备注昵称「%s」" % (nickname or "未知"))
        else:
            log("  ⚠️  回写环境变量失败（DAIDAI_API_BASE/TOKEN 未注入？），本次仍用内存中的 BDUSS 继续签到")

    # 签到
    signer = TiebaSigner(bduss)
    try:
        stats = signer.run(skip_set, delay, max_retry)
    except RuntimeError as e:
        log("  ❌ %s" % e)
        return name, None, {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        log("  ❌ 账号处理异常：%s" % e)
        return name, None, {"error": str(e)}

    # 昵称三级获取：备注 → Cookie 转换时已拿到的昵称 → 接口兜底 → 变量尾号
    if not nickname:
        nickname = get_remark(name)
    if not nickname:
        nickname = get_nickname(session)
    if not nickname:
        suffix = name.rsplit("__", 1)[-1]
        nickname = "账号%d" % int(suffix) if suffix.isdigit() else name

    return name, nickname, stats


def main():
    log("=" * 56)
    log("🤖 百度贴吧自动签到 · 呆呆面板专用")
    log("=" * 56)

    skip_set = set()
    skip_raw = os.environ.get("Ocn__Tieba_Skip", "")
    if skip_raw:
        skip_set = {s.strip() for s in skip_raw.split(",") if s.strip()}
        log("📌 屏蔽贴吧：%s" % "、".join(sorted(skip_set)))

    delay = max(0, env_int("Ocn__Tieba_Delay", 2))
    max_retry = max(0, env_int("Ocn__Tieba_MaxRetry", 3))
    log("⏱️  固定延时：%d 秒 / 重试上限：%d 次" % (delay, max_retry))

    accounts = scan_accounts()
    if not accounts:
        log("⚠️  未发现任何账号变量（Ocn__Tieba_Cookie__0 起），请先在面板环境变量中配置。")
        push("⚠️ 贴吧签到异常 · 未检测到账号",
             "面板中未发现 Ocn__Tieba_Cookie__0 变量，\n请先在「环境变量」中配置账号后重试。")
        return

    log("👥 检测到 %d 个账号，开始串行处理\n" % len(accounts))

    total_summary = []
    for name, raw in accounts:
        total_summary.append(process_account(name, raw, skip_set, delay, max_retry))

    report, title = build_report(total_summary)
    log("\n" + report)
    push(title, report)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("程序被手动中断")
        sys.exit(0)
    except Exception as e:  # noqa: BLE001
        log("程序运行出错：%s" % e)
        sys.exit(1)
