# -*- coding: utf-8 -*-
"""设置持久化。key 硬约束（docs/KICKOFF.md #6）：只进环境变量，绝不落文件；其余设置落 config.json。

key 的持久化走 Windows 用户环境变量（注册表 HKCU\\Environment，跟 setx 写的是同一个地方）。
全程只有两把本项目专用环境变量：GOUTOU_JEV_API_KEY、GOUTOU_LLM_API_KEY。
读的时候先看进程环境，没有就直接读注册表——IDE 启动时把环境快照拿走了，之后再 Run 继承的还是旧环境，
只靠 os.environ 会「保存了下次打开还是没有」。"""
from __future__ import annotations

import ctypes
import json
import os
import sys  # 只为下面这一处：打包后 __file__ 指向临时解包目录，config.json 得放在 exe 旁边才存得住

from core.providers import CUSTOM, DRAFT_PROVIDERS, JEV_ENV, JEV_PROVIDERS, LEGACY, LLM_ENV, DEEPSEEK_STRATEGY_ENV, OCR_ENV
from app import profiles

_ROOT = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONFIG = os.path.join(_ROOT, "config.json")
_DEFAULT_RELATIONSHIP = "romantic partners"
_DEFAULT_CONTEXT = 10
_DEFAULT_JEV = "openrouter"
_DEFAULT_DRAFT = "deepseek"
STAGES = ("未填写", "初识", "了解中", "暧昧", "约会中", "伴侣", "关系结束")
GOALS = ("自然接话", "主动邀约", "澄清关系", "修复冲突", "减少投入", "结束联系")


def _read(name: str, default=None):
    """读 config.json 里的一个字段；每次都重新读文件，改设置不用重启进程。"""
    try:
        with open(_CONFIG, encoding="utf-8") as f:
            value = json.load(f).get(name)
    except (OSError, ValueError):
        return default
    return default if value is None else value

def relationship() -> str:
    return str(_read("relationship") or _DEFAULT_RELATIONSHIP)

def target_app() -> str:
    """盯哪个聊天应用：wechat（默认，行为与以前完全一致）或 qq（QQNT 主面板内嵌形态）。
    白名单之外的值一律回默认，改坏了 config.json 也不会把采集指到奇怪的东西上。"""
    value = _read("target_app", profiles.WECHAT)
    return value if value in profiles.TARGET_APPS else profiles.WECHAT

def context() -> int:
    """参考上下文条数：起草和判断各看最近多少条消息。3~30，缺失/脏数据一律退默认值。"""
    try:
        n = int(_read("context", _DEFAULT_CONTEXT))
    except (TypeError, ValueError):
        return _DEFAULT_CONTEXT
    return max(3, min(30, n))

def style() -> str:
    """用户自己描述的说话风格（可选，自由文本），只喂给起草模型。默认空 = 只照着最近的消息模仿。"""
    return str(_read("style") or "")

def persona() -> str:
    """自定义人格设定（可选，自由文本），追加进起草的系统提示词。默认空 = 用内置提示词。"""
    return str(_read("persona") or "")

def persona_samples() -> str:
    """示例原话（一行一句），当作「我平时是这么说话的」样本喂给起草模型。"""
    return str(_read("persona_samples") or "")

def use_kb() -> bool:
    """起草时是否参考仓库自带的知识库（44 篇参考资料，按意图挑一篇）。默认开。"""
    return bool(_read("use_kb", True))

def use_kb_user() -> bool:
    """起草时是否检索「我的知识库」目录（用户自己放的专业资料）。默认开。"""
    return bool(_read("use_kb_user", True))

def upload_enabled() -> bool:
    """「传文件」总开关。默认关：关着时 MCP 工具与界面都拒绝，不影响现有链路。"""
    return bool(_read("upload_enabled", False))

def upload_dir() -> str:
    """传文件的目标目录。"""
    return str(_read("upload_dir") or r"C:\AI\goutou\上传")

def upload_max_bytes() -> int:
    """单文件大小上限（字节），默认 50MB。"""
    try:
        value = int(_read("upload_max_bytes", 52428800))
    except (TypeError, ValueError):
        return 52428800
    return value if value > 0 else 52428800

def upload_allowed_ext() -> list:
    """允许的扩展名列表（含点）。空列表 = 任意类型，只受大小上限约束。"""
    raw = _read("upload_allowed_ext", [])
    if isinstance(raw, str):
        raw = [x for x in raw.replace(",", " ").split() if x]
    if not isinstance(raw, list):
        return []
    return [str(x) if str(x).startswith(".") else "." + str(x) for x in raw if str(x).strip()]

def wechat_send_enabled() -> bool:
    """是否允许通过微信把文件发给当前会话。默认关：这是会真的打扰到人的动作。"""
    return bool(_read("wechat_send_enabled", False))

def wechat_file_button_x() -> int:
    """微信输入栏「文件」图标距窗口左边的像素。换版本或改缩放可能要调。"""
    try:
        return int(_read("wechat_file_button_x", 415))
    except (TypeError, ValueError):
        return 415

def wechat_file_button_y_offset() -> int:
    """「文件」图标距窗口底边的像素。"""
    try:
        return int(_read("wechat_file_button_y_offset", 54))
    except (TypeError, ValueError):
        return 54

def use_jwiki() -> bool:
    """检索是否走 Jwiki（配了库就以它为准：它说不够答就不注入）。"""
    return bool(_read("use_jwiki", True))

def jwiki_kb() -> str:
    """Jwiki 知识库目录（含 corpus.json）。留空 = 不走 Jwiki。"""
    return str(_read("jwiki_kb") or "")

def jwiki_tool() -> str:
    """jwiki.mjs 的路径。"""
    return str(_read("jwiki_tool") or r"C:\AI\goutou\vendor\Jwiki\tools\jwiki\jwiki.mjs")

def kb_dir() -> str:
    """「我的知识库」目录；放 .md / .txt 进去就按关键词检索。"""
    return str(_read("kb_dir") or r"C:\AI\goutou\知识库")

def profile_of(title: str) -> dict:
    """Opt-in per-conversation context; never stores a transcript."""
    data = _read("app_profiles", {})
    scoped = data.get(target_app(), {}) if isinstance(data, dict) else {}
    row = scoped.get(title) if isinstance(scoped, dict) else None
    if row is None and target_app() == profiles.WECHAT:
        legacy = _read("profiles", {})
        row = legacy.get(title, {}) if isinstance(legacy, dict) else {}
    if not isinstance(row, dict):
        row = {}
    return {"stage": row.get("stage", "未填写"), "goal": row.get("goal", "自然接话"),
            "background": row.get("background", "")}

def save_profile(title: str, stage: str, goal: str, background: str) -> None:
    if not title or len(title) > 200 or stage not in STAGES or goal not in GOALS or len(background) > 200:
        raise ValueError("请确认会话、阶段和目标；补充背景最多 200 字")
    try:
        with open(_CONFIG, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    app_profiles = data.get("app_profiles", {})
    if not isinstance(app_profiles, dict):
        app_profiles = {}
    scoped = app_profiles.get(target_app(), {})
    if not isinstance(scoped, dict):
        scoped = {}
    scoped[title] = {"stage": stage, "goal": goal, "background": background}
    app_profiles[target_app()] = scoped
    data["app_profiles"] = app_profiles
    with open(_CONFIG, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)

def profile_context(title: str) -> str:
    row = profile_of(title)
    extra = f"关系阶段：{row['stage']}；本轮目标：{row['goal']}"
    if row["background"]:
        extra += f"；补充背景：{row['background']}"
    return relationship() + "；" + extra

def jev_provider() -> str:
    """判断模型走哪家：openrouter（默认）或 typesafe 直连。"""
    v = _read("jev_provider")
    return v if v in JEV_PROVIDERS else _DEFAULT_JEV

def strategy_provider() -> str:
    """Independent strategy route: Jev or official DeepSeek."""
    value = _read("strategy_provider", "jev")
    return value if value in ("jev", "deepseek") else "jev"

def strategy_model() -> str:
    return str(_read("strategy_model") or "deepseek-flash")

def strategy_base_url() -> str:
    """判断/排序的 OpenAI 兼容地址；空 = DeepSeek 官网（api.deepseek.com）。"""
    return str(_read("strategy_base_url") or "")

def strategy_key() -> str:
    return _get_key(DEEPSEEK_STRATEGY_ENV) or (llm_key() if draft_provider() == "deepseek" else "")

def has_strategy_key() -> bool:
    return bool(jev_key()) if strategy_provider() == "jev" else bool(strategy_key())

def jev_model() -> str:
    """判断模型 id；空 = 用该来源的默认模型。"""
    return str(_read("jev_model") or "") or JEV_PROVIDERS[jev_provider()].default

def draft_provider() -> str:
    """起草走哪家（见 core/providers.DRAFT_PROVIDERS）。老配置里的 openrouter/deepseek 照样认。"""
    v = _read("draft_provider")
    return v if v in DRAFT_PROVIDERS else _DEFAULT_DRAFT

def draft_provider_name() -> str:
    return DRAFT_PROVIDERS[draft_provider()].name

def draft_model() -> str:
    """起草模型 id；空 = 用该来源的默认模型（有的来源没有默认，那就得自己选）。"""
    return str(_read("draft_model") or "") or DRAFT_PROVIDERS[draft_provider()].default

def draft_base_url() -> str:
    """自定义来源的 Base URL；其余来源用表里的，这里返回空。"""
    return str(_read("draft_base_url") or "") if draft_provider() in CUSTOM else ""

def reply_target() -> bool:
    """群聊指定回复对象：开了才在界面上选回复给谁、才把对象喂给模型。默认关。"""
    return bool(_read("reply_target", False))

def auto_analyze() -> bool:
    return bool(_read("auto_analyze", False))

def auto_send() -> bool:
    """全自动发送：分析完直接把首选候选填进去并回车。默认关——开了就没有人工确认这一步。"""
    return bool(_read("auto_send", False))

def ocr_provider() -> str:
    value = _read("ocr_provider", "local")
    return value if value in ("local", "deepseek", "openrouter") else "local"

def ocr_model() -> str:
    default = "deepseek-flash" if ocr_provider() == "deepseek" else "openrouter/free"
    return str(_read("ocr_model") or default)

def ocr_key() -> str:
    own = _get_key(OCR_ENV)
    return own or (llm_key() if draft_provider() == ocr_provider() else "")

def thinking() -> bool:
    """起草时是否开思考模式：慢且贵，默认关。只有 DeepSeek / OpenRouter / Anthropic / Gemini 吃它。"""
    return bool(_read("thinking", False))

def check_update() -> bool:
    """启动时要不要去 GitHub 查一次最新版本号：默认开，只出这一次网，设置里能关。"""
    return bool(_read("check_update", True))

def debug_view() -> bool:
    """调试视图：另开一个窗口实时画识别框。默认关，开了子进程才往队列里送帧。"""
    return bool(_read("debug_view", False))

def _read_env(env_name: str) -> str:
    """进程环境优先；没有就读注册表并带进进程环境，之后 core/ 里按 os.environ 读就有了。"""
    v = os.environ.get(env_name, "").strip()
    if not v:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                v = str(winreg.QueryValueEx(k, env_name)[0]).strip()
        except Exception:  # 非 Windows / 没这个值
            v = ""
        if v:
            os.environ[env_name] = v
    return v

def _get_key(env_name: str) -> str:
    """Only read this project's key slots; never inherit keys from upstream apps."""
    return _read_env(env_name)

def _set_key(env_name: str, value: str) -> None:
    """只写进程环境 + HKCU\\Environment，不写任何文件。"""
    os.environ[env_name] = value
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, env_name, 0, winreg.REG_SZ, value)
        # 广播一下，之后新开的终端/进程就能看到；已经开着的 IDE 看不到也无所谓，启动时会读注册表
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
    except Exception:
        pass  # 非 Windows（本机 Mac 开发）走不到，忽略

def jev_key() -> str:
    """判断那把 key，两家来源共用。"""
    return _get_key(JEV_ENV)

def has_jev_key() -> bool:
    return bool(jev_key())

def llm_key() -> str:
    """起草那把 key，所有语言模型来源共用。"""
    return _get_key(LLM_ENV)

def has_llm_key() -> bool:
    return bool(llm_key())

has_key = has_strategy_key

def save(relationship_text: str | None = None, context_n: int | None = None, *,
         jev_provider_text: str | None = None, jev_key_text: str | None = None,
         jev_model_text: str | None = None, draft_provider_text: str | None = None,
         llm_key_text: str | None = None, draft_model_text: str | None = None,
         draft_base_url_text: str | None = None, reply_target_on: bool | None = None,
         style_text: str | None = None, persona_text: str | None = None,
         persona_samples_text: str | None = None, use_kb_on: bool | None = None,
         use_kb_user_on: bool | None = None, kb_dir_text: str | None = None,
         wechat_send_on: bool | None = None,
         upload_enabled_on: bool | None = None, upload_dir_text: str | None = None,
         upload_max_mb: float | None = None, upload_ext_text: str | None = None,
         use_jwiki_on: bool | None = None, jwiki_kb_text: str | None = None,
         jwiki_tool_text: str | None = None,
         thinking_on: bool | None = None,
         check_update_on: bool | None = None, debug_view_on: bool | None = None,
         strategy_provider_text: str | None = None, strategy_model_text: str | None = None,
         strategy_base_url_text: str | None = None, strategy_key_text: str | None = None,
         auto_analyze_on: bool | None = None, auto_send_on: bool | None = None,
         ocr_provider_text: str | None = None, ocr_model_text: str | None = None,
         ocr_key_text: str | None = None, target_app_text: str | None = None) -> None:
    """每个参数为空/None = 保留当前值。两把 key 写进程环境 + HKCU\\Environment，不写任何文件。"""
    jev = jev_provider_text if jev_provider_text in JEV_PROVIDERS else jev_provider()
    draft = draft_provider_text if draft_provider_text in DRAFT_PROVIDERS else draft_provider()
    for env, typed in ((JEV_ENV, jev_key_text), (LLM_ENV, llm_key_text),
                       (DEEPSEEK_STRATEGY_ENV, strategy_key_text), (OCR_ENV, ocr_key_text)):
        if typed:
            _set_key(env, typed)
    n = context() if context_n is None else max(3, min(30, int(context_n)))
    # 空串 = 清掉，None = 原样留着（读原始字段，别读补过默认值的那个）
    keep = lambda new, name: str(_read(name) or "") if new is None else str(new).strip()
    flag = lambda new, now: now() if new is None else bool(new)
    # 整个 dict 必须在 open(..., "w") **之前**拼好：open 一上来就把文件截断，
    # 之后再 _read() 读到的是空文件，None 那几项就不是「保留」而是被清空了。
    data = {
        # 关系为空 = 只改别的开关（调试视图那种单项保存），别把它写没了
        "relationship": relationship_text or relationship(), "context": n,
        "target_app": target_app_text if target_app_text in profiles.TARGET_APPS else target_app(),
        "style": keep(style_text, "style"),
        "persona": keep(persona_text, "persona"),
        "persona_samples": keep(persona_samples_text, "persona_samples"),
        "use_kb": flag(use_kb_on, use_kb),
        "use_kb_user": flag(use_kb_user_on, use_kb_user),
        "kb_dir": keep(kb_dir_text, "kb_dir"),
        "wechat_send_enabled": flag(wechat_send_on, wechat_send_enabled),
        "upload_enabled": flag(upload_enabled_on, upload_enabled),
        "upload_dir": keep(upload_dir_text, "upload_dir"),
        "upload_max_bytes": (int(float(upload_max_mb) * 1048576)
                             if upload_max_mb and float(upload_max_mb) > 0
                             else keep(None, "upload_max_bytes")),
        "upload_allowed_ext": ([x.strip() for x in str(upload_ext_text).replace(",", " ").split() if x.strip()]
                               if upload_ext_text is not None else keep(None, "upload_allowed_ext")),
        "use_jwiki": flag(use_jwiki_on, use_jwiki),
        "jwiki_kb": keep(jwiki_kb_text, "jwiki_kb"),
        "jwiki_tool": keep(jwiki_tool_text, "jwiki_tool"),
        "jev_provider": jev, "jev_model": keep(jev_model_text, "jev_model"),
        "draft_provider": draft, "draft_model": keep(draft_model_text, "draft_model"),
        "draft_base_url": keep(draft_base_url_text, "draft_base_url"),
        "strategy_provider": strategy_provider_text if strategy_provider_text in ("jev", "deepseek") else strategy_provider(),
        "strategy_model": keep(strategy_model_text, "strategy_model"),
        "strategy_base_url": keep(strategy_base_url_text, "strategy_base_url"),
        "ocr_provider": ocr_provider_text if ocr_provider_text in ("local", "deepseek", "openrouter") else ocr_provider(),
        "ocr_model": keep(ocr_model_text, "ocr_model"),
        "reply_target": flag(reply_target_on, reply_target),
        "auto_analyze": flag(auto_analyze_on, auto_analyze),
        "auto_send": flag(auto_send_on, auto_send),
        "thinking": flag(thinking_on, thinking),
        "check_update": flag(check_update_on, check_update),
        "debug_view": flag(debug_view_on, debug_view),
        "profiles": _read("profiles", {}) if isinstance(_read("profiles", {}), dict) else {},
        "app_profiles": _read("app_profiles", {}) if isinstance(_read("app_profiles", {}), dict) else {},
    }
    with open(_CONFIG, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
