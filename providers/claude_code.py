"""
Claude Code 제공자 — Claude 구독(Pro/Max)의 5시간 / 7일 사용률.

계정 = Claude Code 설정 폴더 (기본 %USERPROFILE%\\.claude, 또는 CLAUDE_CONFIG_DIR). 그 안의 .credentials.json 을 읽는다.

자격증명 소스 (플랫폼별)
- 파일: <폴더>/.credentials.json — Windows·Linux. 파일이 있으면 어느 플랫폼이든 이것을 먼저 쓴다.
- macOS 키체인: Claude Code 는 macOS 에서 토큰을 파일 대신 로그인 키체인의 «Claude Code-credentials» 항목에 넣는다.
  파일이 없고 macOS 이면 `security find-generic-password -s "Claude Code-credentials" -w` (Apple 기본 도구, 의존성 없음)
  로 같은 JSON 을 읽는다. 키체인 항목은 사용자당 하나라 **기본 폴더(~/.claude 또는 CLAUDE_CONFIG_DIR)에만** 대응시킨다.
  처음엔 macOS 가 «허용/항상 허용» 다이얼로그를 띄울 수 있다 — 그동안은 err_keychain_prompt, 거부하면 err_keychain_denied,
  항목이 없으면 err_no_token. 토큰은 여기서도 요청 헤더에만 쓰고 어디에도 남기지 않는다.

두 가지 데이터 원본
- API 모드: GET https://api.anthropic.com/api/oauth/usage (비공식·문서화 안 됨) 를 5분마다.
- 공식 모드: Claude Code 상태줄이 공식으로 넘겨주는 rate_limits 만 읽는다 (네트워크 0).
    Claude Code ──(상태줄 JSON, stdin)──▶ statusline_export.ps1 ──▶ %LOCALAPPDATA%\\AIStatusBar\\official\\<key>.json
                                                    └──(원래 상태줄 명령이 있으면 그대로 파이프)──▶ 화면
  key = 설정 폴더 경로 normcase(소문자·끝 구분자 제거) 의 UTF-8 SHA-1 앞 12자 — ps1 과 같은 규칙.
  export 파일에는 rate_limits·모델명·saved_at 만 남긴다 (cwd·transcript_path·session_id 등 상태줄 JSON 의 나머지는 버린다).
  «상태줄 연결 해제» 는 원래 statusLine 을 복원하고 보관본·export 파일을 지운다.
  «상태줄 연결 설치» 는 그 폴더의 settings.json 을 백업(settings.json.bak-aistatusbar)한 뒤 statusLine 을 export 스크립트로
  바꾸고, 원래 statusLine 은 이 앱 폴더(official/<key>.original.json)에 보관한다 — Claude Code 의 settings.json 에
  낯선 키를 넣지 않기 위해서다(스키마가 거부하는 값이 있으면 Claude Code 가 «Settings Error» 를 띄운다).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from . import Provider
from . import http
from version import USER_AGENT

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
DEFAULT_CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR", os.path.expanduser("~/.claude"))
IS_MAC = sys.platform == "darwin"
if IS_MAC:
    OFFICIAL_DIR = os.path.join(os.path.expanduser("~/Library/Application Support"), "AIStatusBar", "official")
else:
    OFFICIAL_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "AIStatusBar", "official")
STALE_AFTER_SEC = 600          # 이보다 오래된 상태줄 데이터는 흐리게 + «N분 전»
PS1_NAME = "statusline_export.ps1"
SH_NAME = "statusline_export.sh"            # macOS 판 export 스크립트 (zsh)
KEYCHAIN_SERVICE = "Claude Code-credentials"   # macOS: Claude Code 가 토큰을 넣는 키체인 항목의 서비스 이름
KEYCHAIN_TIMEOUT_SEC = 90                   # «허용» 다이얼로그가 떠 있는 동안 기다리는 시간 — 넘기면 err_keychain_prompt
BACKUP_SUFFIX = ".bak-aistatusbar"


class ClaudeCode(Provider):
    id = "claude_code"
    name = "Claude Code"
    short = "Claude"
    cred_file = ".credentials.json"
    usage_page = "https://claude.ai/settings/usage"
    supports_official = True
    help_key = "help_claude_body"
    env_var = "CLAUDE_CONFIG_DIR"
    cli_name = "claude"
    login_args = ("auth", "login")      # `claude auth login --help` 로 확인 (Claude Code 2.1.x)
    home_dir_name = ".claude"           # 기본 폴더는 계정 정보를 홈의 .claude.json 에 쓴다 — 환경변수를 주면 폴더 안에 쓴다

    # --- 계정 ---
    def discover_sources(self):
        """CLAUDE_CONFIG_DIR + 홈의 .claude* + Orca 계정 프로필(orca/claude-profiles/*/home) 중 .credentials.json 이 있는 것.
        macOS 는 파일이 없어도 키체인 항목이 있으면 기본 폴더 하나를 더 찾는다 (항목 존재만 확인 — 다이얼로그 없음)."""
        found, seen = [], set()
        home = os.path.expanduser("~")
        cands = []
        if os.environ.get("CLAUDE_CONFIG_DIR"):
            cands.append((os.environ["CLAUDE_CONFIG_DIR"], "env"))
        try:
            cands += [(os.path.join(home, n), "home") for n in sorted(os.listdir(home)) if n.startswith(".claude")]
        except OSError:
            pass
        cands += [(d, "orca") for d in orca_profile_homes()]
        for d, src in cands:
            d = os.path.abspath(d)
            key = os.path.normcase(d)
            if key in seen or not os.path.isfile(os.path.join(d, self.cred_file)):
                continue
            seen.add(key)
            found.append((d, src))
        if IS_MAC:
            d = os.path.abspath(DEFAULT_CONFIG_DIR)
            if os.path.normcase(d) not in seen and keychain_item_exists():
                found.insert(0, (d, "keychain"))
        return found

    def _account_json_candidates(self, path):
        home = os.path.expanduser("~")
        candidates = [os.path.join(path, ".claude.json")]
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.join(home, ".claude")):
            candidates.append(os.path.join(home, ".claude.json"))   # 기본 폴더는 홈에 .claude.json 이 있다
        return candidates

    def _oauth_account(self, path):
        for p in self._account_json_candidates(path):
            try:
                with open(p, encoding="utf-8") as f:
                    oa = json.load(f).get("oauthAccount") or {}
                if isinstance(oa, dict) and oa:
                    return oa
            except Exception:
                pass
        return {}

    def label(self, path):
        """로그인 때 저장되는 .claude.json 의 oauthAccount.emailAddress 앞부분. 없으면 폴더 이름 (Orca 프로필은 orca-<id 앞 6자>)."""
        email = self._oauth_account(path).get("emailAddress")
        if email:
            return str(email).split("@")[0]
        return self.folder_label(path)

    def folder_label(self, path):
        """계정을 모를 때의 이름 — 폴더에서만 (Orca 프로필은 orca-<id 앞 6자>)."""
        orca = orca_profile_id(path)
        if orca:
            return "orca-" + orca[:6]
        name = os.path.basename(os.path.normpath(path))
        return "default" if name == ".claude" else name.lstrip(".").replace("claude-", "") or name

    def identity(self, path):
        """같은 계정 판별 — .claude.json oauthAccount 의 accountUuid + organizationUuid (같은 사람이라도 조직이 다르면 다른 계정).
        없으면 .credentials.json 의 같은 두 필드(최신 Claude Code 가 함께 저장). 키체인은 보지 않는다(다이얼로그 방지)."""
        oa = self._oauth_account(path)
        acc, org = oa.get("accountUuid"), oa.get("organizationUuid")
        if not acc:
            try:
                with open(os.path.join(path, self.cred_file), encoding="utf-8") as f:
                    o = json.load(f).get("claudeAiOauth") or {}
                acc, org = o.get("accountUuid"), o.get("organizationUuid")
            except Exception:
                return None
        return f"{acc}|{org or ''}" if acc else None

    def token_expiry(self, path):
        """.credentials.json 의 expiresAt (파일만 — 키체인은 읽지 않는다). 모르면 None."""
        try:
            with open(os.path.join(path, self.cred_file), encoding="utf-8") as f:
                ms = (json.load(f).get("claudeAiOauth") or {}).get("expiresAt")
            return datetime.fromtimestamp(float(ms) / 1000) if ms else None
        except Exception:
            return None

    def info(self, path):
        cp = os.path.join(path, self.cred_file)
        info = {"connected": False, "path": cp, "reason": "", "plan": None, "expires_at": None}
        try:
            oauth = read_oauth(path)
        except RuntimeError as e:
            info["reason"] = str(e)
            return info
        except Exception as e:
            info["reason"] = f"err_token_read {e}"
            return info
        if not os.path.exists(cp):
            info["path"] = "keychain:" + KEYCHAIN_SERVICE      # macOS 키체인에서 읽었다
        exp = datetime.fromtimestamp((oauth.get("expiresAt") or 0) / 1000)
        plan = (oauth.get("subscriptionType") or "").capitalize()
        if oauth.get("rateLimitTier"):
            plan += f" ({oauth['rateLimitTier']})"
        info.update(plan=plan.strip() or None, expires_at=exp, connected=exp > datetime.now())
        if not info["connected"]:
            info["reason"] = "err_token_expired"
        return info

    # --- API 모드 ---
    def fetch(self, path):
        oauth = read_oauth(path)
        token, expires_at = oauth["accessToken"], oauth.get("expiresAt", 0)
        if expires_at and expires_at / 1000 < datetime.now().timestamp():
            raise RuntimeError("err_token_expired")
        headers = {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        return parse(http.get_json(USAGE_URL, headers))     # 리다이렉트 금지·호스트 허용 목록은 http.get_json 이 지킨다

    # --- 공식 모드 ---
    def fetch_official(self, path):
        return read_official(path)


# ---------- Orca 계정 프로필 ----------
# Orca(데스크톱 앱)는 Claude 계정을 프로필마다 폴더 하나로 둔다: <orca>/claude-profiles/<id>/home/ (= CLAUDE_CONFIG_DIR).
# 이 앱은 그 폴더를 «읽기만» 한다 — Orca 의 profile.json 도, 활성 계정 전환도 건드리지 않는다.

def orca_root():
    """Windows: %APPDATA%\\orca · macOS: ~/Library/Application Support/orca. (테스트가 바꿔 끼운다)"""
    if IS_MAC:
        return os.path.join(os.path.expanduser("~/Library/Application Support"), "orca")
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "orca")


def orca_profile_homes():
    base = os.path.join(orca_root(), "claude-profiles")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    return [os.path.join(base, n, "home") for n in names if os.path.isdir(os.path.join(base, n, "home"))]


def orca_profile_id(path):
    """path 가 <orca>/claude-profiles/<id>/home 이면 <id>, 아니면 None."""
    p = os.path.normcase(os.path.abspath(path)).rstrip("\\/")
    base = os.path.normcase(os.path.abspath(os.path.join(orca_root(), "claude-profiles")))
    parent, leaf = os.path.split(p)
    if leaf != "home" or os.path.dirname(parent) != base:
        return None
    return os.path.basename(parent) or None


# ---------- 자격증명 소스: 파일 → (macOS) 키체인 ----------

def _is_default_dir(path):
    return os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(DEFAULT_CONFIG_DIR))


def read_oauth(path):
    """<path>/.credentials.json 의 claudeAiOauth. 파일이 없으면 macOS 에서는 기본 폴더에 한해 키체인을 읽는다.
    오류는 i18n 키(err_no_token / err_token_read <이유> / err_keychain_prompt / err_keychain_denied / err_keychain_read <이유>)."""
    cp = os.path.join(path, ClaudeCode.cred_file)
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as f:
            return json.load(f)["claudeAiOauth"]
    if IS_MAC and _is_default_dir(path):
        return read_keychain_oauth()
    raise RuntimeError("err_no_token")


def _security(args, timeout):
    """`security` 호출 — 어디서 부르든 같은 인자·같은 예외 처리. (테스트가 이 함수를 대신 끼운다)"""
    return subprocess.run(["/usr/bin/security"] + list(args), capture_output=True, text=True, timeout=timeout)


def keychain_item_exists(service=KEYCHAIN_SERVICE):
    """항목의 메타데이터만 조회(-w 없음) — 비밀 값을 읽지 않으므로 «허용» 다이얼로그가 뜨지 않는다."""
    try:
        return _security(["find-generic-password", "-s", service], timeout=10).returncode == 0
    except Exception:
        return False


def read_keychain_oauth(service=KEYCHAIN_SERVICE):
    """키체인 항목의 비밀 값(Claude Code 가 저장한 .credentials.json 과 같은 JSON) → claudeAiOauth.
    security 종료 코드: 0 성공 · 44 항목 없음 · 128 사용자가 거부(errSecUserCanceled) · 그 외 err_keychain_read."""
    try:
        r = _security(["find-generic-password", "-s", service, "-w"], timeout=KEYCHAIN_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise RuntimeError("err_keychain_prompt") from None      # 다이얼로그에서 아직 아무것도 안 눌렀다
    except Exception as e:
        raise RuntimeError(f"err_keychain_read {type(e).__name__}") from None
    if r.returncode == 44 or "could not be found" in (r.stderr or ""):
        raise RuntimeError("err_no_token")
    if r.returncode == 128 or "User canceled" in (r.stderr or "") or "not allowed" in (r.stderr or ""):
        raise RuntimeError("err_keychain_denied")
    if r.returncode != 0:
        raise RuntimeError(f"err_keychain_read rc={r.returncode}")   # stderr 는 남기지 않는다 (경로·계정명이 섞일 수 있다)
    try:
        return json.loads(r.stdout)["claudeAiOauth"]
    except Exception as e:
        raise RuntimeError(f"err_token_read {type(e).__name__}") from None


def parse(data):
    """응답에서 화면에 필요한 것만 뽑는다."""
    def window(key, d):
        if not d:
            return None
        return {"key": key, "pct": float(d.get("utilization") or 0), "resets_at": to_local(d.get("resets_at"))}

    windows = [w for w in (window("5h", data.get("five_hour")), window("7d", data.get("seven_day"))) if w]
    scoped = []
    for lim in data.get("limits") or []:
        if lim.get("kind") == "weekly_scoped":
            model = ((lim.get("scope") or {}).get("model") or {}).get("display_name") or "?"
            scoped.append({"model": model, "pct": float(lim.get("percent") or 0)})
    return {"windows": windows, "scoped": scoped, "fetched_at": datetime.now()}


def to_local(iso):
    if not iso:
        return None
    iso = str(iso)
    if iso.endswith("Z"):                     # Python 3.10 이하의 fromisoformat 은 'Z' 를 못 읽는다
        iso = iso[:-1] + "+00:00"
    return datetime.fromisoformat(iso).astimezone()


# ---------- 공식 모드: 상태줄 export 파일 ----------

def official_key(config_dir):
    norm = os.path.normcase(os.path.abspath(config_dir)).rstrip("\\/")
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def official_path(config_dir):
    return os.path.join(OFFICIAL_DIR, official_key(config_dir) + ".json")


def original_path(config_dir):
    return os.path.join(OFFICIAL_DIR, official_key(config_dir) + ".original.json")


def read_official(config_dir):
    """상태줄 export 파일 → usage + saved_at. 없으면 err_official_missing, rate_limits 가 아직 없으면 err_official_nodata."""
    path = official_path(config_dir)
    if not os.path.isfile(path):
        raise RuntimeError("err_official_missing")
    with open(path, encoding="utf-8") as f:
        wrapper = json.load(f)
    saved_at = datetime.fromtimestamp(float(wrapper.get("saved_at") or 0))
    # v1.2 부터 export 파일은 {"saved_at", "model", "rate_limits"} 만. (v1.1 의 "statusline" 전체 저장 파일도 읽는다)
    rl = wrapper.get("rate_limits") or (wrapper.get("statusline") or {}).get("rate_limits") or {}
    if not rl:
        raise RuntimeError("err_official_nodata")

    def window(key, d):
        if not d or d.get("used_percentage") is None:
            return None
        resets = d.get("resets_at")
        return {"key": key, "pct": float(d["used_percentage"]),
                "resets_at": datetime.fromtimestamp(float(resets)) if resets else None}

    windows = [w for w in (window("5h", rl.get("five_hour")), window("7d", rl.get("seven_day"))) if w]
    return {"windows": windows, "scoped": [], "fetched_at": saved_at}, saved_at


# ---------- 상태줄 연결 설치 / 해제 (계정 폴더의 settings.json) ----------

def settings_path(config_dir):
    return os.path.join(config_dir, "settings.json")


def backup_path(config_dir):
    return settings_path(config_dir) + BACKUP_SUFFIX


def export_command(script_path):
    """statusLine 명령. .ps1 → Windows PowerShell, .sh → macOS zsh (둘 다 경로를 따옴표로 감싼 인자 하나)."""
    if str(script_path).endswith(".sh"):
        return f'/bin/zsh "{script_path}"'
    return f'powershell -NoProfile -ExecutionPolicy Bypass -File "{script_path}"'


def _load(path):
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _is_ours(command):
    return PS1_NAME in str(command) or SH_NAME in str(command)


def statusline_installed(config_dir):
    sl = _load(settings_path(config_dir)).get("statusLine") or {}
    return _is_ours(sl.get("command", ""))


def statusline_install(config_dir, ps1_path):
    """settings.json 백업 → statusLine 을 export 스크립트로 → 원래 statusLine 은 official/<key>.original.json 에."""
    sp = settings_path(config_dir)
    data = _load(sp)
    if os.path.isfile(sp):
        shutil.copy2(sp, backup_path(config_dir))
    original = data.get("statusLine")
    if original and _is_ours(original.get("command", "")):
        original = None                     # 이미 우리 것 — 원본은 보관본 그대로
    else:
        os.makedirs(OFFICIAL_DIR, exist_ok=True)
        _save(original_path(config_dir), {"config_dir": config_dir, "original_statusLine": original})
    data["statusLine"] = {"type": "command", "command": export_command(ps1_path)}
    os.makedirs(config_dir, exist_ok=True)
    _save(sp, data)
    return backup_path(config_dir)


def statusline_uninstall(config_dir):
    """원래 statusLine 복원(없었으면 키 제거) + 보관본·export 파일 삭제."""
    sp = settings_path(config_dir)
    data = _load(sp)
    original = None
    op = original_path(config_dir)
    if os.path.isfile(op):
        with open(op, encoding="utf-8") as f:
            original = json.load(f).get("original_statusLine")
    if original:
        data["statusLine"] = original
    else:
        data.pop("statusLine", None)
    _save(sp, data)
    for leftover in (op, official_path(config_dir)):        # 보관본 + export 파일(사용량 값)도 지운다
        if os.path.isfile(leftover):
            os.remove(leftover)


def unlink_all(config_dirs):
    """--unlink-statusline: 연결된 계정 폴더 전부 해제. 해제한 폴더 목록을 돌려준다."""
    done = []
    for d in config_dirs:
        try:
            if statusline_installed(d):
                statusline_uninstall(d)
                done.append(d)
        except Exception:
            pass
    return done
