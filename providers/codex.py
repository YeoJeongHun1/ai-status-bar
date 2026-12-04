"""
Codex 제공자 — ChatGPT 구독(Plus/Pro/Team)으로 쓰는 OpenAI Codex CLI 의 5시간 / 주간 사용률.

계정 = Codex 설정 폴더 (기본 %USERPROFILE%\\.codex, 또는 CODEX_HOME). 그 안의 auth.json 을 읽는다.
  auth.json: {"auth_mode": "chatgpt", "tokens": {"id_token", "access_token", "refresh_token", "account_id"}, "last_refresh"}
  - 라벨·플랜·만료는 JWT(id_token / access_token) 의 claim 을 로컬에서 디코드해 얻는다. 서명 검증은 하지 않는다(표시용).
  - auth_mode 가 "apikey" 이거나 tokens 가 없으면(API 키 방식) 사용량 창이 없어 지원하지 않는다.

요청 (5분마다, 읽기 전용):
  GET https://chatgpt.com/backend-api/wham/usage
  Authorization: Bearer <access_token>   ·   ChatGPT-Account-Id: <account_id>
응답에서 읽는 것: rate_limit.primary_window.{used_percent, reset_at, limit_window_seconds} → 5h,
                  rate_limit.secondary_window.{…} → 7d.   (email·user_id 등 나머지는 읽지 않는다)
비공식 엔드포인트(OpenAI 가 문서화하지 않음). 토큰 갱신은 하지 않는다 — Codex CLI 가 한다.
"""
import base64
import json
import os
from datetime import datetime

from . import Provider
from . import http
from version import USER_AGENT

USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
DEFAULT_CODEX_HOME = os.environ.get("CODEX_HOME", os.path.expanduser("~/.codex"))
CLAIM_AUTH = "https://api.openai.com/auth"
CLAIM_PROFILE = "https://api.openai.com/profile"


class Codex(Provider):
    id = "codex"
    name = "Codex (ChatGPT)"
    short = "Codex"
    cred_file = "auth.json"
    usage_page = "https://chatgpt.com/codex/settings/usage"
    supports_official = False
    help_key = "help_codex_body"
    env_var = "CODEX_HOME"
    cli_name = "codex"
    login_args = ("login",)             # `codex login --help` 로 확인 (codex-cli 0.170)
    home_dir_name = ".codex"

    def discover_sources(self):
        """CODEX_HOME + 홈의 .codex* 중 auth.json 이 있는 것. (Orca 의 Codex 다계정 위치는 확인되지 않아 보지 않는다)"""
        found, seen = [], set()
        home = os.path.expanduser("~")
        cands = []
        if os.environ.get("CODEX_HOME"):
            cands.append((os.environ["CODEX_HOME"], "env"))
        try:
            cands += [(os.path.join(home, n), "home") for n in sorted(os.listdir(home)) if n.startswith(".codex")]
        except OSError:
            pass
        for d, src in cands:
            d = os.path.abspath(d)
            key = os.path.normcase(d)
            if key in seen or not os.path.isfile(os.path.join(d, self.cred_file)):
                continue
            seen.add(key)
            found.append((d, src))
        return found

    def identity(self, path):
        """같은 계정 판별 — tokens.account_id(워크스페이스) + JWT 의 chatgpt_user_id(사람). 팀 워크스페이스는 account_id 를
        여러 사람이 공유하므로 둘을 함께 본다. 사람(user id) 클레임이 없으면 None — 워크스페이스만으로는 합치지 않는다."""
        try:
            tok = _tokens(path)
        except Exception:
            return None
        acc = tok.get("account_id")
        user = None
        for jwt in (tok.get("id_token"), tok.get("access_token")):
            a = (_claims(jwt).get(CLAIM_AUTH) or {}) if jwt else {}
            user = a.get("chatgpt_user_id") or a.get("user_id")
            acc = acc or a.get("chatgpt_account_id")
            if user:
                break
        return f"{acc or ''}|{user}" if user else None

    def token_expiry(self, path):
        try:
            exp = _claims(_tokens(path).get("access_token") or "").get("exp")
            return datetime.fromtimestamp(float(exp)) if exp else None
        except Exception:
            return None

    def label(self, path):
        try:
            tok = _tokens(path)
            for jwt in (tok.get("id_token"), tok.get("access_token")):
                email = (_claims(jwt).get(CLAIM_PROFILE) or {}).get("email")
                if email:
                    return email.split("@")[0]
        except Exception:
            pass
        return self.folder_label(path)

    def folder_label(self, path):
        """계정을 모를 때의 이름 — 폴더 이름에서만."""
        name = os.path.basename(os.path.normpath(path))
        return "default" if name == ".codex" else name.lstrip(".").replace("codex-", "") or name

    def info(self, path):
        cp = os.path.join(path, self.cred_file)
        info = {"connected": False, "path": cp, "reason": "", "plan": None, "expires_at": None}
        if not os.path.exists(cp):
            info["reason"] = "err_codex_no_auth"
            return info
        try:
            auth = _load(path)
        except Exception as e:
            info["reason"] = f"err_token_read {e}"
            return info
        tok = auth.get("tokens") or {}
        if auth.get("auth_mode") == "apikey" or not tok.get("access_token"):
            info["reason"] = "err_codex_apikey"
            return info
        c = _claims(tok["access_token"])
        exp = datetime.fromtimestamp(float(c.get("exp") or 0)) if c.get("exp") else None
        plan = ((c.get(CLAIM_AUTH) or {}).get("chatgpt_plan_type") or "").capitalize() or None
        info.update(plan=plan, expires_at=exp, connected=bool(exp and exp > datetime.now()))
        if not info["connected"]:
            info["reason"] = "err_codex_401"
        return info

    def fetch(self, path):
        cp = os.path.join(path, self.cred_file)
        if not os.path.exists(cp):
            raise RuntimeError("err_codex_no_auth")
        auth = _load(path)
        tok = auth.get("tokens") or {}
        if auth.get("auth_mode") == "apikey" or not tok.get("access_token"):
            raise RuntimeError("err_codex_apikey")
        headers = {
            "Authorization": f"Bearer {tok['access_token']}",
            "User-Agent": USER_AGENT,
        }
        if tok.get("account_id"):
            headers["ChatGPT-Account-Id"] = tok["account_id"]
        try:
            return parse(http.get_json(USAGE_URL, headers))  # 리다이렉트 금지·호스트 허용 목록은 http.get_json 이 지킨다
        except RuntimeError as e:
            if str(e) in ("err_401", "err_403"):
                raise RuntimeError("err_codex_401") from None
            raise


def _load(path):
    with open(os.path.join(path, "auth.json"), encoding="utf-8") as f:
        return json.load(f)


def _tokens(path):
    return _load(path).get("tokens") or {}


def _claims(jwt):
    """JWT 본문(claims)만 base64url 디코드. 서명은 보지 않는다 — 표시용이니까."""
    try:
        part = jwt.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part))
    except Exception:
        return {}


def parse(data):
    rl = data.get("rate_limit") or {}
    if not rl:
        raise RuntimeError("err_codex_nodata")

    def window(default_key, d):
        if not d or d.get("used_percent") is None:
            return None
        secs = d.get("limit_window_seconds") or 0
        key = default_key
        if secs:                                    # 창 길이가 바뀌어도 라벨이 따라가게
            key = f"{secs // 86400}d" if secs % 86400 == 0 and secs >= 86400 else f"{secs // 3600}h"
        reset = d.get("reset_at")
        return {"key": key, "pct": float(d["used_percent"]),
                "resets_at": datetime.fromtimestamp(float(reset)) if reset else None}

    windows = [w for w in (window("5h", rl.get("primary_window")), window("7d", rl.get("secondary_window"))) if w]
    return {"windows": windows, "scoped": [], "fetched_at": datetime.now()}
