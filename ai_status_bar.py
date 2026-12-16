"""
AI Status Bar — Windows 작업 표시줄의 **빈 공간**에 AI 구독 사용량(5시간 / 주간 한도)을 상시 표시한다.
제공자: Claude Code · Codex (ChatGPT). 제공자 = providers/ 의 모듈 하나, 계정 = 그 CLI 의 로그인 폴더 하나.

    Claude work   5h ▬▬▬░░░░░ 23% ↺12:09   │  Codex work   5h ▬░░░░░░░ 4% ↺17:10
                  7d ▬▬▬▬▬░░░ 66% ↺09/01     │               7d ▬▬░░░░░░ 12% ↺09/03

- 배경 투명(글자·막대만 그려지고 나머지는 클릭도 아래로 통과). 빈 공간을 실측해 가장 왼쪽 빈 곳에 놓는다.
- 우리 창은 캡처에서 제외(WDA_EXCLUDEFROMCAPTURE)돼 재측정 때 숨기지 않는다 → 깜빡이지 않는다.
- 전체화면 앱이 앞에 있으면 숨긴다. 트레이 '^' 안에 아이콘(설정·새로고침·종료). 작업 표시줄 버튼은 없다.
- 항목(entry) = 제공자 × 계정. 표시 방식: 모두 동시에 / 클릭으로 전환 / 자동 슬라이드 / 하나 고정.
- 바에는 «필요한 정보만»: 5h/7d 막대·%·리셋 시각. 서비스·계정·플랜·마지막 조회는 **마우스를 올리면 툴팁** 으로.
- 스타일: 계정 라벨 on/off(기본 off), 막대 «자동/막대+숫자/숫자만», 라벨 색. 설정 창에 라이브 미리보기 + 프리셋.
- 데이터 원본: 비공식 API (5분마다) / 공식 모드 (Claude Code 상태줄 데이터만, 네트워크 0).
- 다국어: ko · en · ja · pt-BR · es (i18n.py). 설정은 %LOCALAPPDATA%\\AIStatusBar\\settings.json.

실행:  pythonw ai_status_bar.py        필요 패키지: pillow · pystray · pywin32 (exe 는 아무것도 필요 없음)
"""
import json
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import colorchooser, filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import accounts as acc                                                    # noqa: E402
import applog                                                             # noqa: E402
import bar_model as bm                                                    # noqa: E402
import layout                                                             # noqa: E402
import polling                                                            # noqa: E402
import taskbar as tb                                                      # noqa: E402
from i18n import LANG_NAMES, SUPPORTED, set_language, t, tr_error         # noqa: E402
from providers import all_providers, color_for, draw_icon, fmt_reset, get as get_provider, summary  # noqa: E402
from providers import claude_code as cc                                   # noqa: E402
from version import __version__                                           # noqa: E402

APP_TITLE = "AI Status Bar"
APP_NAME = "AIStatusBar"                          # exe 이름 · 설정 폴더 이름
REPO_URL = "https://github.com/YeoJeongHun1/ai-status-bar"
README_URL = REPO_URL + "#readme"
SUPPORT_URL = "https://github.com/sponsors/YeoJeongHun1"

# API 모드 조회 주기 — 환경변수로 줄일 수 있지만 60초 밑으로는 못 내린다 (0·음수·문자면 300). 비공식 API 에 남의 토큰으로 폭주하지 않게.
POLL_SEC = polling.clamp_poll_sec(os.environ.get("AI_STATUS_BAR_POLL_SEC"))
OFFICIAL_POLL_SEC = 30                                            # 공식 모드는 로컬 파일만 읽으므로 자주 봐도 된다
OVERFLOW_SLACK = 40                                               # 자동 조절에서 «모두 동시에» 로 복귀하려면 이만큼(px) 여유가 있어야 한다 (경계 진동 방지)
OVERFLOW_NOTIFY_GAP_SEC = 600                                     # 자동 조절 알림은 마지막 알림 후 10분 안엔 다시 띄우지 않는다
ALERT_STEPS = (80, 95)
MARGIN = 16             # 빈 구간 양끝에서 띄우는 여백(px, DPI 배율 전 기준)
REMEASURE_SEC = 20      # 아무 변화 없어도 이 주기로 다시 잰다 (위젯 문구가 길어지는 것 등 — 캡처 제외라 깜빡임 없음)
EDGE_MARGIN = 28        # 빈 구간이 화면 왼쪽 가장자리 블록(위젯·시작 버튼) 바로 뒤일 때의 왼쪽 여백
RIGHT_MARGIN = 20       # 다음 내용 앞 여백
EDGE_BAND = 24          # 우리 창 양끝 몇 px 열을 «밑에 뭐가 들어왔나» 감시할지 (창 밑이 비쳐 찍히는 빌드용)
OUTER_BAND = 10         # 우리 창 «바깥» 양옆 몇 px 에 내용이 들어오면 침입으로 볼지 (여백 MARGIN·RIGHT_MARGIN 보다 작아야 한다)
SETTLE_CONFIRM_MS = 3000  # 재측정 결과가 지금 자리와 다르면 이만큼 뒤 한 번 더 재서 같을 때만 옮긴다
HOVER_GUARD_MS = 250    # 호버 중엔 이 주기로 «실제 커서가 아직 바 위인가» 를 재확인해 카드를 닫는다 (Leave 누락 안전망)
POPUP_SEC = 12          # 상세 팝업 자동 닫힘
FETCH_PACE_SEC = 0.5    # 한 번의 조회에서 계정과 계정 사이 쉬는 시간 — 계정이 많아도 요청이 한꺼번에 몰리지 않게
LOGIN_WATCH_MS = 1000   # «계정 추가»·«다시 로그인» 뒤 로그인 파일이 생겼는지 보는 주기
LOGIN_WATCH_MAX_SEC = 20 * 60   # 이만큼 지나도 안 끝나면 지켜보기를 그만둔다 (터미널은 닫지 않는다)

FROZEN = getattr(sys, "frozen", False)
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ICON_PATH = os.path.join(BASE_DIR, "app.ico")
PS1_PATH = os.path.join(BASE_DIR, "statusline_export.ps1")
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
CONFIG_DIR = os.path.join(LOCALAPPDATA, APP_NAME)
SETTINGS_PATH = os.path.join(CONFIG_DIR, "settings.json")
OLD_SETTINGS_PATH = os.path.join(LOCALAPPDATA, "ClaudeStatusBar", "settings.json")   # 이전 이름(Claude Status Bar)에서 이전
STARTUP_DIR = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")
STARTUP_LNK = os.path.join(STARTUP_DIR, "AI Status Bar.lnk")
OLD_STARTUP_LNK = os.path.join(STARTUP_DIR, "Claude Status Bar.lnk")
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))   # 풀어 둔 그 자리
MODES = ("all", "click", "slide", "fixed")
BAR_STYLES = ("auto", "bars", "numbers")
PLACEMENTS = ("left", "auto")                 # left = 위젯/시작 버튼 뒤 첫 빈 공간에 고정 / auto = 들어가는 가장 왼쪽 빈 공간
OVERFLOW_POLICIES = ("slide", "numbers", "collapse")   # «모두 동시에» 가 안 들어갈 때
INDICATORS = ("dots", "arrow", "none")        # 클릭 전환·슬라이드 모드의 전환 표시: 왼쪽 페이지 점 / 왼쪽 ⇄ / 없음(항목 클릭만)
DEFAULT_SETTINGS = {
    "entries": [],               # [{"provider", "path", "label", "enabled", "windows": {"5h": True, "7d": True},
                                 #   "alt_paths": [같은 계정의 다른 폴더], "acct": 계정 해시(accounts.acct_id)}]
    "bar": json.loads(json.dumps(bm.DEFAULT_BAR)),   # 바 구성: 블록(열) → 줄(1~3) — bar_model.py
    "display_mode": "all",       # all = 모두 동시에 / click = 클릭으로 전환 / slide = 자동 슬라이드 / fixed = 하나 고정
    "slide_sec": 30,
    "fixed_entry": "",           # "provider|path"
    "show_scoped": True,         # 모델별 한도 (Claude: Fable 등)
    "style": {"label": False, "bars": "auto", "label_color": ""},
    "placement": "left",
    "overflow_policy": "slide",
    "switch_indicator": "dots",
    "language": "auto",
    "data_source": "api",        # api = 비공식 API / official = 상태줄 데이터만 (네트워크 0)
    "official_hide_unsupported": True,
    "seen_providers": [],        # 자동 탐색을 한 번 돌린 제공자 — 새 제공자가 추가되면 그것만 한 번 더 탐색한다
    "discovered": [],            # 탐색이 한 번이라도 내놓은 폴더("provider|정규화 경로") — 지운 계정을 다시 붙이지 않는다
    "view_mode": "all",          # all = 켜 둔 계정 모두 / switch = 서비스마다 «활성» 계정 하나만 (전환) — accounts.shown_entries
    "active": {},                # switch 일 때 서비스별 활성 항목 {제공자 id: "provider|path"}
    "dismissed": [],             # 사용자가 삭제한 계정(폴더·계정 해시) — «다시 탐색» 이 되살리지 않는다. accounts.dismiss
    "names": {},                 # 직접 입력한 표시 이름 {계정 해시(또는 dir:폴더 해시): 이름} — 없으면 계정 ID. accounts.py
}
PROVIDERS = all_providers()


def entry_key(e):
    return f"{e['provider']}|{e['path']}"


# ---------- 설정 ----------

def load_settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    raw = None
    for path in (SETTINGS_PATH, OLD_SETTINGS_PATH):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            break
        except Exception:
            continue
    if not raw:
        return s
    if raw.get("display_mode") in MODES:
        s["display_mode"] = raw["display_mode"]
    elif raw.get("display_mode") == "cycle":                 # 이전 이름의 «한 계정씩»
        s["display_mode"] = "slide" if raw.get("cycle_on") else "click"
    for src in ("slide_sec", "cycle_sec"):
        if isinstance(raw.get(src), (int, float)):
            s["slide_sec"] = max(5, min(3600, int(raw[src])))
            break
    if isinstance(raw.get("fixed_entry"), str):
        s["fixed_entry"] = raw["fixed_entry"]
    if "show_scoped" in raw:
        s["show_scoped"] = bool(raw["show_scoped"])
    st = raw.get("style") or {}
    s["style"]["label"] = bool(st.get("label", False))          # v1.0 의 badge/mark 키는 버린다 (마크는 더 쓰지 않는다)
    if st.get("bars") in BAR_STYLES:
        s["style"]["bars"] = st["bars"]
    v = st.get("label_color") or ""
    s["style"]["label_color"] = v if isinstance(v, str) and v.startswith("#") and len(v) == 7 else ""
    if raw.get("placement") in PLACEMENTS:
        s["placement"] = raw["placement"]
    if raw.get("overflow_policy") in OVERFLOW_POLICIES:
        s["overflow_policy"] = raw["overflow_policy"]
    if raw.get("switch_indicator") in INDICATORS:
        s["switch_indicator"] = raw["switch_indicator"]
    if raw.get("language") in ("auto",) + SUPPORTED:
        s["language"] = raw["language"]
    if raw.get("data_source") in ("api", "official"):
        s["data_source"] = raw["data_source"]
    if "official_hide_unsupported" in raw:
        s["official_hide_unsupported"] = bool(raw["official_hide_unsupported"])
    s["seen_providers"] = [x for x in (raw.get("seen_providers") or []) if isinstance(x, str)]
    entries = []
    old_windows = {"5h": bool(raw.get("show_5h", True)), "7d": bool(raw.get("show_7d", True))}
    for a in raw.get("entries") or []:
        if isinstance(a, dict) and a.get("path") and get_provider(a.get("provider", "")):
            wins = a.get("windows") if isinstance(a.get("windows"), dict) else {}
            entries.append({"provider": a["provider"], "path": str(a["path"]),
                            "label": str(a.get("label") or get_provider(a["provider"]).label(a["path"])),
                            "enabled": bool(a.get("enabled", True)),
                            "windows": {k: bool(v) for k, v in wins.items()}, **acc.entry_extras(a)})
    for a in raw.get("accounts") or []:                      # 이전 이름의 계정 목록 → Claude Code 항목
        if isinstance(a, dict) and a.get("path"):
            entries.append({"provider": "claude_code", "path": str(a["path"]),
                            "label": str(a.get("label") or get_provider("claude_code").label(a["path"])),
                            "enabled": bool(a.get("enabled", True)), "windows": dict(old_windows),
                            "alt_paths": [], "acct": ""})
    s["entries"] = entries
    # 바 구성 — 이 키가 없는 이전 판 설정은 «auto»(계정마다 블록 하나 = 이전과 같은 화면)
    s["bar"] = bm.drop_accounts(bm.sanitize_bar(raw.get("bar")), {entry_key(e) for e in entries})
    s["discovered"] = acc.sanitize_discovered(raw.get("discovered"))
    s["view_mode"] = acc.sanitize_view_mode(raw.get("view_mode"))
    s["active"] = acc.sanitize_active(raw.get("active"))
    s["dismissed"] = acc.sanitize_dismissed(raw.get("dismissed"))
    s["names"] = acc.sanitize_names(raw.get("names"))        # 이전 판 설정이면 None → StatusBar 시작 때 migrate_names
    return s


def prepare_accounts(settings, providers=None):
    """시작할 때 한 번: (이전 판이면) 표시 이름 이행 → 폴더 계정 바뀜 따라가기 → 표시 이름 다시 계산. 설정이 바뀌었나."""
    providers = providers or PROVIDERS
    changed = False
    if settings.get("names") is None:
        settings["names"] = acc.migrate_names(settings["entries"], providers)
        changed = True
    _, _, moved = acc.follow_accounts(settings["entries"], providers)
    renamed = acc.apply_names(settings["entries"], providers, settings["names"])
    return changed or moved or bool(renamed)


def save_settings(s):
    """원자적으로 쓴다(tmp → replace) — 쓰는 도중 꺼져도 반쪽짜리 설정 파일이 남지 않게."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SETTINGS_PATH)


def effective_bar(settings):
    """그릴 바 구성 — «전환» 모드에서는 사용자 지정 블록 대신 활성 계정마다 자동 블록 (지정 블록이 비활성 계정을 가리켜 사라지지 않게)."""
    bar = settings["bar"]
    return dict(bar, layout="auto") if settings.get("view_mode") == "switch" else bar


def enabled_entries_of(settings):
    """설정 dict 만 보고 켜진 항목을 고른다 — 폴링 스레드용 (미리보기 오버라이드를 절대 읽지 않는다)."""
    out = []
    official = settings["data_source"] == "official"
    for e in settings["entries"]:
        if not e["enabled"]:
            continue
        p = get_provider(e["provider"])
        if not p:
            continue
        if official and not p.supports_official and settings["official_hide_unsupported"]:
            continue
        out.append(e)
    return out


class _ManagedSource:
    """앱이 만든 계정 폴더(<설정 폴더>/accounts/<cli>-…)를 탐색 소스로 — 로그인을 늦게 마쳐도 «다시 탐색» 으로 잡힌다."""

    def __init__(self, provider):
        self.p = provider
        self.id = provider.id

    def __getattr__(self, name):
        return getattr(self.p, name)

    def discover_sources(self):
        out = list(self.p.discover_sources())
        base = acc.accounts_dir(CONFIG_DIR)
        try:
            names = sorted(os.listdir(base))
        except OSError:
            names = []
        for n in names:
            d = os.path.join(base, n)
            if n.startswith(self.p.cli_name + "-") and os.path.isfile(os.path.join(d, self.p.cred_file)):
                out.append((d, "app"))
        return out


def discovery_providers():
    return [_ManagedSource(p) for p in PROVIDERS]


def read_official_any(provider, paths):
    """공식 모드: 같은 계정의 폴더들 중 상태줄 export 가 가장 최근인 것. 하나도 없으면 첫 폴더의 오류."""
    best, first_err = None, None
    for path in paths:
        try:
            got = provider.fetch_official(path)
        except Exception as e:
            first_err = first_err or e
            continue
        if best is None or (got[1] or datetime.min) > (best[1] or datetime.min):
            best = got
    if best is None:
        raise first_err or RuntimeError("err_official_missing")
    return best


def migrate_old_shortcut():
    """이전 이름의 시작프로그램 바로가기가 있으면 지우고 새 이름으로 다시 건다."""
    if os.path.exists(OLD_STARTUP_LNK):
        try:
            os.remove(OLD_STARTUP_LNK)
            set_autostart(True)
        except Exception as e:
            applog.warn("migrate_old_shortcut", e)


# ---------- 위젯 ----------

class StatusBar:
    def __init__(self, install_mode=False):
        self.scale = tb.make_dpi_aware()
        self.settings = load_settings()
        set_language(self.settings["language"])
        # 처음 보는 폴더만 자동으로 붙인다 (같은 계정이면 그 항목의 다른 폴더로). 사용자가 지운 계정은 되살리지 않는다 — accounts.py
        try:
            _, changed = acc.startup_discover(self.settings, discovery_providers())
        except Exception as e:
            changed = False
            applog.warn("startup_discover", e)
        try:                                          # 표시 이름(계정 ID / 직접 입력) 이행 + 폴더 계정 바뀜 따라가기
            changed = prepare_accounts(self.settings) or changed
        except Exception as e:
            self.settings["names"] = self.settings.get("names") or {}
            applog.warn("prepare_accounts", e)
        if changed:
            save_settings(self.settings)
        migrate_old_shortcut()
        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-toolwindow", True)     # 작업 표시줄 버튼("tk")을 만들지 않는다
        self.root.tk.call("tk", "scaling", self.scale * 96 / 72)
        applog.install_crash_handlers(self.root)      # --windowed 빌드에서 사라지던 예외를 logs\error.log 로
        self.data = {}                                # entry key -> {"usage", "error", "last_ok", "saved_at", "next_try"}
        self.load_usage_cache()                       # 마지막 성공 값(디스크) — 만료 계정도 흐리게 + «N시간 전» 으로 보인다
        self._cache_sig = None
        self.logins = []                              # 진행 중인 «계정 추가»·«다시 로그인» 지켜보기
        self.pending_delete = []                      # 저장할 때 지울, 앱이 만든 계정 폴더
        self.backoff = polling.Backoff()              # 계정별 429/5xx/네트워크 오류 지수 백오프
        self.debounce = polling.Debounce()            # 수동 새로고침 연타 흡수 (10초)
        self._refresh_lock = threading.Lock()         # 인플라이트 락 — 조회가 도는 동안 또 시작하지 않는다
        self.last_overflow_notify = None              # 자동 조절 알림 마지막 시각 (10분 안 재알림 금지)
        self.cur = 0                                  # click/slide 모드에서 지금 보이는 항목 번호
        self.cycle_job = None
        self.alerted = {}
        self.popup = None
        self.settings_win = None
        self.help_win = None
        self._ov = None                               # 미리보기용 오버라이드 {"settings","entries","data"}
        self.auto_adjusted = None                     # 빈 공간 부족으로 임시 전환된 정책 ("slide"|"numbers"|"collapse") — 설정 파일은 안 바뀐다
        self.clip_w = None                            # numbers 정책으로 잘라 그릴 때의 폭
        self.mode = "full"
        self.signature = None
        self.gap = (0, 0)
        self.gaps = []
        self.settle = layout.Settle()                  # 한 번 튄 측정으로 자리를 옮기지 않는다 (같은 결과 2연속이어야 채택)
        self.settle_job = None
        self.edge_checked = None                       # 침입 감지로 재측정한 자리 — 같은 자리에서 되풀이 재측정하지 않는다
        self.was_locked = False
        self.hidden_fullscreen = False
        self.bg = (32, 32, 32)
        self.set_palette(self.bg)
        self.calls = queue.Queue()                   # 다른 스레드(조회·트레이) → 메인 루프로 넘기는 일감

        _, top, _, bottom = tb.win_rect(tb.taskbar())
        self.h = bottom - top
        self.canvas = tk.Canvas(self.root, width=10, height=self.h, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self.on_left)
        self.canvas.bind("<Button-3>", self.on_right)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Enter>", self.on_enter)
        self.canvas.bind("<Leave>", self.on_leave)
        self.root.bind("<FocusIn>", lambda ev: (tb.ensure_exstyle(self.hwnd), tb.raise_topmost(self.hwnd)))
        self.hovering = False                          # 마우스가 바 위에 있는 동안 자동 슬라이드를 멈춘다
        self.tooltip = None
        self.tooltip_job = None
        self.tooltip_entry = None
        self.entry_spans = []                          # [(x0, x1, entry)] — 툴팁 히트 테스트용
        self.dots = []                                 # [(x0, x1, index)] — 페이지 점 히트 테스트용
        self.hover_target = None                       # 지금 하이라이트된 히트 다각형 태그
        self.leave_job = None                          # Leave 120ms 유예 (글자 사이 투명 픽셀에서의 연타 흡수)
        self.hover_guard_job = None                    # 호버 안전망 폴링 (HOVER_GUARD_MS)
        self.last_pointer = None                       # (x, x_root, y_root) — 전환 뒤 같은 자리에서 다시 호버
        self.dots_span = None                          # 점 영역 전체 (x0, x1)
        self.mini_tip = None                           # 점 위 한 줄 툴팁
        self._tags = ()
        self.menu = self.build_menu()

        self.root.withdraw()
        self.root.update_idletasks()
        self.hwnd = tb.user32.GetParent(self.root.winfo_id())
        tb.make_toolwindow(self.hwnd)
        self.capture_excluded = tb.exclude_from_capture(self.hwnd)

        self.tray = None
        self.started = False
        self.start_tray()
        self.root.after(200, self.pump)
        if install_mode:
            self.open_settings(install_mode=True)
        else:
            self.start()

    def start(self):
        self.started = True
        self.relayout(force=True)
        self.refresh_async()
        self.schedule_cycle()
        self.root.after(2000, self.watch)
        self.root.after(self.poll_ms(), self.tick)
        self.root.after(REMEASURE_SEC * 1000, self.periodic_measure)

    def cfg(self):
        """그리기에 쓰는 설정 — 미리보기 중이면 폼의 임시 설정."""
        return self._ov["settings"] if self._ov else self.settings

    def display_mode(self):
        """실제로 적용되는 표시 모드 — 빈 공간 부족으로 임시 슬라이드 중이면 slide."""
        S = self.cfg()
        if not self._ov and self.auto_adjusted == "slide" and S["display_mode"] == "all":
            return "slide"
        return S["display_mode"]

    def official(self):
        return self.cfg()["data_source"] == "official"

    def poll_ms(self):
        return (OFFICIAL_POLL_SEC if self.official() else POLL_SEC) * 1000

    def build_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=t("menu_settings"), command=self.open_settings)
        m.add_command(label=t("menu_next"), command=self.next_entry)
        m.add_command(label=t("menu_refresh"), command=lambda: self.refresh_async(manual=True))
        m.add_command(label=t("menu_remeasure"), command=lambda: self.relayout(force=True))
        for p in PROVIDERS:
            m.add_command(label=t("menu_usage_page", name=p.name), command=lambda p=p: webbrowser.open(p.usage_page))
        m.add_separator()
        m.add_command(label=t("menu_readme"), command=lambda: webbrowser.open(README_URL))
        m.add_command(label=t("menu_support"), command=lambda: webbrowser.open(SUPPORT_URL))
        m.add_separator()
        m.add_command(label=t("menu_quit"), command=self.quit)
        return m

    # --- 항목 ---
    def enabled_entries(self, every=False):
        """바에 그릴 항목. every=True 면 «전환» 모드여도 켜 둔 계정 전부 (알림·조회용)."""
        out = []
        S = self.cfg()
        for e in (self._ov["entries"] if self._ov else S["entries"]):
            if not e["enabled"]:
                continue
            p = get_provider(e["provider"])
            if not p:
                continue
            if self.official() and not p.supports_official and S["official_hide_unsupported"]:
                continue
            out.append(e)
        return out if every else acc.shown_entries(out, S.get("view_mode"), S.get("active"), entry_key)

    def entries_by_key(self):
        return {entry_key(e): e for e in (self._ov["entries"] if self._ov else self.cfg()["entries"])}

    def blocks(self):
        """그릴 수 있는 블록 전부 (표시 방식 적용 전). auto = 켜진 계정마다 하나, custom = 사용자가 구성한 것."""
        return bm.blocks_for(effective_bar(self.cfg()), self.enabled_entries(), entry_key)

    def visible_blocks(self):
        """지금 바에 그릴 블록들 — 표시 방식(모두/클릭/슬라이드/고정)은 블록 단위로 돈다."""
        blks = self.blocks()
        if not blks:
            return []
        S = self.cfg()
        mode = self.display_mode()
        if mode == "fixed":
            for b in blks:
                if b["id"] == S["fixed_entry"]:
                    return [b]
            return [blks[0]]
        if mode in ("click", "slide"):
            if self._ov:
                return [blks[0]]
            self.cur %= len(blks)
            return [blks[self.cur]]
        return blks

    def visible_entries(self):
        """지금 보이는 블록들이 가리키는 계정 (트레이 아이콘 등)."""
        by = self.entries_by_key()
        return [by[k] for b in self.visible_blocks() for k in bm.block_accounts(b) if k in by]

    def block_name(self, b):
        return bm.block_name(b, self.entries_by_key(), lambda e: get_provider(e["provider"]).short)

    def switchable(self):
        return self.display_mode() in ("click", "slide") and len(self.blocks()) > 1

    def next_entry(self):
        if self.switchable():
            self.cur = (self.cur + 1) % len(self.blocks())
            self.redraw()
        self.schedule_cycle()

    def redraw(self):
        """전환·호버용 가벼운 경로: 재측정·SetWindowPos(SHOWWINDOW)·deiconify 없이 캔버스만 다시 그리고,
        폭이 바뀌면 크기만 조정한다. 툴팁은 닫고 같은 자리에서 새 항목으로 0.4초 뒤 다시 뜬다."""
        if self.hidden_fullscreen or tb.session_locked():
            return
        need = self.place_and_draw()
        self.canvas.configure(width=need)
        l, _, r, _ = tb.win_rect(self.hwnd)
        if r - l != need:
            tb.resize(self.hwnd, need, self.h)
        tb.ensure_exstyle(self.hwnd)
        self.hide_tooltip()
        self.hide_mini_tip()
        self.tooltip_entry = None
        self.rehover()

    def rehover(self):
        """재측정·전환으로 캔버스를 다시 그린 뒤, 커서 밑 항목의 하이라이트만 복구한다 (툴팁 타이머는 그대로).
        레이아웃이 바뀌었을 수 있으니 «지금 실제 커서» 위치를 기준으로 다시 찾는다."""
        if not self.hovering or self.mode == "collapsed" or not tb.cursor_over(self.hwnd):
            return
        pt = tb.cursor_point()
        l, _, _, _ = tb.win_rect(self.hwnd)
        x = pt[0] - l
        if self.dot_at(x) is not None:
            self.set_hover(None, dots=True)
        else:
            self.set_hover(self.entry_at(x))

    def schedule_cycle(self):
        if self.cycle_job:
            self.root.after_cancel(self.cycle_job)
            self.cycle_job = None
        if self.hovering:                              # 바 위에 마우스가 있으면 정지 — Leave 때 주기 전체를 새로 시작
            return
        if self.display_mode() == "slide" and len(self.blocks()) > 1:
            self.cycle_job = self.root.after(self.settings["slide_sec"] * 1000, self.next_entry)

    # --- 다른 스레드에서 온 일감을 메인 루프에서 처리 ---
    def call_soon(self, fn):
        self.calls.put(fn)

    def pump(self):
        try:
            while True:
                self.calls.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(200, self.pump)

    # --- 트레이 아이콘 ('^' 안) ---
    def start_tray(self):
        try:
            import pystray
        except ImportError:
            return
        M = pystray.MenuItem
        menu = pystray.Menu(
            M(lambda _: self.tray_status(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            M(lambda _: t("menu_settings"), lambda: self.call_soon(self.open_settings), default=True),
            M(lambda _: t("menu_accounts"), pystray.Menu(self.tray_account_items)),
            M(lambda _: t("menu_next"), lambda: self.call_soon(self.next_entry)),
            M(lambda _: t("menu_refresh"), lambda: self.call_soon(lambda: self.refresh_async(manual=True))),
            M(lambda _: t("menu_readme"), lambda: webbrowser.open(README_URL)),
            pystray.Menu.SEPARATOR,
            M(lambda _: t("menu_quit"), lambda: self.call_soon(self.quit)),
        )
        self.tray = pystray.Icon("ai-status-bar", draw_icon(None), APP_TITLE, menu=menu)
        self.tray.run_detached()

    def tray_account_items(self):
        """트레이 «계정 전환» 하위 메뉴 — 서비스별로 켜 둔 계정을 라디오로. 고르면 «전환» 모드가 되어 그 계정만 바에 보인다. (트레이 스레드: 읽기만)"""
        import pystray
        M = pystray.MenuItem
        S = self.settings
        items = []
        for p in PROVIDERS:
            ents = [e for e in S["entries"] if e["provider"] == p.id and e["enabled"]]
            for e in ents:
                items.append(self.tray_account_item(M, p, e))
            if ents:
                items.append(pystray.Menu.SEPARATOR)
        if not items:
            return [M(lambda _: t("tray_no_entries"), None, enabled=False)]
        items.append(M(lambda _: t("view_all_short"), lambda icon, item: self.call_soon(lambda: self.set_view_mode("all")),
                       checked=lambda item: S.get("view_mode") != "switch", radio=True))
        return items

    def tray_account_item(self, M, p, e):
        """pystray 는 (icon, item) 두 인자만 받는 함수를 요구한다 — 기본 인자 람다 대신 클로저."""
        pid, k = p.id, entry_key(e)

        def act(icon, item):
            self.call_soon(lambda: self.set_active(pid, k))

        def checked(item):
            return self.settings.get("view_mode") == "switch" and self.active_of(pid) == k
        return M(f"{p.short} · {e['label']}", act, checked=checked, radio=True)

    def active_of(self, pid):
        ents = [e for e in self.settings["entries"] if e["provider"] == pid and e["enabled"]]
        shown = acc.shown_entries(ents, "switch", self.settings.get("active"), entry_key)
        return entry_key(shown[0]) if shown else ""

    def set_active(self, pid, key):
        """트레이에서 계정 전환 — 전환 모드로 바꾸고 그 서비스의 활성 계정을 key 로. 저장하고 바로 다시 그린다."""
        self.settings["view_mode"] = "switch"
        self.settings["active"] = dict(self.settings.get("active") or {}, **{pid: key})
        self.after_view_change()

    def set_view_mode(self, mode):
        self.settings["view_mode"] = acc.sanitize_view_mode(mode)
        self.after_view_change()

    def after_view_change(self):
        save_settings(self.settings)
        self.cur = 0
        self.relayout(force=True)
        if self.settings_win:                              # 열려 있는 설정 창에도 반영
            self.v_view.set(self.settings["view_mode"])
            for pid, k in (self.settings.get("active") or {}).items():
                if pid in self.active_vars:
                    self.active_vars[pid].set(k)

    def tray_status(self):
        ents = self.enabled_entries()
        if not ents:
            return t("tray_no_entries")
        parts = []
        for e in ents:
            d = self.data.get(entry_key(e)) or {}
            name = f"{get_provider(e['provider']).short} {e['label']}"
            if d.get("error"):
                parts.append(f"{name}: ⚠ {tr_error(d['error'])[:40]}")
            elif d.get("usage"):
                parts.append(f"{name}: {summary(d['usage'])}")
            else:
                parts.append(f"{name}: {t('bar_loading')}")
        return " | ".join(parts)

    def update_tray(self):
        if not self.tray:
            return
        try:
            first = self.visible_entries()[:1]
            d = self.data.get(entry_key(first[0])) if first else None
            self.tray.icon = draw_icon(d and d.get("usage"), error=bool(d and d.get("error")))
            prefix = t("tray_auto_prefix") if self.auto_adjusted else ""
            self.tray.title = f"{prefix}{APP_TITLE} — {self.tray_status()}"[:127]
            self.tray.update_menu()
        except Exception as e:
            applog.warn("update_tray", e)

    # --- 색: 배경 밝기에 따라 글자색을 고른다 (다크/라이트 작업 표시줄 둘 다) ---
    def set_palette(self, bg):
        self.bg = bg
        self.key = "#%02x%02x%02x" % bg
        hb = bg[2] + 1 if bg[2] < 255 else bg[2] - 1
        self.hit = "#%02x%02x%02x" % (bg[0], bg[1], hb)      # 키 색과 1만 다른 «near-key»: 눈엔 투명, 마우스엔 단단
        dark = sum(bg) / 3 < 128
        self.fg = "#f0f0f0" if dark else "#101010"
        self.dim = "#a0a0a0" if dark else "#606060"
        self.track = "#404040" if dark else "#c8c8c8"
        self.line = "#505050" if dark else "#b0b0b0"

    # --- 배치 ---
    def tiers(self, settings=None):
        return {"auto": ("full", "compact", "collapsed"), "bars": ("full", "collapsed"),
                "numbers": ("compact", "collapsed")}[(settings or self.settings)["style"]["bars"]]

    def relayout(self, force=False, settle=False):
        """빈 공간을 (필요하면 다시) 재고, 들어가는 가장 큰 모드로 그린 뒤 그 자리에 놓는다.
        settle=True (주기 재측정·작업 표시줄 변화·조회 뒤): 지금 자리가 새 측정에서도 멀쩡하면, 결과가 달라도 SETTLE_CONFIRM_MS 뒤
        한 번 더 재서 같은 결과일 때만 옮긴다 — 튀는 측정 한 번이 위치·표시 단계·알림을 흔들지 못하게. 자리가 침범당했으면 즉시 옮긴다."""
        if tb.session_locked():
            self.was_locked = True
            return
        if self.hidden_fullscreen:
            return
        sig = tb.taskbar_signature()
        if force or sig != self.signature:
            self.signature = sig
            self.measure(settle)
        need = self.place_and_draw()
        self.canvas.configure(width=need)
        _, top, _, _ = tb.win_rect(tb.taskbar())
        if tb.win_rect(self.hwnd)[0] != self.gap[0]:
            self.close_hover()                         # 바가 옮겨 가면 옛 자리에 붙어 있던 카드도 닫는다
        tb.place(self.hwnd, self.gap[0], top, need, self.h)
        self.root.deiconify()
        if tb.ensure_exstyle(self.hwnd):               # deiconify/-transparentcolor 가 ex-style 을 되돌렸으면 다시
            tb.raise_topmost(self.hwnd)
        self.rehover()

    def own_span(self):
        """지금 화면에 떠 있는 우리 창의 (x0, x1) — 안 떠 있으면 None."""
        if self.root.state() == "withdrawn" or not tb.user32.IsWindowVisible(self.hwnd):
            return None
        l, _, r, _ = tb.win_rect(self.hwnd)
        return (l, r) if r > l else None

    def measure(self, settle):
        """작업 표시줄을 재서 self.gaps(여백 적용된 후보 구간)·배경색을 갱신한다.
        우리 창이 떠 있으면 캡처에 찍힌 «제외 구멍» 은 빈 열로 친다 (tb.hole_columns). 그 구멍 밑은 안 보이므로,
        우리 자리 양옆 OUTER_BAND 까지 내용이 들어와 있으면 한 번만 숨기고 진짜로 다시 잰다."""
        m = int(MARGIN * self.scale)
        min_w = self.px(24) + 2 * m
        own = self.own_span() if self.capture_excluded else None
        if not self.capture_excluded:                # 옛 Windows: 잠깐 숨겨야 우리 자신이 안 찍힌다
            gaps, bg = self.measure_hidden(min_w)
        else:
            gaps, bg = tb.measure_free_gaps(min_width=min_w, own=own)
            if own and not layout.spot_clear(own, gaps, self.px(OUTER_BAND)):
                gaps, bg = self.measure_hidden(min_w)
                own = None                           # 자리가 침범당했다 — 확인 대기 없이 바로 옮긴다
        tb_left = tb.win_rect(tb.taskbar())[0]
        widgets_right = tb.widgets_button_right()          # UIA 로 잡은 위젯 버튼 경계 — 픽셀 결과와 OR
        fixed = []
        for i, (x0, x1) in enumerate(gaps):
            if widgets_right is not None and x0 < widgets_right:
                x0 = widgets_right
                if x1 - x0 < self.px(24):
                    continue
            edge = (i == 0 and x0 > tb_left + 2)            # 화면 왼쪽 가장자리 블록 바로 뒤
            ml = self.px(EDGE_MARGIN) if edge else m
            fixed.append((x0 + ml, x1 - self.px(RIGHT_MARGIN)))
        new = [g for g in fixed if g[1] - g[0] >= self.px(24)]
        verdict = self.settle.offer(self.gaps, new) if (settle and own and self.gaps) else "accept"
        if verdict == "accept":
            self.settle.reset()
            self.gaps = new
        elif verdict == "wait" and not self.settle_job:
            self.settle_job = self.root.after(SETTLE_CONFIRM_MS, self.settle_check)
        self.set_palette(bg)
        self.canvas.configure(bg=self.key)
        self.root.configure(bg=self.key)
        self.root.attributes("-transparentcolor", self.key)

    def measure_hidden(self, min_w):
        self.root.withdraw()
        self.root.update()
        self.root.after(60)
        return tb.measure_free_gaps(min_width=min_w)

    def settle_check(self):
        self.settle_job = None
        if not self.hidden_fullscreen and not self.hovering:
            self.relayout(force=True, settle=True)
        elif self.settle.pending is not None:
            self.settle_job = self.root.after(SETTLE_CONFIRM_MS, self.settle_check)

    def candidate_gaps(self):
        """placement=left 면 첫 빈 공간 하나(다른 빈 공간으로 건너뛰지 않는다), auto 면 전부."""
        if not self.gaps:
            return []
        return self.gaps[:1] if self.settings["placement"] == "left" else list(self.gaps)

    def try_fit(self, modes, slack=0):
        """모드들을 순서대로 그려 보고 들어가는 첫 (mode, gap, need) — 없으면 None. slack 은 요구 여유(px)."""
        for mode in modes:
            self.mode = mode
            need = self.draw()
            for g in self.candidate_gaps():
                if g[1] - g[0] >= need + slack:
                    return mode, g, need
        return None

    def place_and_draw(self):
        """설정대로 들어가면 그대로. 안 들어가면 overflow_policy 대로 임시 조절하고(설정 파일은 그대로) 알림 1회.
        다시 들어가면 조용히 원래대로 — 단 «여유 OVERFLOW_SLACK px 이상» 일 때만 복귀해 경계값에서 왔다 갔다 하지 않는다.
        알림은 마지막 알림 후 OVERFLOW_NOTIFY_GAP_SEC 안에는 다시 띄우지 않는다. 필요한 폭을 돌려준다."""
        m = int(MARGIN * self.scale)
        self.clip_w = None
        self.gap = self.gaps[0] if self.gaps else (m, m + self.px(24))
        before = self.auto_adjusted
        self.auto_adjusted = None                                   # 먼저 원래 설정으로 시도
        shrink = [x for x in self.tiers() if x != "collapsed"]
        fit = self.try_fit(shrink, slack=self.px(OVERFLOW_SLACK) if before else 0)
        if fit is None and self.gaps:
            policy = self.settings["overflow_policy"]
            multi = self.settings["display_mode"] == "all" and len(self.blocks()) > 1
            if policy == "slide" and multi:
                self.auto_adjusted = "slide"                         # 한 항목씩 (visible_entries 가 display_mode() 를 따른다)
                fit = self.try_fit(shrink)
            if fit is None and policy in ("slide", "numbers"):
                g = self.candidate_gaps()[0]
                self.auto_adjusted = self.auto_adjusted or "numbers"
                if policy == "numbers" or self.auto_adjusted == "numbers":
                    self.auto_adjusted = "numbers"
                self.mode = "compact"
                self.clip_w = g[1] - g[0]
                self.draw()
                self.draw_ellipsis(self.clip_w)
                fit = ("compact", g, self.clip_w)
            if fit is None:
                self.auto_adjusted = "collapse"
                self.mode = "collapsed"
                fit = ("collapsed", self.candidate_gaps()[0], self.draw())
        if fit is None:                                              # 빈 공간을 아직 못 잰 상태
            self.mode = "collapsed"
            fit = ("collapsed", self.gap, self.draw())
        self.mode, self.gap, need = fit
        if self.auto_adjusted != before:
            self.schedule_cycle()
            self.update_tray()
            if self.auto_adjusted and (before is None or before != self.auto_adjusted):
                now = datetime.now()
                if self.last_overflow_notify is None or (now - self.last_overflow_notify).total_seconds() >= OVERFLOW_NOTIFY_GAP_SEC:
                    self.last_overflow_notify = now
                    self.notify(t(f"notify_overflow_{self.auto_adjusted}"))
            if self.settings_win:
                self.preview_dirty()
        return need

    def draw_ellipsis(self, clip_w):
        """numbers 정책: 오른쪽 넘치는 부분을 투명 키 색 사각형으로 가리고 … 을 찍는다."""
        c = self.canvas
        w = self.px(18)
        c.create_rectangle(clip_w - w, 0, clip_w, self.h, fill=self.key, outline="", tags=("ellipsis",))
        c.create_text(clip_w - w // 2, self.h // 2, text="…", fill=self.dim, font=self.font(10, True), tags=("ellipsis",))

    def watch(self):
        """2초마다: 잠금·전체화면·작업 표시줄 변화를 보고 필요한 만큼만 손댄다."""
        try:
            if tb.session_locked():
                self.was_locked = True
                self.close_hover()
            elif tb.fullscreen_app_active():
                if not self.hidden_fullscreen:
                    self.hidden_fullscreen = True
                    self.close_hover()
                    self.root.withdraw()
            elif self.hidden_fullscreen or self.was_locked:
                self.hidden_fullscreen = self.was_locked = False
                self.relayout(force=True)
            elif tb.taskbar_signature() != self.signature:
                self.relayout(settle=True)
            elif self.capture_excluded and self.something_under_edges():
                self.relayout(force=True)              # 위젯 문구가 길어져 우리 밑으로 들어옴 → 즉시 자리 옮김
            else:
                tb.raise_topmost(self.hwnd)
        except Exception as e:
            applog.warn("watch", e)
        self.root.after(2000, self.watch)

    def something_under_edges(self):
        """우리 창 양끝 EDGE_BAND 열 «밑» (창 밑이 비쳐 찍히는 빌드) 이나 창 «바깥» 양옆 OUTER_BAND 열 (창이 구멍으로 찍히는 빌드 —
        밑이 안 보이므로 여백에 들어선 순간 잡는다) 에 내용이 있으면 True. 같은 자리에서 이미 한 번 재측정했는데도 계속 걸리면
        (여백 안의 고정된 무언가) 되풀이하지 않는다 — 2초마다 재측정·재배치가 도는 진동을 막는다."""
        try:
            l, t_, r, b = tb.win_rect(self.hwnd)
            if r - l < self.px(60) or self.mode == "collapsed":
                return False
            y0, y1 = t_ + self.px(6), b - self.px(6)
            left_hit, right_hit = tb.strip_has_content(l, y0, r, y1, self.px(EDGE_BAND))
            out_l, out_r = tb.bands_have_content(l, y0, r, y1, self.px(OUTER_BAND), self.bg)
            hit = left_hit or right_hit or out_l or out_r
            if not hit:
                self.edge_checked = None
                return False
            if self.edge_checked == (l, r):
                return False
            self.edge_checked = (l, r)
            return True
        except Exception:
            return False

    def periodic_measure(self):
        if not self.hidden_fullscreen and not self.hovering:   # 호버 중엔 미룬다 — Leave 뒤 다음 주기에 잰다
            self.relayout(force=True, settle=True)
        self.root.after(REMEASURE_SEC * 1000, self.periodic_measure)

    # --- 데이터 ---
    def tick(self):
        self.refresh_async()
        self.root.after(self.poll_ms(), self.tick)

    def refresh_async(self, manual=False):
        """조회를 백그라운드에서 한 번. 이미 도는 중이면 무시(인플라이트 락), 수동 요청은 10초 디바운스.
        바 클릭 연타·메뉴 연타가 계정 수만큼 인증 요청으로 번지지 않게."""
        if threading.current_thread() is not threading.main_thread():   # 스냅샷은 메인 스레드에서만 뜬다
            self.call_soon(lambda: self.refresh_async(manual))
            return False
        if manual and not self.debounce.allow():
            return False
        if self._refresh_lock.locked():
            return False
        threading.Thread(target=self._refresh, args=(self.refresh_job(),), daemon=True).start()
        return True

    def refresh_job(self):
        """메인 스레드에서 뜨는 조회 스냅샷 — 스레드는 이것만 만지고 self.data·self.settings·캐시 파일은 건드리지 않는다.
        **저장된 설정(self.settings)만** 본다 — 설정 창 미리보기의 임시 오버라이드(_ov)는 절대 보지 않는다.
        뜨기 전에 폴더의 로그인 계정이 바뀐 것을 따른다(follow_accounts) — 이번 조회부터 새 계정으로."""
        try:
            self.follow_accounts()
        except Exception as e:
            applog.warn("follow_accounts", e)
        entries = [dict(e, alt_paths=list(e.get("alt_paths") or [])) for e in enabled_entries_of(self.settings)]
        return {"official": self.settings["data_source"] == "official",
                "entries": entries,
                "units": acc.fetch_units(entries, entry_key),
                "accts": {entry_key(e): e.get("acct") or "" for e in entries},
                "data": {k: dict(v) for k, v in self.data.items()}}

    def follow_accounts(self):
        """폴더의 로그인 계정이 바뀐 것을 자동으로 따른다 (accounts.follow_accounts) + 표시 이름을 계정 기준으로 다시.
        새 계정을 따르게 된 항목은 이전 계정의 값·백오프를 버린다(캐시 키·알림 키는 계정 해시라 섞이지 않는다).
        설정 창이 열려 있는 동안은 하지 않는다 — 창의 목록이 저장 때 덮어쓰므로. 그동안은 다른 계정이 된 폴더를 조회에서
        빼기만 하고(⚠), 창을 닫으면(close_settings) 바로 따른다. 바뀌었으면 True."""
        if self.settings_win:
            return False
        adopted, _added, moved = acc.follow_accounts(self.settings["entries"], PROVIDERS)
        for e in adopted:
            self.forget_entry_data(entry_key(e))
        renamed = acc.apply_names(self.settings["entries"], PROVIDERS, self.settings["names"])
        if moved or renamed:
            save_settings(self.settings)
        return bool(moved or renamed)

    @staticmethod
    def fetch_unit(u, official):
        """조회 단위 하나. 다른 계정으로 바뀐 폴더는 빼고(accounts.usable_paths) 고른다 — 다른 계정의 사용량이 섞이지 않게.
        한 계정의 폴더가 여럿이면 토큰이 아직 유효한 폴더로 — 토큰은 갱신하지 않는다."""
        p = get_provider(u["provider"])
        paths = acc.usable_paths(p, u.get("acct") or "", u["paths"])
        if not paths:
            raise RuntimeError("err_account_changed")
        if official:
            return read_official_any(p, paths)
        return p.fetch(acc.pick_folder(p, paths)), None

    def _refresh(self, job):
        """폴링 스레드. job(refresh_job 스냅샷)의 사본에만 쓴다. 결과 반영·캐시 저장은 메인 스레드(apply_refresh)에서.
        공식 모드는 네트워크 코드를 한 줄도 타지 않는다 (fetch 미호출).
        같은 계정을 가리키는 항목이 여럿이어도 요청은 한 번(accounts.fetch_units), 계정 사이엔 FETCH_PACE_SEC 쉰다."""
        if not self._refresh_lock.acquire(blocking=False):
            return
        ok = False
        try:
            official = job["official"]
            pace = None if official else (lambda: time.sleep(FETCH_PACE_SEC))
            polling.run_refresh(job["units"], lambda u: self.fetch_unit(u, official), job["data"], self.backoff,
                                key_of=lambda u: u["key"], pace=pace)
            ok = True
        except Exception as ex:
            applog.warn("_refresh", ex)
        finally:
            self._refresh_lock.release()
        self.call_soon(lambda: self.apply_refresh(job) if ok else self.after_refresh())

    def apply_refresh(self, job):
        """메인 스레드: 스레드가 채운 값을 self.data 에 옮기고 캐시를 쓴다.
        조회하는 동안 지워졌거나 계정이 바뀐(reconcile) 항목에는 옮기지 않는다 — 이전 계정의 값이 새 계정에 붙지 않게."""
        now = {entry_key(e): e.get("acct") or "" for e in self.settings["entries"]}
        for u in job["units"]:
            d = job["data"].get(u["key"])
            if d is None:
                continue
            for k in u["entry_keys"]:                    # 같은 계정의 다른 항목은 같은 값을 본다
                if k in now and now[k] == job["accts"].get(k, ""):
                    self.data[k] = dict(d)
        self.save_usage_cache(self.settings["entries"])
        self.after_refresh()

    # --- 마지막 성공 값 캐시 (accounts.py: 수치·리셋 시각·모델명·시각만) ---
    def load_usage_cache(self):
        try:
            cached = acc.load_cache(acc.cache_path(CONFIG_DIR))
        except Exception as e:
            applog.warn("load_usage_cache", e)
            return
        for e in self.settings["entries"]:
            u = cached.get(acc.cache_key(entry_key(e), e.get("acct") or ""))   # 계정이 바뀐 폴더의 이전 값은 안 읽힌다
            if u:
                self.data[entry_key(e)] = {"usage": u, "error": None, "last_ok": u["fetched_at"], "saved_at": None, "next_try": None}

    def save_usage_cache(self, entries):
        """새로 성공한 값이 있을 때만 쓴다 (지금 목록에 있는 항목만 — 지운 계정의 값은 남기지 않는다).
        메인 스레드에서만 부른다 (usage.json.tmp 를 두 스레드가 같이 쓰지 않게). 키에 계정 해시가 들어간다."""
        usages = {entry_key(e): (self.data.get(entry_key(e)) or {}).get("usage") for e in self.settings["entries"]}
        usages = {k: u for k, u in usages.items() if u}
        accts = {entry_key(e): e.get("acct") or "" for e in self.settings["entries"]}
        sig = tuple(sorted((k, accts.get(k, ""), str(u.get("fetched_at"))) for k, u in usages.items()))
        if sig == self._cache_sig:
            return
        try:
            acc.save_cache(acc.cache_path(CONFIG_DIR), usages, accts)
            self._cache_sig = sig
        except Exception as e:
            applog.warn("save_usage_cache", e)

    def after_refresh(self):
        self.relayout(settle=True)
        self.update_tray()
        self.check_alerts()
        if self.settings_win:
            self.fill_status()

    # --- 그리기: 필요한 폭(px)을 돌려준다 ---
    def px(self, v):
        return int(v * self.scale)

    def font(self, size, bold=False):
        return ("Segoe UI Semibold" if bold else "Segoe UI", size)

    def text(self, c, x, y, s, fill, font, gap=5, tags=()):
        item = c.create_text(x, y, text=s, fill=fill, font=font, anchor="w", tags=tags or self._tags)
        return c.bbox(item)[2] + self.px(gap)

    def font_pt(self, pt):
        """«모양 › 글자 크기» 를 반영한 pt (100% 면 그대로 — 이전 판과 같은 크기)."""
        f = self.cfg()["bar"]["look"]["font"]
        return pt if f == 100 else max(6, round(pt * f / 100))

    def stale_after(self):
        """이보다 오래된 값은 흐리게 + «N분/시간 전». 공식 모드는 이전 판과 같은 10분, API 모드는 조회 주기 2번 이상."""
        return cc.STALE_AFTER_SEC if self.official() else max(cc.STALE_AFTER_SEC, 2 * POLL_SEC)

    def resolve_ctx(self):
        S = self.cfg()
        return {"settings": S, "look": S["bar"]["look"], "now": datetime.now(), "official": self.official(),
                "stale_after": self.stale_after(), "data": self._ov["data"] if self._ov else self.data,
                "entries": {entry_key(e): e for e in self.enabled_entries()}, "key_of": entry_key,
                "short_of": lambda e: get_provider(e["provider"]).short}

    def draw(self, canvas=None, mode=None, height=None, blocks=None):
        c = canvas or self.canvas
        mode = mode or self.mode
        h = height or self.h
        c.delete("all")
        if c is self.canvas and self._ov is None:
            self.hover_target = None
        if mode == "collapsed":
            c.create_text(self.px(12), h // 2, text="›", fill=self.fg, font=self.font(14, True))
            return self.px(24)
        blks = blocks if blocks is not None else self.visible_blocks()
        if not blks:
            return self.text(c, self.px(4), h // 2, t("bar_no_entries"), self.dim, self.font(9))
        resolved = bm.resolve(blks, self.resolve_ctx())
        look = self.cfg()["bar"]["look"]
        spans = []
        x = self.px(4)
        x = self.draw_indicator(c, x, h)
        for i, rb in enumerate(resolved):
            if i:
                c.create_line(x, self.px(8), x, h - self.px(8), fill=self.line)
                x += self.px(10)
            self._tags = (f"entry:{i}",)
            x0 = x
            hit = c.create_polygon(0, 0, 0, 0, fill=self.hit, outline=self.hit, tags=("hit", f"hit:{i}"))
            x = self.draw_block(c, x, h, rb, mode, look)
            c.coords(hit, *rounded_points(x0 - self.px(5), self.px(4), x + self.px(1), h - self.px(4), self.px(6)))
            c.tag_lower(hit)
            spans.append((x0, x, rb["id"], rb["accounts"]))
            x += self.px(6)
        self._tags = ()
        if c is self.canvas and self._ov is None:
            self.entry_spans = spans
        return x

    def level_color(self, level):
        look = self.cfg()["bar"]["look"]
        pct = {"ok": 0, "warn": look["warn"], "danger": look["danger"]}.get(level)
        return self.dim if pct is None else self.rgb(color_for(pct, look["warn"], look["danger"]))

    def text_width(self, c, s, font):
        item = c.create_text(0, -1000, text=s, font=font, anchor="w")
        bb = c.bbox(item)
        c.delete(item)
        return (bb[2] - bb[0]) if bb else 0

    def draw_block(self, c, x, h, rb, mode, look):
        """블록 하나: [블록 라벨] 줄 1~3 (세로로 쌓음) [오래됨 · 모델별 · ⚠]. 필요한 오른쪽 끝 x 를 돌려준다."""
        st = self.cfg()["style"]
        if rb["label"]:
            x = self.text(c, x, h // 2, rb["label"], st["label_color"] or self.fg, self.font(self.font_pt(9), True), gap=7)
        if rb["message"] is not None:
            return self.text(c, x, h // 2, rb["message"], self.dim, self.font(self.font_pt(9)))
        lines = rb["lines"]
        slots = bm.line_slots(h, len(lines) or 1, self.scale, look["font"])
        label_w = 0
        if rb["align"]:
            label_w = max([self.text_width(c, ln["label"], self.font(slots["small"])) for ln in lines if ln["label"]] or [0])
        right = x
        for ln, y in zip(lines, slots["ys"]):
            right = max(right, self.draw_line(c, x, y, ln, mode, look, slots, label_w))
        x = right + self.px(8) if lines else x
        for it in rb["after"]:
            if it["kind"] == "stale":
                x = self.text(c, x, h // 2, it["text"], self.dim, self.font(self.font_pt(9)))
            elif it["kind"] == "scoped":
                x = self.text(c, x, h // 2, it["model"], self.dim, self.font(self.font_pt(9)), gap=3)
                x = self.text(c, x, h // 2, it["pct_text"], self.level_color(it["level"]), self.font(self.font_pt(11), True))
            elif it["kind"] == "warn":
                x = self.text(c, x, h // 2, "⚠", "#e0a030", self.font(self.font_pt(9)))
        return x

    def draw_line(self, c, x, y, ln, mode, look, slots, label_w=0):
        """줄 하나: 라벨 · 막대 · % · ↺리셋 (요소마다 켜고 끌 수 있다). compact 단계에서는 막대를 빼고 그린다."""
        col = self.dim if ln["dim"] else self.level_color(ln["level"])
        small, big = self.font(slots["small"]), self.font(slots["big"], True)
        x0 = x
        if ln["label"]:
            x = self.text(c, x, y, ln["label"], self.dim, small, gap=4)
        if label_w:
            x = max(x, x0 + label_w + self.px(4))
        if mode == "full" and ln["bar"]:
            bar_w, bar_h = self.px(look["bar_w"]), slots["bar_h"]
            c.create_rectangle(x, y - bar_h // 2, x + bar_w, y + bar_h // 2, fill=self.track, outline="", tags=self._tags)
            fill_w = int(bar_w * ln["fill"])
            if fill_w:
                c.create_rectangle(x, y - bar_h // 2, x + fill_w, y + bar_h // 2, fill=col, outline="", tags=self._tags)
            x += bar_w + self.px(6)
        if ln["show_pct"]:
            x = self.text(c, x, y, ln["pct_text"], col, big, gap=6)
        tail = [s for s in (ln["reset_text"], ln["suffix"]) if s]
        if tail:
            x = self.text(c, x, y, " ".join(tail), self.dim, small, gap=0)
        if ln["warn"]:
            x = self.text(c, x + self.px(4), y, "⚠", "#e0a030", small, gap=0)
        return x

    def draw_indicator(self, c, x, h):
        """클릭 전환·슬라이드 모드(항목 2개 이상)일 때 바 왼쪽 끝에 페이지 점 ● ○ ○ 또는 ⇄. 점 간격은 고정 → 항목 폭이 바뀌어도 위치 불변."""
        live = c is self.canvas and self._ov is None
        if live:
            self.dots, self.dots_span = [], None
        if not self.switchable():
            return x
        ind = self.cfg()["switch_indicator"]
        ents = self.blocks()
        cur = 0 if self._ov else (self.cur % len(ents))
        if ind == "dots":
            step, r = self.px(12), self.px(3)
            x0 = x + self.px(2)
            dots = []
            hit = c.create_polygon(0, 0, 0, 0, fill=self.hit, outline=self.hit, tags=("hit", "hit:dots"))
            for i in range(len(ents)):
                cx = x0 + r + i * step
                col = self.fg if i == cur else self.dim
                c.create_oval(cx - r, h // 2 - r, cx + r, h // 2 + r, fill=col, outline=col, tags=("dot", f"dot:{i}"))
                dots.append((cx - step // 2, cx + step // 2, i))
            x1 = x0 + r + (len(ents) - 1) * step + r + self.px(2)
            c.coords(hit, *rounded_points(x0 - self.px(3), self.px(4), x1 + self.px(3), h - self.px(4), self.px(6)))
            c.tag_lower(hit)
            if live:
                self.dots, self.dots_span = dots, (x0, x1)
            return x1 + self.px(6)
        if ind == "arrow":
            hit = c.create_polygon(0, 0, 0, 0, fill=self.hit, outline=self.hit, tags=("hit", "hit:dots"))
            nx = self.text(c, x, h // 2, "⇄", self.dim, self.font(13, True), gap=6, tags=("switch",))
            c.coords(hit, *rounded_points(x - self.px(3), self.px(4), nx - self.px(3), h - self.px(4), self.px(6)))
            c.tag_lower(hit)
            if live:
                self.dots_span = (x, nx - self.px(6))
            return nx
        return x

    def dot_at(self, x):
        for x0, x1, i in self.dots:
            if x0 <= x <= x1:
                return i
        if self.dots_span and not self.dots and self.dots_span[0] <= x <= self.dots_span[1]:
            return -1                                   # ⇄ 버튼
        return None

    def go_to(self, i):
        blks = self.blocks()
        if blks:
            self.cur = i % len(blks)
            self.redraw()
        self.schedule_cycle()

    @staticmethod
    def rgb(t):
        return "#%02x%02x%02x" % t

    # --- 상세 팝업 (좁을 때 '›' 를 누르면 위로) ---
    def toggle_popup(self):
        if self.popup:
            self.close_popup()
            return
        h = self.px(56)
        p = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg="#444444")
        c = tk.Canvas(p, width=10, height=h, bg="#202020", highlightthickness=0, bd=0)
        c.pack(padx=1, pady=1)
        saved = (self.fg, self.dim, self.track, self.line, self.mode)
        self.fg, self.dim, self.track, self.line = "#f0f0f0", "#a0a0a0", "#404040", "#505050"
        need = self.draw(c, "full", h, blocks=self.blocks()) + self.px(8)
        self.fg, self.dim, self.track, self.line, self.mode = saved
        c.configure(width=need)
        _, top, _, bottom = tb.win_rect(tb.taskbar())
        y = top - h - self.px(10) if top > 0 else bottom + self.px(4)
        p.geometry(f"+{self.gap[0]}+{y}")
        c.bind("<Button-1>", lambda e: self.close_popup())
        self.popup = p
        self.root.after(POPUP_SEC * 1000, self.close_popup)

    def close_popup(self):
        if self.popup:
            self.popup.destroy()
            self.popup = None

    def on_left(self, e):
        tb.ensure_exstyle(self.hwnd)
        tb.raise_topmost(self.hwnd)
        self.last_pointer = (e.x, e.x_root, e.y_root)
        try:
            self._on_left(e)
        finally:
            tb.raise_topmost(self.hwnd)
        return "break"

    def _on_left(self, e):
        di = self.dot_at(e.x) if self.mode != "collapsed" else None
        if di is not None and di >= 0:
            self.go_to(di)
        elif di == -1 or "switch" in self.canvas.gettags("current"):
            self.next_entry()
        elif self.mode == "collapsed":
            self.toggle_popup()
        elif self.switchable():
            self.next_entry()
        elif self.mode == "full":
            self.refresh_async(manual=True)
        else:
            self.toggle_popup()

    def on_right(self, e):
        self.hide_tooltip()
        self.menu.tk_popup(e.x_root, e.y_root)

    # --- 호버 툴팁: 서비스 · 계정 · 폴더 · 창별 값과 리셋 · 모델별 · 플랜/조회 ---
    def entry_at(self, x):
        """x 밑의 블록 id (없으면 None)."""
        for x0, x1, bid, _accts in self.entry_spans:
            if x0 <= x <= x1:
                return bid
        return None

    def span_accounts(self, bid):
        for _x0, _x1, b, accts in self.entry_spans:
            if b == bid:
                return list(accts)
        return []

    def on_motion(self, ev):
        if self.leave_job:
            self.root.after_cancel(self.leave_job)
            self.leave_job = None
        if not self.hovering:
            self.on_enter(ev)
        self.last_pointer = (ev.x, ev.x_root, ev.y_root)
        di = self.dot_at(ev.x) if self.mode != "collapsed" else None
        if di is not None:
            if self.tooltip_entry is not None or not self.canvas.find_withtag("hover"):
                self.hide_tooltip()
                self.tooltip_entry = None
                self.set_hover(None, dots=True)
            if di >= 0:
                blks = self.blocks()
                if di < len(blks):
                    self.show_mini_tip(f"{di + 1}/{len(blks)} · {self.block_name(blks[di])}", ev.x_root)
            else:
                self.show_mini_tip(t("menu_next"), ev.x_root)
            return
        self.hide_mini_tip()
        e = self.entry_at(ev.x)
        if e != self.tooltip_entry:
            self.hide_tooltip()
            self.tooltip_entry = e
            self.set_hover(e)
            if e is not None:
                self.tooltip_job = self.root.after(400, lambda: self.show_tooltip(e, ev.x_root, ev.y_root))
        elif self.tooltip and e is not None:
            self.place_tooltip(ev.x_root, ev.y_root)
        elif e is not None and not self.canvas.find_withtag("hover"):
            self.set_hover(e)                          # relayout 이 지운 뒤 다시

    def on_enter(self, ev=None):
        self.arm_hover_guard()
        if self.leave_job:                             # 유예 중이던 Leave 취소 (글자 사이 투명 픽셀 연타)
            self.root.after_cancel(self.leave_job)
            self.leave_job = None
        self.hovering = True
        if self.cycle_job:                             # 진행 중이던 슬라이드 타이머 취소
            self.root.after_cancel(self.cycle_job)
            self.cycle_job = None

    def on_leave(self, ev=None):
        """Leave 는 120ms 뒤에 확정 — 그 안에 Enter/Motion 이 오면 없던 일.
        창 리사이즈(재측정)가 만드는 «가짜 Leave» 는 커서가 아직 위에 있으므로 무시한다 → 깜빡임·툴팁 소실 방지.
        단 투명 픽셀(마우스가 작업 표시줄로 통과) 위에서 온 Leave 도 여기서 무시되고, 그 뒤 창 밖으로 나갈 때는
        Leave 가 다시 오지 않는다 — 그 경우는 hover_guard 가 실제 커서 좌표로 닫는다."""
        if tb.cursor_over(self.hwnd):
            return
        if self.leave_job:
            self.root.after_cancel(self.leave_job)
        self.leave_job = self.root.after(120, self._do_leave)

    def _do_leave(self):
        if tb.cursor_over(self.hwnd):                  # 확정 직전에도 다시 확인
            self.leave_job = None
            return
        self._do_leave_real()

    def arm_hover_guard(self):
        if not self.hover_guard_job:
            self.hover_guard_job = self.root.after(HOVER_GUARD_MS, self.hover_guard)

    def hover_guard(self):
        """안전망: 호버·카드·점 툴팁이 살아 있는 동안 HOVER_GUARD_MS 마다 «실제 커서가 바 창 안인가» 를 보고, 아니면 닫는다.
        Leave 이벤트가 오든 안 오든(투명 픽셀 통과·리사이즈·누락) 카드는 커서가 떠난 뒤 한 주기 안에 사라진다."""
        self.hover_guard_job = None
        if not (self.hovering or self.tooltip or self.mini_tip or self.tooltip_job):
            return
        if self.hidden_fullscreen or not tb.cursor_over(self.hwnd):
            self.close_hover()
            return
        self.arm_hover_guard()

    def close_hover(self):
        """카드·점 툴팁·하이라이트를 닫고 호버 상태를 푼다 (살아 있는 게 있을 때만)."""
        if self.hovering or self.tooltip or self.mini_tip or self.tooltip_job or self.leave_job:
            if self.leave_job:
                self.root.after_cancel(self.leave_job)
            self._do_leave_real()

    def _do_leave_real(self):
        self.leave_job = None
        self.hide_tooltip()
        self.hide_mini_tip()
        self.tooltip_entry = None
        self.set_hover(None)
        self.hovering = False
        self.schedule_cycle()                          # 방금 본 항목을 최소 한 주기 더 — 남은 시간이 아니라 주기 전체

    def set_hover(self, e, dots=False):
        """항목 영역(또는 점 영역)의 히트 다각형 색만 바꿔 하이라이트. 아이템을 지우고 다시 만들지 않는다 → 깜빡임 없음."""
        c = self.canvas
        clickable = dots or (e is not None and (self.switchable() or self.mode != "full"))
        c.configure(cursor="hand2" if clickable else "")
        dark = sum(self.bg) / 3 < 128
        fill, outline = ("#2c2c2c", "#3a3a3a") if dark else ("#e6e6e6", "#d0d0d0")
        target = None
        if dots and self.dots_span:
            target = "hit:dots"
        elif e is not None:
            for i, (x0, x1, bid, _accts) in enumerate(self.entry_spans):
                if bid == e:
                    target = f"hit:{i}"
                    break
        if target == self.hover_target:
            return
        self.hover_target = target
        for item in c.find_withtag("hit"):
            c.itemconfigure(item, fill=self.hit, outline=self.hit)
        c.dtag("hover", "hover")
        if target:
            for item in c.find_withtag(target):
                c.itemconfigure(item, fill=fill, outline=outline)
                c.addtag_withtag("hover", item)

    def show_mini_tip(self, text, x_root):
        """점 위 한 줄 툴팁 (카드 아님)."""
        if self.mini_tip and self.mini_tip_text == text:
            return
        self.hide_mini_tip()
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg="#444444")
        tk.Label(tip, text=text, bg="#1e1e1e", fg="#f0f0f0", font=self.font(8), padx=8, pady=3).pack(padx=1, pady=1)
        tip.update_idletasks()
        _, top, _, bottom = tb.win_rect(tb.taskbar())
        tw, th = tip.winfo_reqwidth(), tip.winfo_reqheight()
        x = max(0, min(int(x_root - tw / 2), self.root.winfo_screenwidth() - tw))
        y = top - th - self.px(6) if top > 0 else bottom + self.px(6)
        tip.geometry(f"+{x}+{y}")
        self.mini_tip, self.mini_tip_text = tip, text
        self.arm_hover_guard()

    def hide_mini_tip(self):
        if self.mini_tip:
            self.mini_tip.destroy()
            self.mini_tip = None
            self.mini_tip_text = None

    def tooltip_text(self, e):
        p = get_provider(e["provider"])
        d = self.data.get(entry_key(e)) or {}
        lines = [f"{p.name} · {e['label']}", e["path"]]
        u = d.get("usage")
        if u:
            for w in u["windows"]:
                lines.append(f"{w['key']} {w['pct']:.0f}% · " + t("tt_reset", t=fmt_reset(w["resets_at"])))
            for s_ in u.get("scoped") or []:
                lines.append(f"{s_['model']} {s_['pct']:.0f}% " + t("tt_scoped"))
        if d.get("error"):
            lines.append(t("tt_error", err=tr_error(d["error"])))
            if d.get("next_try"):
                lines.append(t("tt_next_try", time=d["next_try"].strftime("%H:%M")))
        elif self.official() and d.get("saved_at"):
            age = int((datetime.now() - d["saved_at"]).total_seconds() // 60)
            lines.append(t("tt_official_ago", m=age) if age >= 1 else t("tt_official"))
        elif d.get("last_ok"):
            try:
                plan = p.info(e["path"]).get("plan") or "?"
            except Exception:
                plan = "?"
            lines.append(t("tt_fetched", plan=plan, time=d["last_ok"].strftime("%H:%M:%S")))
        elif not u:
            lines.append(t("tt_loading"))
        return "\n".join(lines)

    TIP_W_MIN, TIP_W_MAX = 240, 460          # 카드 폭은 내용에 맞춰 자동 (최소·최대). 긴 텍스트는 줄바꿈 대신 카드가 넓어진다
    TIP_LABEL_MAX = 18                       # 라벨은 여기까지 + … (전체는 설정 «항목» 탭에서)
    PROVIDER_COLOR = {"claude_code": "#D97757", "codex": "#10A37F"}

    def show_tooltip(self, e, x_root, y_root=None):
        """카드형 툴팁 — 전부 Canvas 에 그린다: 서비스 칩 + 라벨 / 폴더 / 창별 미니 막대 / 모델별 칩 / 플랜·조회."""
        self.tooltip_job = None
        if self.tooltip or self.tooltip_entry != e:
            return
        tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        key = "#010203"                                   # 카드 모서리 밖을 투명하게
        tip.configure(bg=key)
        try:
            tip.attributes("-transparentcolor", key)
        except Exception:
            pass
        c = tk.Canvas(tip, bg=key, highlightthickness=0, bd=0)
        c.pack()
        w_, h_ = self.draw_tooltip_card(c, e)
        c.configure(width=w_, height=h_)
        self.tooltip = tip
        self.place_tooltip(x_root, y_root)
        self.arm_hover_guard()

    def chip(self, c, x, cy, text, bg, fg="#ffffff", font=None, pad=7):
        """둥근 알약 칩. 오른쪽 끝 x 를 돌려준다."""
        font = font or self.font(8, True)
        tid = c.create_text(0, 0, text=text, font=font, anchor="w", fill=fg)
        bb = c.bbox(tid)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        hh = th + self.px(4)
        pts = rounded_points(x, cy - hh / 2, x + tw + 2 * self.px(pad), cy + hh / 2, hh / 2)
        c.create_polygon(*pts, fill=bg, outline=bg, tags=("chip",))
        c.coords(tid, x + self.px(pad), cy)
        c.tag_raise(tid)
        return x + tw + 2 * self.px(pad)

    RELOGIN_ERRORS = ("err_token_expired", "err_codex_401", "err_no_token", "err_401", "err_account_changed")

    def entry_info(self, e):
        """항목의 연결 정보 — 같은 계정의 여러 폴더 중 지금 조회에 쓰는 폴더 기준.
        다른 계정으로 바뀐 폴더는 보지 않는다. 남는 폴더가 없으면 «err_account_changed» (연결 안 됨)."""
        p = get_provider(e["provider"])
        try:
            paths = acc.usable_paths(p, e.get("acct") or "", acc.entry_paths(e))
            if not paths:
                return {"connected": False, "plan": None, "expires_at": None, "reason": "err_account_changed", "path": e["path"]}
            return p.info(acc.pick_folder(p, paths))
        except Exception:
            return {"connected": False, "plan": None, "expires_at": None, "reason": "", "path": e["path"]}

    def draw_tooltip_card(self, c, bid):
        """블록 위 카드 — 블록이 가리키는 계정마다 한 구획 (계정 하나면 이전 판과 같은 카드)."""
        by = {entry_key(e): e for e in self.settings["entries"]}
        keys = [k for k in self.span_accounts(bid) if k in by] if isinstance(bid, str) else []
        pad, line = self.px(12), self.px(20)
        c.delete("all")
        y = pad + line // 2
        rows = 0
        for n, k in enumerate(keys):
            if n:
                c.create_line(pad, y - line // 2 + self.px(2), self.px(self.TIP_W_MIN) - pad, y - line // 2 + self.px(2), fill="#3a3a3a")
            y, used = self.draw_card_section(c, by[k], pad, line, y)
            rows += used
            if n < len(keys) - 1:
                y += line
        H = pad * 2 + max(1, rows) * line + self.px(6)
        bb = c.bbox("all")
        W = max(self.px(self.TIP_W_MIN), min(self.px(self.TIP_W_MAX), (bb[2] if bb else 0) + self.px(14)))
        card = c.create_polygon(*rounded_points(1, 1, W - 1, H - 1, self.px(9)), fill="#1e1e1e", outline="#444444", width=1, smooth=False, tags=("card",))
        c.tag_lower(card)
        return W, H

    def draw_card_section(self, c, e, pad, line, y):
        """계정 하나의 구획: 서비스 칩 + 라벨 / 창별 미니 막대 / 모델별 칩 / 플랜·조회. (마지막 줄의 y, 쓴 줄 수)"""
        p = get_provider(e["provider"])
        d = self.data.get(entry_key(e)) or {}
        u = d.get("usage")
        look = self.settings["bar"]["look"]
        now = datetime.now()
        age = bm.stale_seconds(d, now, self.official(), self.stale_after())
        rows = 1
        x = self.chip(c, pad, y, p.name, self.PROVIDER_COLOR.get(p.id, "#555555"))
        label = e["label"] if len(e["label"]) <= self.TIP_LABEL_MAX else e["label"][:self.TIP_LABEL_MAX] + "…"
        c.create_text(x + self.px(8), y, text=label, fill="#ffffff", font=self.font(10, True), anchor="w")
        y += line
        if u:
            full = {k_: True for k_ in bm.SHOW_KEYS}
            for w in u["windows"]:
                v = bm.resolve_value(w, u, now, look, age is not None, full, legacy=True)
                col = "#8a8a8a" if v["dim"] else self.rgb(color_for(w["pct"], look["warn"], look["danger"]))
                c.create_text(pad, y, text=w["key"], fill="#c0c0c0", font=self.font(9), anchor="w")
                bx = pad + self.px(26)
                bw, bh = self.px(120), self.px(7)
                c.create_rectangle(bx, y - bh // 2, bx + bw, y + bh // 2, fill="#3a3a3a", outline="", tags=("minibar",))
                fw = int(bw * v["fill"])
                if fw:
                    c.create_rectangle(bx, y - bh // 2, bx + fw, y + bh // 2, fill=col, outline="", tags=("minibar",))
                c.create_text(bx + bw + self.px(8), y, text=v["pct_text"], fill=col, font=self.font(10, True), anchor="w")
                rtxt = t("tt_reset_passed") if v["estimated"] else t("tt_reset", t=bm.fmt_reset(w["resets_at"], look["reset"], now))
                c.create_text(bx + bw + self.px(48), y, text=rtxt, fill="#9a9a9a", font=self.font(8), anchor="w")
                y += line
                rows += 1
            if u.get("scoped") and self.settings["show_scoped"]:
                x = pad
                for s_ in u["scoped"]:
                    x = self.chip(c, x, y, f"{s_['model']} {s_['pct']:.0f}%", "#333333",
                                  fg=self.rgb(color_for(s_["pct"], look["warn"], look["danger"]))) + self.px(6)
                y += line
                rows += 1
        else:
            msg = t("tt_error", err=tr_error(d["error"])) if d.get("error") else t("tt_loading")
            if d.get("error") and d.get("next_try"):
                msg += "  " + t("tt_next_try", time=d["next_try"].strftime("%H:%M"))
            c.create_text(pad, y, text=msg, fill="#e0a030" if d.get("error") else "#9a9a9a", font=self.font(9), anchor="w")
            y += line
            rows += 1
        relogin_err = bool(d.get("error") and str(d["error"]).split(" ")[0] in self.RELOGIN_ERRORS and p.login_args)
        if relogin_err:
            changed = str(d["error"]).split(" ")[0] == "err_account_changed"
            c.create_text(pad, y, text="⚠ " + t("tt_account_changed_hint" if changed else "tt_relogin_hint"),
                          fill="#e0a030", font=self.font(8), anchor="w")
            y += line
            rows += 1
        # 마지막 줄: 플랜 칩 + 조회/오류/공식
        x = pad
        plan = self.entry_info(e).get("plan")
        if plan:
            x = self.chip(c, x, y, str(plan), "#2f3b52", fg="#cfe0ff") + self.px(8)
        if d.get("error") and u and not relogin_err:     # 만료는 위 «다시 로그인» 줄이 말해 주므로 여기엔 마지막 값 나이만
            msg = t("tt_error", err=tr_error(d["error"]))
            if d.get("next_try"):
                msg += "  " + t("tt_next_try", time=d["next_try"].strftime("%H:%M"))
            elif age is not None:
                msg += "  · " + t("tt_cached_ago", ago=bm.age_text(age))
            c.create_text(x, y, text=msg, fill="#e0a030", font=self.font(8), anchor="w")
        elif self.official() and d.get("saved_at"):
            m = int((now - d["saved_at"]).total_seconds() // 60)
            c.create_text(x, y, text=t("tt_official_ago", m=m) if m >= 1 else t("tt_official"), fill="#9a9a9a", font=self.font(8), anchor="w")
        elif age is not None:
            c.create_text(x, y, text=t("tt_cached_ago", ago=bm.age_text(age)), fill="#9a9a9a", font=self.font(8), anchor="w")
        elif d.get("last_ok"):
            c.create_text(x, y, text=t("tt_fetched_only", time=d["last_ok"].strftime("%H:%M:%S")), fill="#9a9a9a", font=self.font(8), anchor="w")
        return y, rows + 1

    def place_tooltip(self, x_root, y_root=None):
        if not self.tooltip:
            return
        self.tooltip.update_idletasks()
        tw, th = self.tooltip.winfo_reqwidth(), self.tooltip.winfo_reqheight()
        _, top, _, bottom = tb.win_rect(tb.taskbar())
        sw = self.root.winfo_screenwidth()
        x = max(0, min(int(x_root - tw / 2), sw - tw))
        anchor_y = y_root if y_root is not None else top
        y = min(anchor_y - th - self.px(12), top - th - self.px(8))   # 작업 표시줄 위로 — 겹치면 빈 공간 측정에 잡힌다
        if y < 0:
            y = max(anchor_y, bottom) + self.px(8)
        self.tooltip.geometry(f"+{x}+{y}")

    def hide_tooltip(self):
        if self.tooltip_job:
            self.root.after_cancel(self.tooltip_job)
            self.tooltip_job = None
        if self.tooltip:
            self.tooltip.destroy()
            self.tooltip = None

    def check_alerts(self):
        """80% / 95% 알림 1회 — 계정(acct) 단위라 같은 계정이 여러 항목·여러 줄에 있어도 한 번만.
        오래된 값(만료 계정의 캐시)·리셋이 지난 창으로는 알리지 않는다."""
        now = datetime.now()
        for e in self.enabled_entries(every=True):
            d = self.data.get(entry_key(e)) or {}
            u = d.get("usage")
            if not u or bm.stale_seconds(d, now, self.official(), self.stale_after()) is not None:
                continue
            for w in u["windows"]:
                resets = bm.naive(w.get("resets_at"))
                if resets and resets <= now:
                    continue
                step = max((s for s in ALERT_STEPS if w["pct"] >= s), default=0)
                k = (e.get("acct") or entry_key(e), w["key"])
                if step and self.alerted.get(k) != step:
                    self.notify(t("alert_limit", label=f"{get_provider(e['provider']).short} {e['label']}",
                                  window=w["key"], pct=f"{w['pct']:.0f}", reset=fmt_reset(w["resets_at"])))
                self.alerted[k] = step

    def notify(self, msg):
        if self.tray:
            try:
                self.tray.notify(msg, APP_TITLE)
                return
            except Exception:
                pass
        threading.Thread(target=lambda: tb.message_box(msg, APP_TITLE, 0x40 | 0x10000), daemon=True).start()

    # ======================================================================
    # 설정 창 — 상단 «미리보기» + 탭(항목 / 표시·스타일 / 데이터 / 시작·언어 / 정보)
    # 어떤 컨트롤을 바꿔도 미리보기가 즉시 다시 그려지고, «저장» 은 적용만 하고 창은 남긴다.
    # ======================================================================
    PRESETS = (
        ("default", {"display_mode": "all", "show_scoped": False, "style": {"label": False, "bars": "bars"}}),
        ("minimal", {"display_mode": "all", "show_scoped": False, "style": {"label": False, "bars": "numbers"}}),
        ("click", {"display_mode": "click", "show_scoped": False, "style": {"label": False, "bars": "auto"}}),
        ("full", {"display_mode": "all", "show_scoped": True, "style": {"label": False, "bars": "bars"}}),
        ("slide", {"display_mode": "slide", "show_scoped": False, "style": {"label": True, "bars": "auto"}}),
        ("pinned", {"display_mode": "fixed", "show_scoped": True, "style": {"label": False, "bars": "auto"}}),
    )
    SAMPLE = {   # 실제 값이 없을 때 미리보기에 쓰는 예시
        "claude_code": {"windows": [{"key": "5h", "pct": 42.0}, {"key": "7d", "pct": 71.0}], "scoped": [{"model": "Fable", "pct": 56.0}]},
        "codex": {"windows": [{"key": "5h", "pct": 18.0}, {"key": "7d", "pct": 33.0}], "scoped": []},
    }

    # --- 폼 ↔ 설정 ---
    def form_entries(self):
        entries = []
        for r in self.rows:
            p = get_provider(r["provider"])
            entries.append({"provider": r["provider"], "path": r["path"],
                            "label": (r["label"].get().strip() if r["name_mode"].get() == "custom" else "")
                            or acc.account_id_label(p, r),
                            "enabled": r["enabled"].get(),
                            "windows": {"5h": r["w5h"].get(), "7d": r["w7d"].get()},
                            "alt_paths": list(r.get("alt_paths") or []), "acct": r.get("acct") or ""})
        return entries

    def form_settings(self):
        """설정 창의 현재 컨트롤 값을 설정 dict 로."""
        entries = self.form_entries()
        try:
            slide_sec = max(5, min(3600, int(self.v_slide_sec.get())))
        except Exception:
            slide_sec = 30
        names = [t("lang_auto")] + [LANG_NAMES[c] for c in SUPPORTED]
        language = self.lang_codes[names.index(self.v_lang.get())] if self.v_lang.get() in names else "auto"
        fixed = next((k for k, n in self.fixed_choices() if n == self.v_fixed.get()), "")
        discovered = set(self.settings.get("discovered") or [])
        discovered |= {f"{e['provider']}|{acc.norm(p)}" for e in entries for p in acc.entry_paths(e)}
        return {
            "entries": entries, "display_mode": self.v_mode.get(), "slide_sec": slide_sec, "fixed_entry": fixed,
            "bar": self.bar_form_value(entries),
            "show_scoped": self.v_scoped.get(),
            "style": {"label": self.v_label.get(), "bars": self.v_bars.get(), "label_color": self.v_label_color.get()},
            "placement": self.v_placement.get(), "overflow_policy": self.v_overflow.get(),
            "switch_indicator": self.v_indicator.get(),
            "language": language, "data_source": self.v_ds.get(),
            "official_hide_unsupported": self.v_hide.get(),
            "seen_providers": [p.id for p in PROVIDERS],
            "discovered": sorted(discovered),
            "view_mode": self.v_view.get() if hasattr(self, "v_view") else self.settings.get("view_mode", "all"),
            "active": self.form_active(),
            "dismissed": list(getattr(self, "form_dismissed", None) if getattr(self, "form_dismissed", None) is not None else self.settings.get("dismissed") or []),
            "names": self.form_names_value(),
        }

    def active_key_for(self, pid):
        """서비스 pid 의 활성 항목 키 — 고른 것이 목록에 있고 켜져 있으면 그것, 아니면 켜진 첫 항목(없으면 첫 항목)."""
        rows = [r for r in getattr(self, "rows", []) if r["provider"] == pid]
        on = [r for r in rows if r["enabled"].get()] or rows
        want = self.active_vars[pid].get() if getattr(self, "active_vars", None) and pid in self.active_vars else ""
        keys = [entry_key(r) for r in on]
        return want if want in keys else (keys[0] if keys else "")

    def form_active(self):
        if not getattr(self, "active_vars", None):
            return dict(self.settings.get("active") or {})
        return {pid: k for pid in self.active_vars for k in [self.active_key_for(pid)] if k}

    def form_names_value(self):
        """«직접 입력» 이름 → settings["names"] (계정에 묶음). «계정 ID» 로 둔 계정은 지운다. 목록에 없는 계정의 이름은 남긴다
        (그 계정으로 다시 바뀌면 이전 이름이 돌아오게)."""
        names = dict(getattr(self, "form_names", None) or self.settings.get("names") or {})
        for r in getattr(self, "rows", []):
            key = acc.name_key(r)
            if r["name_mode"].get() == "custom" and r["label"].get().strip():
                if names.get(key) != r["label"].get().strip()[:acc.NAME_MAX]:
                    acc.set_name(names, key, r["label"].get())
            else:
                names.pop(key, None)
        return names

    def fixed_choices(self):
        """«하나 고정» 콤보: 지금 폼에서 그려질 블록들 (auto 면 켜진 계정마다 하나 — id 가 항목 키라 이전 설정과 맞는다)."""
        entries = self.form_entries()
        bar = self.bar_form_value(entries)
        by = {entry_key(e): e for e in entries}
        view = self.v_view.get() if hasattr(self, "v_view") else self.settings.get("view_mode")
        shown = acc.shown_entries([e for e in entries if e["enabled"]], view, self.form_active(), entry_key)
        blks = bm.blocks_for(effective_bar({"bar": bar, "view_mode": view}), shown, entry_key)
        return [(b["id"], bm.block_name(b, by, lambda e: get_provider(e["provider"]).short)) for b in blks]

    def snapshot(self):
        return json.dumps(self.form_settings(), sort_keys=True, ensure_ascii=False) + f"|auto={self.v_auto.get()}"

    def is_dirty(self):
        try:
            return self.snapshot() != self._baseline
        except Exception:
            return False

    def watch_var(self, var):
        var.trace_add("write", lambda *a: self.preview_dirty())
        return var

    def preview_dirty(self):
        if self.settings_win and not getattr(self, "_preview_job", None):
            self._preview_job = self.root.after_idle(self.refresh_preview)

    # --- 미리보기 ---
    def preview_data(self, entries):
        """실제 값이 있으면 실제, 없으면 예시값. 폼에서 다른 계정을 따르게 된 행(«다시 탐색»·«다시 로그인», 저장 전)은
        저장된 계정의 값을 쓰지 않는다 — 이전 계정의 값이 새 라벨로 보이지 않게."""
        out = {}
        now = datetime.now()
        saved_acct = {entry_key(e): e.get("acct") or "" for e in self.settings["entries"]}
        for e in entries:
            k = entry_key(e)
            real = self.data.get(k) or {}
            if k in saved_acct and saved_acct[k] and (e.get("acct") or "") != saved_acct[k]:
                real = {}
            if real.get("usage"):
                out[k] = {"usage": real["usage"], "error": None, "saved_at": None}
                continue
            sm = self.SAMPLE.get(e["provider"]) or self.SAMPLE["codex"]
            wins = [{"key": w["key"], "pct": w["pct"], "resets_at": now.replace(microsecond=0)} for w in sm["windows"]]
            out[k] = {"usage": {"windows": wins, "scoped": list(sm["scoped"]), "fetched_at": now}, "error": None, "saved_at": None}
        return out

    def render_preview(self, canvas, settings, height, mode=None, entries=None, data=None):
        """폼 설정으로 캔버스에 바를 그린다 (다크 팔레트 고정). 필요한 폭을 돌려준다."""
        ents = entries if entries is not None else [e for e in settings["entries"] if e["enabled"]]
        saved = (self.fg, self.dim, self.track, self.line, self.bg, self.mode)
        self.bg, self.fg, self.dim, self.track, self.line = (32, 32, 32), "#f0f0f0", "#a0a0a0", "#404040", "#505050"
        saved_hit, self.hit = self.hit, "#202021"
        self._ov = {"settings": settings, "entries": ents, "data": data if data is not None else self.preview_data(ents)}
        try:
            vis = self.visible_blocks()
            if mode is None:
                mode = self.tiers(settings)[0]
            need = self.draw(canvas, mode, height, blocks=vis)
        finally:
            self._ov = None
            self.fg, self.dim, self.track, self.line, self.bg, self.mode = saved
            self.hit = saved_hit
        return need

    def refresh_preview(self):
        self._preview_job = None
        if not self.settings_win:
            return
        try:
            S = self.form_settings()
        except Exception:
            return
        c = self.preview_canvas
        h = self.h
        # 지금 빈 공간에서 실제로 잡힐 단계
        gap_w = (self.gaps[0][1] - self.gaps[0][0]) if self.gaps else 0
        tier, need, full_need = None, 0, None
        for m in self.tiers(S):
            need = self.render_preview(c, S, h, mode=m)
            full_need = need if full_need is None else full_need
            if gap_w and need <= gap_w:
                tier = m
                break
        if tier is None:                       # 못 잰 상태거나 아무것도 안 맞으면 가장 큰 단계로 보여준다
            tier = self.tiers(S)[0]
            need = self.render_preview(c, S, h, mode=tier)
        win_w = self.settings_win.winfo_width()
        cap = self.px(700) if win_w <= 1 else max(self.px(160), min(self.px(700), win_w - self.px(64)))   # 창보다 넓게 그리지 않는다
        c.configure(width=min(max(need + self.px(8), self.px(120)), cap))
        if gap_w:
            txt = t("preview_hint", n=gap_w, tier=t(f"tier_{tier}"))
            if tier != self.tiers(S)[0] and full_need:      # 왜 줄었는지와 어떻게 하면 더 보이는지
                txt += chr(10) + t("preview_tier_why", full=full_need, gap=gap_w)
            if self.auto_adjusted:
                txt += t("preview_auto_adjusted", policy=t(f"policy_{self.auto_adjusted}"))
            self.preview_hint.configure(text=txt)
        else:
            self.preview_hint.configure(text=t("preview_hint_nogap"))
        self.highlight_presets(S)
        self.refresh_layout_cards(S)
        self.refresh_fixed_combo()

    # --- 프리셋 ---
    def preset_matches(self, S, values):
        if S["display_mode"] != values["display_mode"] or S["show_scoped"] != values["show_scoped"]:
            return False
        return all(S["style"][k] == v for k, v in values["style"].items())

    def apply_preset(self, values):
        self.v_mode.set(values["display_mode"])
        self.v_scoped.set(values["show_scoped"])
        self.v_label.set(values["style"]["label"])
        self.v_bars.set(values["style"]["bars"])
        self.preview_dirty()

    def highlight_presets(self, S):
        for key, values, frame in self.preset_cards:
            on = self.preset_matches(S, values)
            frame.configure(highlightbackground="#3b82f6" if on else "#d0d0d0", highlightthickness=2 if on else 1)

    def draw_preset_card(self, canvas, values):
        """카드 안 미리보기: 예시 항목 2개(Claude·Codex)를 그 프리셋으로."""
        S = json.loads(json.dumps(DEFAULT_SETTINGS))
        S.update({k: v for k, v in values.items() if k != "style"})
        S["style"].update(values["style"])
        sample = [{"provider": "claude_code", "path": "sample-claude", "label": "work", "enabled": True, "windows": {}},
                  {"provider": "codex", "path": "sample-codex", "label": "home", "enabled": True, "windows": {}}]
        S["entries"] = sample
        S["fixed_entry"] = entry_key(sample[0])
        h = int(canvas["height"])
        self.render_fit(canvas, S, h, int(canvas["width"]), entries=sample)     # 카드 폭보다 넓으면 같은 비율로 줄인다 (오른쪽이 잘리지 않게)

    # --- 창 ---
    def section(self, parent, key, row, hint=None):
        """굵은 제목 + 얇은 구분선 (+ 회색 설명 한 줄)."""
        ttk.Label(parent, text=t(key), font=("Segoe UI", 10, "bold")).grid(row=row, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Separator(parent, orient="horizontal").grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(1, 2))
        if hint:
            ttk.Label(parent, text=t(hint), foreground="#808080", font=("Segoe UI", 8), wraplength=self.px(690), justify="left").grid(
                row=row + 2, column=0, columnspan=4, sticky="w", pady=(0, 6))
            return row + 3
        return row + 2

    def open_settings(self, install_mode=False, tab=0):
        self.close_hover()
        if self.settings_win:
            self.settings_win.lift()
            self.settings_win.focus_force()
            return
        w = tk.Toplevel(self.root)
        self.settings_win = w
        self.install_mode = install_mode
        self.fixed_combo = None                       # 탭이 만들어지기 전에는 없다 (이전 창의 것을 만지지 않게)
        w.title(f"{APP_TITLE} {t('win_setup') if install_mode else t('win_settings')}")
        w.resizable(True, True)                       # 작은 화면·높은 배율에서도 늘리고 줄일 수 있게 (탭 안은 세로 스크롤)
        w.attributes("-topmost", True)
        w.configure(bg="#f3f3f3")
        try:
            w.iconbitmap(ICON_PATH)
        except Exception:
            pass
        style = ttk.Style(w)
        for theme in ("vista", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Card.TCheckbutton", background="#ffffff")
        style.configure("TNotebook", padding=(4, 4))
        style.configure("TNotebook.Tab", padding=(12, 4), font=("Segoe UI", 9))

        # 상단: 제목 줄 + 미리보기
        top = ttk.Frame(w, padding=(18, 10, 18, 4))
        top.pack(fill="x")
        top.wrap_pad = 18 + 6                         # 줄바꿈 글의 기준 (fit_wraps)
        ttk.Label(top, text=APP_TITLE, font=("Segoe UI", 13, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(top, text=f"v{__version__}  ·  " + t("preview_title"), foreground="#808080").grid(row=0, column=1, sticky="e")
        top.columnconfigure(0, weight=1)
        pv = tk.Frame(top, bg="#202020", bd=0, highlightthickness=1, highlightbackground="#c8c8c8")
        pv.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.preview_canvas = tk.Canvas(pv, width=self.px(400), height=self.h, bg="#202020", highlightthickness=0, bd=0)
        self.preview_canvas.bind("<Motion>", lambda ev: None)
        self.preview_canvas.pack(padx=self.px(6), pady=self.px(2))
        self.preview_hint = ttk.Label(top, text="", foreground="#404040", font=("Segoe UI", 9), wraplength=self.px(700), justify="left")
        self.preview_hint.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
        note = ttk.Label(top, text=t("preview_note"), foreground="#808080", font=("Segoe UI", 8), wraplength=self.px(700), justify="left")
        note.grid(row=4, column=0, columnspan=2, sticky="w")
        if install_mode:                                   # 첫 실행: 약관·자기 책임 고지를 처음부터 보이게
            ttk.Label(top, text=t("tos_note"), foreground="#a05020", font=("Segoe UI", 8), wraplength=self.px(700), justify="left").grid(
                row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 하단 버튼 — 탭보다 먼저 아래에 붙인다: 창이 작아지면 탭(스크롤)이 줄고 «저장»·«닫기» 는 늘 보인다
        bt = ttk.Frame(w, padding=(18, 8, 18, 12))
        bt.pack(side="bottom", fill="x")
        nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=14, pady=(6, 0))
        self.nb = nb
        self.scroll_areas = [ScrollArea(nb, width=self.px(740), height=self.px(360)) for _ in range(6)]
        for sa, key in zip(self.scroll_areas, ("tab_entries", "tab_layout", "tab_display", "tab_data", "tab_startup", "tab_about")):
            nb.add(sa.outer, text=t(key))
            sa.inner.columnconfigure(3, weight=1)
        tabs = [sa.inner for sa in self.scroll_areas]
        self.pending_delete = []
        self.build_tab_entries(tabs[0])
        self.build_tab_layout(tabs[1])
        self.build_tab_display(tabs[2])
        self.build_tab_data(tabs[3])
        self.build_tab_startup(tabs[4], install_mode)
        self.build_tab_about(tabs[5])
        self.fit_wraps(w)
        w.bind_all("<MouseWheel>", self.on_settings_wheel)

        def compact(e, note=note):
            """창이 낮으면(작은 화면·높은 배율) 머리의 보조 설명을 접어 탭(스크롤) 자리를 넓힌다."""
            if e.widget is not w:
                return
            short = e.height < self.px(520)
            if short == bool(note.grid_info()):
                (note.grid_remove if short else note.grid)()
        w.bind("<Configure>", compact, add="+")

        self.saved_label = ttk.Label(bt, text="", foreground="#1a7f37", font=("Segoe UI", 9, "bold"))
        self.saved_label.pack(side="left")
        if install_mode:
            ttk.Button(bt, text=t("btn_start"), command=lambda: self.apply_settings(close=True)).pack(side="right")
        else:
            ttk.Button(bt, text=t("btn_close"), command=self.close_settings).pack(side="right")
            ttk.Button(bt, text=t("btn_save"), command=self.apply_settings).pack(side="right", padx=(0, 6))
        w.protocol("WM_DELETE_WINDOW", (lambda: self.apply_settings(close=True)) if install_mode else self.close_settings)

        self._baseline = self.snapshot()
        self._preview_job = None
        self.refresh_preview()
        try:
            nb.select(tab)
        except Exception:
            pass
        w.update_idletasks()
        width, height, x, y, mw, mh = self.settings_geometry(w.winfo_reqheight())
        w.minsize(mw, mh)
        w.geometry(f"{width}x{height}+{x}+{y}")
        w.focus_force()

    def screen_size(self):
        """작업 영역 크기(px) — 테스트가 작은 화면(1366x768 등)으로 바꿔 끼운다."""
        return self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def settings_geometry(self, req_h):
        """설정 창 크기: 폭은 px(800) (화면보다 넓으면 화면), 높이는 내용만큼(화면 − 작업 표시줄·제목줄 여유까지).
        최소 크기도 화면 안에서. → (폭, 높이, x, y, 최소 폭, 최소 높이)"""
        sw_, sh_ = self.screen_size()
        avail_w, avail_h = sw_ - 20, sh_ - max(self.h, 40) - 50
        width = min(self.px(800), avail_w)
        height = min(max(req_h, self.px(560)), avail_h)
        return (width, height, max(0, (sw_ - width) // 2), max(0, (avail_h - height) // 2),
                min(self.px(620), avail_w), min(self.px(420), avail_h))

    def fit_wraps(self, root):
        """줄바꿈 라벨(wraplength>0)은 받은 칸 폭을 따라 줄바꿈한다 — 언어·DPI·창 크기가 달라도 창 밖으로 안 나가게."""
        stack = [root]
        while stack:
            wdg = stack.pop()
            stack.extend(wdg.winfo_children())
            if isinstance(wdg, (tk.Label, ttk.Label, tk.Radiobutton)) and not getattr(wdg, "fixed_wrap", False):
                try:
                    wl = int(float(str(wdg.cget("wraplength")) or 0))
                except (tk.TclError, ValueError):
                    wl = 0
                anchor = wdg.master
                while anchor is not None and not hasattr(anchor, "wrap_pad"):
                    anchor = anchor.master
                if wl > 0 and anchor is not None:
                    if isinstance(wdg, tk.Radiobutton):
                        wdg.wrap_extra = self.px(26)
                    follow_wrap(wdg, anchor)

    def on_settings_wheel(self, e):
        """설정 창의 마우스 휠 — 포인터 아래에서 가장 가까운 스크롤 영역을 굴린다 (콤보 목록 등 다른 창은 건드리지 않는다)."""
        if not self.settings_win:
            return
        try:
            wdg = self.settings_win.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        while wdg is not None:
            sa = getattr(wdg, "scroll_area", None)
            if sa and sa.scroll(int(-e.delta / 120)):
                return "break"
            wdg = getattr(wdg, "master", None)

    # --- 탭 1: 계정 ---
    def build_tab_entries(self, f):
        row = self.section(f, "sec_entries", 0, hint="hint_autodiscover")
        self.v_view = self.watch_var(tk.StringVar(value=self.settings.get("view_mode", "all")))
        self.v_view.trace_add("write", lambda *a: self.settings_win and self.root.after_idle(self.rebuild_rows))
        self.active_vars = {p.id: self.watch_var(tk.StringVar(value=(self.settings.get("active") or {}).get(p.id, ""))) for p in PROVIDERS}
        self.form_dismissed = list(self.settings.get("dismissed") or [])
        vf = Flow(f, gap=14, vgap=4)
        vf.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(0, 2))
        for v in acc.VIEW_MODES:
            vf.add(tk.Radiobutton(vf, text=t(f"view_{v}"), variable=self.v_view, value=v, anchor="w", justify="left", wraplength=self.px(330)))
        ttk.Label(f, text=t("view_hint"), foreground="#808080", font=("Segoe UI", 8), wraplength=self.px(690), justify="left").grid(
            row=row + 1, column=0, columnspan=4, sticky="w", pady=(0, 8))
        row += 2
        self.rows_frame = ttk.Frame(f)
        self.rows_frame.grid(row=row, column=0, columnspan=4, sticky="ew")
        self.rows = []
        self.form_names = dict(self.settings.get("names") or {})   # 창 안의 «직접 입력» 이름 (저장 때 settings["names"])
        for e in self.settings["entries"]:
            self.rows.append(self.row_from_entry(e))
        btns = Flow(f)                                  # 좁으면 다음 줄로 (버튼이 잘리지 않게)
        btns.grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        if sys.platform == "win32":
            btns.add(ttk.Button(btns, text=t("btn_add_account"), command=self.add_account))
        btns.add(ttk.Button(btns, text=t("btn_add_folder"), command=self.add_folder_dialog))
        btns.add(ttk.Button(btns, text=t("btn_rescan"), command=self.rescan))
        self.restore_btn = btns.add(ttk.Button(btns, text=t("btn_restore_removed"), command=self.restore_removed))
        self.merge_btn = btns.add(ttk.Button(btns, text=t("btn_merge_same"), command=self.merge_rows))
        btns.add(ttk.Button(btns, text=t("btn_why_missing"), command=self.open_help))
        self.rescan_label = ttk.Label(f, text="", foreground="#404040", font=("Segoe UI", 9), wraplength=self.px(690), justify="left")
        self.rescan_label.grid(row=row + 2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.rebuild_rows()

    def make_row(self, provider, path, label, enabled, windows, alt_paths=None, acct="", mode="id"):
        r = {"provider": provider, "path": path, "alt_paths": list(alt_paths or []), "acct": acct or "",
             "enabled": self.watch_var(tk.BooleanVar(value=enabled)),
             "name_mode": self.watch_var(tk.StringVar(value=mode)),     # "id" = 계정 ID 그대로 / "custom" = 직접 입력
             "label": self.watch_var(tk.StringVar(value=label)),        # 입력칸 글자 = 지금 표시 이름
             "w5h": self.watch_var(tk.BooleanVar(value=windows.get("5h", True))),
             "w7d": self.watch_var(tk.BooleanVar(value=windows.get("7d", True)))}
        return r

    def row_from_entry(self, e):
        names = getattr(self, "form_names", None)
        if names is None:
            names = self.settings.get("names") or {}
        p = get_provider(e["provider"])
        custom = names.get(acc.name_key(e))
        label = custom or acc.account_id_label(p, e)
        return self.make_row(e["provider"], e["path"], label, e.get("enabled", True), e.get("windows") or {},
                             e.get("alt_paths"), e.get("acct"), "custom" if custom else "id")

    def row_name_refresh(self, r):
        """행의 계정이 바뀌었을 때(다시 탐색·다시 로그인) 이름을 그 계정 기준으로 — 저장된 직접 입력 이름, 없으면 계정 ID."""
        custom = self.form_names.get(acc.name_key(r))
        r["name_mode"].set("custom" if custom else "id")
        r["label"].set(custom or acc.account_id_label(get_provider(r["provider"]), r))

    def row_status(self, r):
        """(색, 짧은 글, 만료 여부)  — 연결됨 / 오류 / 만료(마지막 값 N시간 전) / 미확인"""
        d = self.data.get(entry_key(r)) or {}
        info = self.entry_info(r)
        expired = not info.get("connected")
        if info.get("reason") == "err_account_changed":
            return "#d23f31", t("st_account_changed"), False     # 다시 로그인이 아니라 «따라가기» — 창을 닫거나 «다시 탐색»
        if d.get("error") or expired:
            if d.get("usage"):
                age = bm.stale_seconds(d, datetime.now(), self.official(), self.stale_after())
                if age is not None:
                    txt = t("st_err_cached", ago=bm.age_text(age)) if expired else f"{t('st_err')} {bm.age_text(age)}"
                    return "#d23f31", txt, expired
            return "#d23f31", t("st_err"), expired
        if d.get("usage") or info.get("connected"):
            return "#1a7f37", t("st_ok"), False
        return "#9a9a9a", t("st_unknown"), False

    def rebuild_rows(self):
        for child in self.rows_frame.winfo_children():
            child.destroy()
        if getattr(self, "merge_btn", None):
            self.merge_btn.configure(state="normal" if acc.duplicate_groups(self.rows) else "disabled")
        if getattr(self, "restore_btn", None):
            self.restore_btn.configure(state="normal" if self.form_dismissed else "disabled")
        if not self.rows:
            ttk.Label(self.rows_frame, text=t("no_entries_row"), foreground="#a05020", wraplength=self.px(680), justify="left").grid(row=0, column=0, sticky="w")
            self.fit_wraps(self.rows_frame)
            self.preview_dirty()
            return
        dup = {i for g in acc.duplicate_groups(self.rows) for i in g}
        self.rows_frame.columnconfigure(0, weight=1)
        for i, r in enumerate(self.rows):
            self.build_row_card(i, r, i in dup)
        self.refresh_fixed_combo()
        self.refresh_block_editor_choices()
        self.preview_dirty()

    NAME_MODES = ("id", "custom")

    def build_row_card(self, i, r, dup):
        """항목 행 = 카드 3줄 + 오른쪽 버튼 칸(폭 고정).
          1줄: 서비스 · ● 상태 (해야 할 일이 있으면 그 말까지)
          2줄: 표시 이름 [계정 ID / 직접 입력] [이름] · 5h 7d
          3줄: 폴더 · 태그 · 오류 (길면 가운데를 … 로 — 버튼을 밀어내지 않는다)
        오른쪽: ▲ ▼ ✕ 와 그 아래 «다시 로그인»·«상태줄 연결». 글자 길이·언어·DPI 와 상관없이 창 안에 남는다."""
        p = get_provider(r["provider"])
        card = tk.Frame(self.rows_frame, bg="#ffffff", highlightthickness=1, highlightbackground="#dcdcdc", padx=10, pady=6)
        card.grid(row=i, column=0, sticky="ew", pady=(0, 6))
        card.columnconfigure(1, weight=1)
        ttk.Checkbutton(card, variable=r["enabled"], style="Card.TCheckbutton").grid(row=0, column=0, rowspan=3, sticky="n", padx=(0, 6), pady=(2, 0))
        tags = []
        if cc.orca_profile_id(r["path"]) and r["provider"] == "claude_code":
            tags.append("Orca")
        if acc.is_managed(r["path"], CONFIG_DIR):
            tags.append(t("tag_app_folder"))
        if len(acc.entry_paths(r)) > 1:
            tags.append(t("tag_more_folders", n=len(acc.entry_paths(r)) - 1))
        if dup:
            tags.append(t("tag_same_account"))
        foreign = acc.foreign_paths(p, r)              # 다른 계정으로 바뀐 폴더 — 창을 닫으면(또는 «다시 탐색») 따라간다
        if foreign:
            tags.append(t("tag_account_changed", n=len(foreign)))
        col, txt, expired = self.row_status(r)
        relogin = expired and bool(p.login_args) and sys.platform == "win32"
        # 1줄
        top = tk.Frame(card, bg="#ffffff")
        top.grid(row=0, column=1, sticky="ew")
        top.columnconfigure(2, weight=1)
        svc = tk.Label(top, text=p.name, bg="#ffffff", fg="#505050", font=("Segoe UI", 9, "bold"), anchor="w")
        svc.grid(row=0, column=0, sticky="w")
        dot = tk.Canvas(top, width=10, height=10, bg="#ffffff", highlightthickness=0)
        dot.grid(row=0, column=1, padx=(10, 4))
        dot.create_oval(1, 1, 9, 9, fill=col, outline=col)
        if relogin:
            txt += "  — " + t("st_do_relogin")
        elided_label(top, txt, bg="#ffffff", fg=col, font=("Segoe UI", 8)).grid(row=0, column=2, sticky="ew")
        if self.v_view.get() == "switch":                 # 서비스마다 활성 계정 하나 — 오르카처럼 눌러서 전환
            var = self.active_vars[r["provider"]]
            var.set(self.active_key_for(r["provider"]))
            tk.Radiobutton(top, text=t("active_radio"), variable=var, value=entry_key(r), bg="#ffffff", activebackground="#ffffff",
                           font=("Segoe UI", 9, "bold"), anchor="e").grid(row=0, column=3, sticky="e", padx=(8, 0))
        # 2줄: 표시 이름 — 좁으면 5h/7d 가 다음 줄로 (Flow)
        mid = Flow(card, style="Card.TFrame")
        mid.grid(row=1, column=1, sticky="ew", pady=(3, 0))
        name_box = tk.Frame(mid, bg="#ffffff")
        tk.Label(name_box, text=t("name_label"), bg="#ffffff", fg="#707070", font=("Segoe UI", 8)).pack(side="left")
        names = [t("name_mode_" + m) for m in self.NAME_MODES]
        mode_cb = ttk.Combobox(name_box, values=names, state="readonly", width=self.chars_for(names))
        mode_cb.current(self.NAME_MODES.index(r["name_mode"].get()) if r["name_mode"].get() in self.NAME_MODES else 0)
        mode_cb.pack(side="left", padx=(4, 4))
        ent = ttk.Entry(name_box, textvariable=r["label"], width=16)
        ent.pack(side="left")
        mid.add(name_box)

        def on_mode(_e=None, r=r, cb=mode_cb, ent=ent):
            mode = self.NAME_MODES[max(0, cb.current())]
            r["name_mode"].set(mode)
            if mode == "id":
                r["label"].set(acc.account_id_label(get_provider(r["provider"]), r))
                ent.configure(state="readonly")
            else:
                ent.configure(state="normal")
                ent.focus_set()
                ent.select_range(0, "end")
        mode_cb.bind("<<ComboboxSelected>>", on_mode)
        if r["name_mode"].get() != "custom":
            ent.configure(state="readonly")
        mid.add(ttk.Checkbutton(mid, text="5h", variable=r["w5h"], style="Card.TCheckbutton"), gap=12)
        mid.add(ttk.Checkbutton(mid, text="7d", variable=r["w7d"], style="Card.TCheckbutton"), gap=4)
        # 3줄: 폴더 · 태그 · 오류
        info = short_path(r["path"], limit=200) + (f"   [{' · '.join(tags)}]" if tags else "")
        err = (self.data.get(entry_key(r)) or {}).get("error")
        if err and not foreign:
            info += "   ⚠ " + tr_error(err)
        path_lbl = elided_label(card, info, bg="#ffffff", fg="#707070", font=("Segoe UI", 8))
        path_lbl.grid(row=2, column=1, sticky="ew", pady=(3, 0))
        # 오른쪽 버튼 칸 (폭 고정: ▲ ▼ ✕ 만) — 어떤 글자 길이에서도 창 안
        right = tk.Frame(card, bg="#ffffff")
        right.grid(row=0, column=2, rowspan=3, sticky="ne", padx=(10, 0))
        ttk.Button(right, text="▲", width=2, command=lambda r=r: self.move_row(r, -1)).pack(side="left")
        ttk.Button(right, text="▼", width=2, command=lambda r=r: self.move_row(r, 1)).pack(side="left")
        ttk.Button(right, text="✕", width=2, command=lambda r=r: self.remove_row(r)).pack(side="left", padx=(4, 0))
        # 할 일 버튼(다시 로그인·상태줄 연결): 1줄 오른쪽에 들어가면 거기, 좁으면 4줄로 내려간다 (둘 중 하나만 보인다)
        acts = []
        if relogin:
            acts.append((t("btn_relogin"), lambda r=r: self.relogin(r)))
        if p.supports_official:
            linked = cc.statusline_installed(r["path"])
            acts.append((t("btn_statusline_uninstall" if linked else "btn_statusline_install"), lambda r=r: self.toggle_statusline(r)))
        if acts:
            inline = tk.Frame(top, bg="#ffffff")
            below = Flow(card, style="Card.TFrame")
            for k, (label, cmd) in enumerate(acts):
                ttk.Button(inline, text=label, command=cmd).pack(side="left", padx=(6 if k else 0, 0))
                below.add(ttk.Button(below, text=label, command=cmd))
            state = {"inline": None}

            def place_acts(_e=None, top=top, svc=svc, dot=dot, inline=inline, below=below, state=state):
                try:
                    tw = top.winfo_width()
                    if tw <= 1:
                        return
                    fits = tw >= svc.winfo_reqwidth() + dot.winfo_reqwidth() + 14 + self.px(110) + inline.winfo_reqwidth() + 8
                    if fits == state["inline"]:
                        return
                    state["inline"] = fits
                    if fits:
                        below.grid_remove()
                        inline.grid(row=0, column=3, sticky="e", padx=(8, 0))
                    else:
                        inline.grid_remove()
                        below.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(4, 0))
                except tk.TclError:
                    pass
            top.bind("<Configure>", place_acts, add="+")
            below.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(4, 0))   # 크기를 알기 전엔 아래 (잘리지 않는 쪽)
        return card

    def remove_row(self, r):
        """항목 삭제. 앱이 만든 계정 폴더면 «폴더도 지울까요?» — 예를 골라도 실제 삭제는 «저장» 때 (버리면 아무것도 안 지운다)."""
        if acc.is_managed(r["path"], CONFIG_DIR):
            ans = messagebox.askyesnocancel(APP_TITLE, t("remove_managed_confirm", path=r["path"]), parent=self.settings_win)
            if ans is None:
                return
            if ans:
                self.pending_delete.append(r["path"])
        self.form_dismissed = acc.dismiss(self.form_dismissed, r)      # «다시 탐색» 이 되살리지 않는다
        self.rows.remove(r)
        self.purge_block_lines({entry_key(x) for x in self.rows})
        self.rebuild_rows()

    def move_row(self, r, delta):
        i = self.rows.index(r)
        j = i + delta
        if 0 <= j < len(self.rows):
            self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
            self.rebuild_rows()

    def merge_rows(self):
        """같은 계정(acct)의 항목을 첫 항목 하나로 — 나머지 폴더는 그 항목의 다른 폴더가 되고, 바 구성의 줄도 옮겨 단다."""
        groups = acc.duplicate_groups(self.rows)
        if not groups:
            return
        remap, drop = {}, set()
        for ix in groups:
            keep = self.rows[ix[0]]
            for i in ix[1:]:
                r = self.rows[i]
                for p_ in acc.entry_paths(r):
                    if acc.norm(p_) not in {acc.norm(q) for q in acc.entry_paths(keep)}:
                        keep["alt_paths"].append(p_)
                if r["enabled"].get():
                    keep["enabled"].set(True)
                remap[entry_key(r)] = entry_key(keep)
                drop.add(i)
        self.rows = [r for i, r in enumerate(self.rows) if i not in drop]
        for bf in getattr(self, "bar_blocks", []):
            for lf in bf["lines"]:
                lf["account"] = remap.get(lf["account"], lf["account"])
        self.rebuild_rows()
        self.rebuild_block_editor()
        self.rescan_label.configure(text=t("merged_n", n=len(drop)))

    # --- 탭 2: 바 구성 (블록 → 줄) ---
    LAYOUT_SAMPLE = [{"provider": "claude_code", "path": "sample-a", "label": "work", "enabled": True, "windows": {}},
                     {"provider": "claude_code", "path": "sample-b", "label": "home", "enabled": True, "windows": {}},
                     {"provider": "codex", "path": "sample-c", "label": "team", "enabled": True, "windows": {}}]

    def build_tab_layout(self, f):
        bar = self.settings["bar"]
        look = bar["look"]
        self.v_layout = self.watch_var(tk.StringVar(value=bar["layout"]))
        self.v_reset_fmt = self.watch_var(tk.StringVar(value=look["reset"]))
        self.v_bar_w = self.watch_var(tk.StringVar(value=str(look["bar_w"])))
        self.v_font = self.watch_var(tk.StringVar(value=str(look["font"])))
        self.v_warn = self.watch_var(tk.StringVar(value=str(look["warn"])))
        self.v_danger = self.watch_var(tk.StringVar(value=str(look["danger"])))
        self.bar_blocks = [self.make_block_form(b) for b in bar["blocks"]]

        row = self.section(f, "sec_layout_presets", 0, hint="layout_presets_hint")
        grid = ttk.Frame(f)
        grid.grid(row=row, column=0, columnspan=4, sticky="ew")
        self.layout_cards = []
        for i, name in enumerate(bm.PRESETS):
            card = tk.Frame(grid, bg="#ffffff", highlightthickness=1, highlightbackground="#d0d0d0", cursor="hand2", padx=6, pady=4)
            cv = tk.Canvas(card, width=self.px(214), height=self.h, bg="#202020", highlightthickness=0, bd=0)
            cv.pack(anchor="w")
            row_ = tk.Frame(card, bg="#ffffff")
            row_.pack(anchor="w", fill="x", pady=(3, 0))
            tk.Label(row_, text=t(f"lp_{name}"), bg="#ffffff", font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left")
            desc = tk.Label(card, text=t(f"lp_{name}_desc"), bg="#ffffff", fg="#707070", font=("Segoe UI", 8), anchor="w",
                            wraplength=self.px(214), justify="left")
            desc.fixed_wrap = True                       # 카드 폭(그림 폭)에 맞춘 줄바꿈 그대로
            desc.pack(anchor="w")
            for wdg in (card, cv, row_, *row_.winfo_children(), *card.winfo_children()):
                wdg.bind("<Button-1>", lambda e, n=name: self.apply_layout_preset(n))
            self.layout_cards.append((name, card, cv))
        self.reflow_cards(grid, [card for _n, card, _cv in self.layout_cards], self.px(214) + self.px(12) + 8)

        row = self.section(f, "sec_layout", row + 1, hint="layout_hint")
        mf = Flow(f, gap=14)
        mf.grid(row=row, column=0, columnspan=4, sticky="ew")
        for val in bm.LAYOUTS:
            mf.add(ttk.Radiobutton(mf, text=t(f"layout_{val}"), variable=self.v_layout, value=val, command=self.on_layout_mode))
        # 블록 편집기 — 탭 전체가 스크롤되므로 따로 스크롤하지 않는다 (폭은 탭 폭에 맞춤)
        self.blocks_frame = tk.Frame(f, bg="#f3f3f3", highlightthickness=1, highlightbackground="#dcdcdc")
        self.blocks_frame.grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        bt = ttk.Frame(f)
        bt.grid(row=row + 2, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.add_block_btn = ttk.Button(bt, text=t("btn_add_block"), command=self.add_block)
        self.add_block_btn.grid(row=0, column=0, sticky="nw")
        hint = ttk.Label(bt, text=t("layout_text_hint"), foreground="#808080", font=("Segoe UI", 8), wraplength=self.px(520), justify="left")
        hint.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        bt.columnconfigure(1, weight=1)

        row = self.section(f, "sec_layout_look", row + 3)
        lf = Flow(f, gap=8)                              # 좁은 창·긴 언어에서는 다음 줄로
        lf.grid(row=row, column=0, columnspan=4, sticky="ew")
        lf.add(ttk.Label(lf, text=t("look_reset")))
        for val in bm.RESET_FORMATS:
            lf.add(ttk.Radiobutton(lf, text=t(f"look_reset_{val}"), variable=self.v_reset_fmt, value=val))
        lf2 = Flow(f, gap=14)
        lf2.grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        for key, var, lo, hi, step, unit in (("look_bar_w", self.v_bar_w, *bm.BAR_W_RANGE, 10, "px"),
                                             ("look_font", self.v_font, *bm.FONT_RANGE, 5, "%"),
                                             ("look_warn", self.v_warn, 1, 99, 5, "%"),
                                             ("look_danger", self.v_danger, 2, 100, 5, "%")):
            g = ttk.Frame(lf2)                           # 이름 · 숫자 · 단위는 한 덩어리로 같이 움직인다
            ttk.Label(g, text=t(key)).pack(side="left", padx=(0, 4))
            ttk.Spinbox(g, from_=lo, to=hi, increment=step, width=5, textvariable=var).pack(side="left")
            ttk.Label(g, text=unit, foreground="#808080").pack(side="left", padx=(2, 0))
            lf2.add(g)
        self.rebuild_block_editor()

    def reflow_cards(self, grid, cards, card_w):
        """카드 열 수를 탭 폭에 맞춘다 (최대 3열, 좁으면 2열·1열 — 오른쪽 카드가 잘리지 않게)."""
        state = {"n": 0}

        def regrid(n):
            if n == state["n"]:
                return
            state["n"] = n
            for c in range(3):
                grid.columnconfigure(c, weight=1 if c < n else 0)
            for i, card in enumerate(cards):
                card.grid(row=i // n, column=i % n, padx=(0, 8) if i % n < n - 1 else 0, pady=(0, 8), sticky="nsew")
        grid.bind("<Configure>", lambda e: regrid(max(1, min(3, e.width // max(1, card_w)))), add="+")
        regrid(3)                                        # 처음엔 3열 (창 크기가 정해지면 맞춘다)

    def make_line_form(self, ln):
        return {"account": ln["account"], "metric": ln["metric"],
                "text": self.watch_var(tk.StringVar(value=ln.get("text") or "")),
                "show": {k: self.watch_var(tk.BooleanVar(value=ln["show"].get(k, True))) for k in bm.SHOW_KEYS}}

    def make_block_form(self, b):
        return {"id": b["id"], "label": self.watch_var(tk.StringVar(value=b.get("label") or "")),
                "tail": self.watch_var(tk.BooleanVar(value=b.get("tail", False))),
                "lines": [self.make_line_form(ln) for ln in b["lines"]]}

    def bar_form_value(self, entries=None):
        """바 구성 탭의 값 → settings["bar"] (정리·없는 계정 줄 제거까지)."""
        if not hasattr(self, "v_layout"):
            return self.settings["bar"]
        entries = entries if entries is not None else self.form_entries()
        look = bm.sanitize_look({"reset": self.v_reset_fmt.get(), "bar_w": self.v_bar_w.get(), "font": self.v_font.get(),
                                 "warn": self.v_warn.get(), "danger": self.v_danger.get()})
        blocks = [{"id": bf["id"], "label": bf["label"].get(), "tail": bf["tail"].get(),
                   "lines": [{"account": lf["account"], "metric": lf["metric"], "text": lf["text"].get(),
                              "show": {k: v.get() for k, v in lf["show"].items()}} for lf in bf["lines"]]}
                  for bf in self.bar_blocks]
        bar = bm.sanitize_bar({"layout": self.v_layout.get(), "blocks": blocks, "look": look})
        return bm.drop_accounts(bar, {entry_key(e) for e in entries})

    def account_choices(self):
        return [(entry_key(r), f"{get_provider(r['provider']).short} · {r['label'].get().strip() or r['path']}") for r in self.rows]

    def metric_choices(self):
        return bm.metric_choices(self.data)

    def rebuild_block_editor(self):
        if not getattr(self, "blocks_frame", None):
            return
        for child in self.blocks_frame.winfo_children():
            child.destroy()
        custom = self.v_layout.get() == "custom"
        self.add_block_btn.configure(state="normal" if custom and len(self.bar_blocks) < bm.MAX_BLOCKS else "disabled")
        if not custom:
            lbl = tk.Label(self.blocks_frame, text=t("layout_auto_note"), bg="#f3f3f3", fg="#606060", font=("Segoe UI", 9),
                           wraplength=self.px(660), justify="left")
            lbl.wrap_extra = 10 + 2 + 4                  # 블록 칸의 오른쪽 여백·테두리
            lbl.pack(anchor="w", padx=10, pady=10)
            self.fit_wraps(self.blocks_frame)
            return
        accs, mets = self.account_choices(), self.metric_choices()
        self._combos = []
        for bi, bf in enumerate(self.bar_blocks):
            card = tk.Frame(self.blocks_frame, bg="#ffffff", highlightthickness=1, highlightbackground="#dcdcdc", padx=8, pady=4)
            card.pack(fill="x", padx=6, pady=(6, 0))
            head = tk.Frame(card, bg="#ffffff")
            head.pack(fill="x")
            for txt, cmd in (("✕", lambda b=bf: self.remove_block(b)), ("▼", lambda b=bf: self.move_block(b, 1)),
                             ("▲", lambda b=bf: self.move_block(b, -1))):   # 오른쪽 버튼을 먼저 — 좁아져도 버튼은 안 잘린다
                ttk.Button(head, text=txt, width=2, command=cmd).pack(side="right")
            hf = Flow(head, gap=10, style="Card.TFrame")  # 버튼을 뺀 나머지 폭에서, 넘치면 다음 줄로
            hf.pack(side="left", fill="x", expand=True)
            hf.add(tk.Label(hf, text=t("block_n", n=bi + 1), bg="#ffffff", font=("Segoe UI", 9, "bold")))
            g = tk.Frame(hf, bg="#ffffff")
            tk.Label(g, text=t("block_label"), bg="#ffffff", fg="#707070", font=("Segoe UI", 8)).pack(side="left", padx=(0, 2))
            self.token_combo(g, bf["label"], self.BLOCK_LABEL_CHOICES, width=14).pack(side="left")
            hf.add(g)
            hf.add(ttk.Checkbutton(hf, text=t("block_tail"), variable=bf["tail"], style="Card.TCheckbutton"))
            for li, lf in enumerate(bf["lines"]):
                lr = tk.Frame(card, bg="#ffffff")
                lr.pack(fill="x", pady=(5, 0))
                for txt, cmd in (("✕", lambda b=bf, l_=lf: self.remove_line(b, l_)), ("▼", lambda b=bf, l_=lf: self.move_line(b, l_, 1)),
                                 ("▲", lambda b=bf, l_=lf: self.move_line(b, l_, -1))):
                    ttk.Button(lr, text=txt, width=2, command=cmd).pack(side="right")
                tk.Label(lr, text=f"{li + 1}", bg="#ffffff", fg="#909090", width=2).pack(side="left")
                ca = ttk.Combobox(lr, values=[n for _, n in accs], state="readonly", width=18)
                ca.pack(side="left")
                ia = next((i for i, (k, _) in enumerate(accs) if k == lf["account"]), -1)
                if ia >= 0:
                    ca.current(ia)
                ca.bind("<<ComboboxSelected>>", lambda e, lf=lf, c=ca: self.on_line_account(lf, c))
                cm = ttk.Combobox(lr, values=[n for _, n in mets], state="readonly", width=11)
                cm.pack(side="left", padx=(4, 0))
                im = next((i for i, (k, _) in enumerate(mets) if k == lf["metric"]), -1)
                if im >= 0:
                    cm.current(im)
                else:
                    cm.set(bm.metric_name(lf["metric"]))
                cm.bind("<<ComboboxSelected>>", lambda e, lf=lf, c=cm, m=mets: self.on_line_metric(lf, c, m))
                self._combos.append((ca, cm, lf))
                lr2 = Flow(card, gap=6, style="Card.TFrame")  # 둘째 줄: 줄 글자 · 보일 요소 (좁으면 다음 줄로)
                lr2.pack(fill="x", pady=(2, 0), padx=(self.px(20), 0))
                g = tk.Frame(lr2, bg="#ffffff")
                tk.Label(g, text=t("line_text"), bg="#ffffff", fg="#707070", font=("Segoe UI", 8)).pack(side="left", padx=(0, 2))
                self.token_combo(g, lf["text"], self.LINE_TEXT_CHOICES, width=16).pack(side="left")
                lr2.add(g)
                for k in bm.SHOW_KEYS:
                    lr2.add(ttk.Checkbutton(lr2, text=t(f"show_{k}"), variable=lf["show"][k], style="Card.TCheckbutton"))
            ab = ttk.Button(card, text=t("btn_add_line"), command=lambda b=bf: self.add_line(b))
            ab.pack(anchor="w", pady=(4, 2))
            if len(bf["lines"]) >= bm.MAX_LINES:
                ab.configure(state="disabled")
        if not self.bar_blocks:
            tk.Label(self.blocks_frame, text=t("layout_empty"), bg="#f3f3f3", fg="#a05020", font=("Segoe UI", 9)).pack(anchor="w", padx=10, pady=10)
        self.preview_dirty()

    # 줄 글자·블록 라벨: 저장 값(토큰)  ↔  보이는 이름. 목록에 없는 글자는 그대로(직접 입력 — 토큰도 쓸 수 있다)
    LINE_TEXT_CHOICES = (("", "txt_metric"), ("{metric}", "txt_metric"), ("{account}", "txt_account"), ("{service} {account}", "txt_service_account"),
                         ("{account} {metric}", "txt_account_metric"))
    BLOCK_LABEL_CHOICES = (("", "txt_none"), ("{service}", "txt_service"), ("{account}", "txt_account"))

    @staticmethod
    def chars_for(texts, minimum=0):
        """콤보 폭(글자 수 단위 = «0» 폭)을 실제 글자 폭으로 — 한글·일본어는 «0» 보다 넓어 len() 으로 잡으면 잘린다."""
        import tkinter.font as tkfont
        try:
            f = tkfont.nametofont("TkDefaultFont")
            unit = max(1, f.measure("0"))
            need = max((f.measure(x) for x in texts), default=0)
            return max(minimum, -(-need // unit) + 2)
        except tk.TclError:
            return max(minimum, max((len(x) for x in texts), default=0) + 2)

    def token_combo(self, parent, var, choices, width=14):
        """토큰({account} 등)을 일반 이름(«계정 이름» 등)으로 보여 주는 편집 가능한 콤보. var 에는 저장 값(토큰)이 든다."""
        to_name = {raw: t(key) for raw, key in choices}
        to_raw = {}
        for raw, key in choices:
            to_raw.setdefault(t(key), raw)                 # 같은 이름이 둘이면 앞의 저장 값 («» 와 {metric} 은 같은 뜻)
        shown = tk.StringVar(value=to_name.get(var.get(), var.get()))
        cb = ttk.Combobox(parent, textvariable=shown, values=list(to_raw), width=self.chars_for(list(to_raw), width))

        def sync(*_):
            raw = to_raw.get(shown.get(), shown.get())
            if var.get() != raw:
                var.set(raw)
        shown.trace_add("write", sync)
        cb.shown_var = shown                               # 참조 유지 (변수가 GC 되지 않게)
        return cb

    def refresh_block_editor_choices(self):
        """계정 라벨·목록이 바뀌면 콤보 글자만 다시 (선택은 키로 유지)."""
        if not getattr(self, "blocks_frame", None) or not getattr(self, "_combos", None):
            return
        accs = self.account_choices()
        for ca, _cm, lf in self._combos:
            try:
                ca.configure(values=[n for _, n in accs])
                ia = next((i for i, (k, _) in enumerate(accs) if k == lf["account"]), -1)
                if ia >= 0:
                    ca.current(ia)
                else:
                    ca.set("")
            except tk.TclError:
                pass

    def on_line_account(self, lf, combo):
        accs = self.account_choices()
        if 0 <= combo.current() < len(accs):
            lf["account"] = accs[combo.current()][0]
            self.preview_dirty()

    def on_line_metric(self, lf, combo, mets=None):
        mets = mets if mets is not None else self.metric_choices()      # 콤보를 만들 때의 목록 (그 뒤 조회로 목록이 늘어도 어긋나지 않게)
        if 0 <= combo.current() < len(mets):
            lf["metric"] = mets[combo.current()][0]
            self.preview_dirty()

    def default_line_account(self, bf=None):
        if bf and bf["lines"]:
            return bf["lines"][-1]["account"]
        on = [r for r in self.rows if r["enabled"].get()] or self.rows
        return entry_key(on[0]) if on else ""

    def add_block(self):
        if len(self.bar_blocks) >= bm.MAX_BLOCKS:
            return
        acct = self.default_line_account()
        if not acct:
            return
        bid = bm.next_block_id([{"id": b["id"]} for b in self.bar_blocks])
        self.bar_blocks.append(self.make_block_form(bm.new_block([bm.new_line(acct, "7d")], "", bid)))
        self.rebuild_block_editor()

    def remove_block(self, bf):
        self.bar_blocks.remove(bf)
        self.rebuild_block_editor()

    def move_block(self, bf, delta):
        i = self.bar_blocks.index(bf)
        j = i + delta
        if 0 <= j < len(self.bar_blocks):
            self.bar_blocks[i], self.bar_blocks[j] = self.bar_blocks[j], self.bar_blocks[i]
            self.rebuild_block_editor()

    def add_line(self, bf):
        if len(bf["lines"]) >= bm.MAX_LINES:
            return
        acct = self.default_line_account(bf)
        if acct:
            bf["lines"].append(self.make_line_form(bm.new_line(acct, "7d")))
            self.rebuild_block_editor()

    def remove_line(self, bf, lf):
        bf["lines"].remove(lf)
        if not bf["lines"]:
            self.bar_blocks.remove(bf)
        self.rebuild_block_editor()

    def move_line(self, bf, lf, delta):
        i = bf["lines"].index(lf)
        j = i + delta
        if 0 <= j < len(bf["lines"]):
            bf["lines"][i], bf["lines"][j] = bf["lines"][j], bf["lines"][i]
            self.rebuild_block_editor()

    def purge_block_lines(self, valid_keys):
        for bf in list(getattr(self, "bar_blocks", [])):
            bf["lines"] = [lf for lf in bf["lines"] if lf["account"] in valid_keys]
            if not bf["lines"]:
                self.bar_blocks.remove(bf)
        self.rebuild_block_editor()

    def on_layout_mode(self):
        """«직접 구성» 으로 처음 바꾸면 지금 자동 모습(계정마다 블록)에서 시작한다."""
        if self.v_layout.get() == "custom" and not self.bar_blocks:
            ents = [e for e in self.form_entries() if e["enabled"]]
            blocks = bm.materialize_auto(ents, entry_key, self.data, self.v_scoped.get() if hasattr(self, "v_scoped") else True,
                                         self.v_label.get() if hasattr(self, "v_label") else False)
            self.bar_blocks = [self.make_block_form(b) for b in blocks]
        self.rebuild_block_editor()

    def apply_layout_preset(self, name):
        ents = [e for e in self.form_entries() if e["enabled"]]
        bar = bm.preset_bar(name, ents, entry_key, lambda e: get_provider(e["provider"]).short, self.bar_form_value()["look"])
        if bar["layout"] == "custom":
            self.bar_blocks = [self.make_block_form(b) for b in bar["blocks"]]
        self.v_layout.set(bar["layout"])
        self.rebuild_block_editor()

    def layout_sample_data(self, entries):
        now = datetime.now().replace(microsecond=0)
        from datetime import timedelta
        pcts = ((42.0, 71.0), (12.0, 38.0), (18.0, 64.0))
        out = {}
        for i, e in enumerate(entries):
            p5, p7 = pcts[i % len(pcts)]
            wins = [{"key": "5h", "pct": p5, "resets_at": now + timedelta(hours=2)}, {"key": "7d", "pct": p7, "resets_at": now + timedelta(days=3)}]
            out[entry_key(e)] = {"usage": {"windows": wins, "scoped": [], "fetched_at": now}, "error": None, "saved_at": None}
        return out

    def refresh_layout_cards(self, S):
        """원클릭 프리셋 카드: 지금 켜진 계정(없으면 예시 계정 3개)을 그 프리셋으로 그린 그림 + 지금 구성과 같으면 강조."""
        if not getattr(self, "layout_cards", None):
            return
        ents = [e for e in S["entries"] if e["enabled"]]
        data = None
        if not ents:
            ents = [dict(e) for e in self.LAYOUT_SAMPLE]
            data = self.layout_sample_data(ents)
        short = lambda e: get_provider(e["provider"]).short
        mixed = self.interleave_by_service(ents)
        for name, card, cv in self.layout_cards:
            pb = bm.preset_bar(name, ents, entry_key, short, S["bar"]["look"])
            # 서비스별 묶음 프리셋은 같은 서비스의 계정 여럿(한 블록에 여러 줄)이 보여야 모양이 드러난다
            order = sorted(ents, key=lambda e: [x["provider"] for x in ents].index(e["provider"])) \
                if name in ("service_weekly", "session") else mixed
            try:
                self.draw_layout_card(cv, S, name, ents, order, pb, data)
            except Exception as e:
                applog.warn("layout_card", e)
            on = bool(S["entries"]) and bm.same_layout(S["bar"], pb)
            card.configure(highlightbackground="#3b82f6" if on else "#d0d0d0", highlightthickness=2 if on else 1)

    CARD_MIN_SHRINK = 0.65                              # 프리셋 카드 그림을 이보다 더 줄여야 하면 계정 수를 줄여 그린다

    @staticmethod
    def card_bar(bar):
        """카드 그림용으로 좁힌 사본 — 구조(블록·줄)는 그대로, 막대를 짧게 하고 리셋 시각은 뺀다 (실제 모양은 맨 위 미리보기)."""
        b = json.loads(json.dumps(bar))
        b["look"]["bar_w"] = min(b["look"].get("bar_w", 90), 44)
        for blk in b.get("blocks") or []:
            for ln in blk.get("lines") or []:
                ln.setdefault("show", {})["reset"] = False
        return b

    @staticmethod
    def interleave_by_service(ents):
        """서비스를 번갈아 (Claude1, Codex1, Claude2, …) — 계정 몇 개만 그릴 때도 여러 서비스가 보이게."""
        groups = {}
        for e in ents:
            groups.setdefault(e["provider"], []).append(e)
        out, i = [], 0
        while len(out) < len(ents):
            for g in groups.values():
                if i < len(g):
                    out.append(g[i])
            i += 1
        return out

    def draw_layout_card(self, cv, S, name, ents, order, pb, data):
        """프리셋 카드 그림 하나 — 카드 폭 안에 다 들어가게. 모든 계정을 그려 보고, 많이 줄여야 하면 앞쪽 계정 몇 개만 그리고
        오른쪽에 «+N». 그래도 넘치면 같은 비율로 줄인다 (render_fit). 오른쪽이 잘리지 않는다."""
        W, H = int(cv["width"]), int(cv["height"])
        short = lambda e: get_provider(e["provider"]).short
        for k in range(len(order), 0, -1):
            sub = ents if k == len(order) else order[:k]
            bar = pb if k == len(order) else bm.preset_bar(name, sub, entry_key, short, S["bar"]["look"])
            bar = self.card_bar(bar)
            S2 = dict(S, bar=bar, display_mode="all")
            room = W if k == len(order) else W - self.px(26)
            need = self.render_preview(cv, S2, H, entries=sub, data=data)
            if need * self.CARD_MIN_SHRINK <= room or k == 1:
                if need > room:
                    self.render_fit(cv, S2, H, room, entries=sub, data=data)
                if k < len(order):
                    cv.create_text(W - self.px(4), H // 2, text=f"+{len(order) - k}", fill="#a0a0a0",
                                   font=self.font(9, True), anchor="e")
                return k
        return 0

    def render_fit(self, canvas, settings, height, width, **kw):
        """프리셋 카드 그림: 실제 크기로 그려 보고 폭이 넘치면 전체(글자·막대·간격)를 같은 비율로 줄여 다시 그린다 — 오른쪽이 잘리지 않게.
        글자는 픽셀 크기(음수)로 지정해 비율대로 줄고, 줄인 그림은 세로 가운데에 둔다."""
        need = self.render_preview(canvas, settings, height, **kw)
        if need <= width:
            return need
        scale0 = self.scale
        f = 1.0
        try:
            self.font = lambda size, bold=False: ("Segoe UI Semibold" if bold else "Segoe UI",    # 음수 = 이미 px (line_slots)
                                                  size if size < 0 else -max(4, round(size * self.scale * 96 / 72)))
            for _ in range(4):                          # 글자 폭은 정확히 비례하지 않으니 맞을 때까지 몇 번 더 줄인다
                f *= (width - self.px(2)) / max(need, 1)
                self.scale = scale0 * f
                hh = max(8, int(height * f))
                need = self.render_preview(canvas, settings, hh, **kw)
                if need <= width:
                    break
            canvas.move("all", 0, (height - hh) // 2)
        finally:
            self.scale = scale0
            self.__dict__.pop("font", None)
        return need

    def refresh_fixed_combo(self):
        if not getattr(self, "fixed_combo", None) or not self.fixed_combo.winfo_exists():
            return
        names = [n for _, n in self.fixed_choices()]
        self.fixed_combo.configure(values=names)
        if self.v_fixed.get() not in names:
            self.v_fixed.set(names[0] if names else "")

    # --- 탭 2: 표시 · 스타일 ---
    def build_tab_display(self, f):
        st = self.settings["style"]
        self.v_mode = self.watch_var(tk.StringVar(value=self.settings["display_mode"]))
        self.v_slide_sec = self.watch_var(tk.IntVar(value=self.settings["slide_sec"]))
        self.v_label = self.watch_var(tk.BooleanVar(value=st["label"]))
        self.v_scoped = self.watch_var(tk.BooleanVar(value=self.settings["show_scoped"]))
        self.v_bars = self.watch_var(tk.StringVar(value=st["bars"]))
        self.v_label_color = self.watch_var(tk.StringVar(value=st["label_color"]))
        self.v_placement = self.watch_var(tk.StringVar(value=self.settings["placement"]))
        self.v_overflow = self.watch_var(tk.StringVar(value=self.settings["overflow_policy"]))
        self.v_indicator = self.watch_var(tk.StringVar(value=self.settings["switch_indicator"]))
        names = [n for _, n in self.fixed_choices()]
        cur = next((n for k, n in self.fixed_choices() if k == self.settings["fixed_entry"]), names[0] if names else "")
        self.v_fixed = self.watch_var(tk.StringVar(value=cur))

        # 프리셋 카드
        row = self.section(f, "presets_title", 0, hint="presets_hint")
        grid = ttk.Frame(f)
        grid.grid(row=row, column=0, columnspan=4, sticky="ew")
        self.preset_cards = []
        for i, (key, values) in enumerate(self.PRESETS):
            card = tk.Frame(grid, bg="#ffffff", highlightthickness=1, highlightbackground="#d0d0d0", cursor="hand2", padx=8, pady=4)
            cv = tk.Canvas(card, width=self.px(214), height=self.px(24), bg="#202020", highlightthickness=0, bd=0)
            cv.pack(anchor="w")
            self.draw_preset_card(cv, values)
            name_l = tk.Label(card, text=t(f"preset_{key}"), bg="#ffffff", font=("Segoe UI", 9, "bold"), anchor="w")
            name_l.pack(anchor="w", pady=(3, 0))
            desc = tk.Label(card, text=t(f"preset_{key}_desc"), bg="#ffffff", fg="#707070", font=("Segoe UI", 8), anchor="w",
                            wraplength=self.px(214), justify="left")    # 이름 아래 줄 (한 줄에 두면 긴 언어에서 잘린다)
            desc.fixed_wrap = True
            desc.pack(anchor="w")
            for wdg in (card, cv, name_l, desc):
                wdg.bind("<Button-1>", lambda e, v=values: self.apply_preset(v))
            self.preset_cards.append((key, values, card))
        self.reflow_cards(grid, [c for _k, _v, c in self.preset_cards], self.px(214) + 16 + 8 + 2)

        # 표시 방식
        row = self.section(f, "sec_mode", row + 1)
        mf = Flow(f, gap=14, vgap=4)                     # 좁으면 한 열로
        mf.grid(row=row, column=0, columnspan=4, sticky="ew")
        for i, mode in enumerate(MODES):
            rb = tk.Radiobutton(mf, text=t(f"mode_{mode}"), variable=self.v_mode, value=mode, anchor="w", justify="left",
                                wraplength=self.px(320))
            rb.fixed_wrap = True
            mf.add(rb)
        sub = Flow(f, gap=18)
        sub.grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        g = ttk.Frame(sub)
        ttk.Label(g, text=t("slide_hint_pre")).pack(side="left")
        ttk.Spinbox(g, from_=5, to=3600, increment=5, width=6, textvariable=self.v_slide_sec).pack(side="left", padx=(6, 4))
        ttk.Label(g, text=t("slide_hint"), foreground="#808080", font=("Segoe UI", 8)).pack(side="left")
        sub.add(g)
        g = ttk.Frame(sub)
        ttk.Label(g, text=t("fixed_hint")).pack(side="left")
        self.fixed_combo = ttk.Combobox(g, textvariable=self.v_fixed, values=names, state="readonly", width=24)
        self.fixed_combo.pack(side="left", padx=(6, 0))
        sub.add(g)
        for r_, (lab, var, vals, key) in enumerate((("placement_label", self.v_placement, PLACEMENTS, "placement_{}"),
                                                     ("overflow_label", self.v_overflow, OVERFLOW_POLICIES, "policy_{}"),
                                                     ("indicator_label", self.v_indicator, INDICATORS, "indicator_{}"))):
            fr = Flow(f, gap=10)
            fr.grid(row=row + 2 + r_, column=0, columnspan=4, sticky="ew", pady=(4 if r_ == 0 else 2, 0))
            fr.add(ttk.Label(fr, text=t(lab)))
            for val in vals:
                fr.add(ttk.Radiobutton(fr, text=t(key.format(val)), variable=var, value=val))

        # 모양
        row = self.section(f, "sec_look", row + 5)
        lf = ttk.Frame(f)
        lf.grid(row=row, column=0, columnspan=4, sticky="ew")
        ttk.Checkbutton(lf, text=t("style_label"), variable=self.v_label).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(lf, text=t("item_scoped"), variable=self.v_scoped).grid(row=1, column=0, sticky="w", pady=(2, 0))
        brow = Flow(f, gap=10)
        brow.grid(row=row + 1, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        brow.add(ttk.Label(brow, text=t("style_bars")))
        for val in BAR_STYLES:
            brow.add(ttk.Radiobutton(brow, text=t(f"style_bars_{val}"), variable=self.v_bars, value=val))
        crow = ttk.Frame(brow)                           # 색 고르기는 한 덩어리
        brow.add(crow, gap=22)
        ttk.Label(crow, text=t("style_colors")).pack(side="left")
        for key, var in (("style_label_color", self.v_label_color),):
            ttk.Label(crow, text=t(key)).pack(side="left", padx=(10, 4))
            chip = tk.Label(crow, width=3, relief="solid", bd=1, bg=var.get() or "#e0e0e0")
            chip.pack(side="left")
            var.trace_add("write", lambda *a, v=var, c=chip: c.configure(bg=v.get() or "#e0e0e0"))
            ttk.Button(crow, text=t("style_pick"), width=7, command=lambda v=var: self.pick_color(v)).pack(side="left", padx=(4, 0))
            ttk.Button(crow, text=t("style_reset"), width=5, command=lambda v=var: v.set("")).pack(side="left", padx=(2, 0))

    def pick_color(self, var):
        rgb, hexv = colorchooser.askcolor(color=var.get() or None, parent=self.settings_win)
        if hexv:
            var.set(hexv)

    # --- 탭 3: 데이터 ---
    def build_tab_data(self, f):
        row = self.section(f, "sec_data_source", 0)
        self.v_ds = self.watch_var(tk.StringVar(value=self.settings["data_source"]))
        self.v_hide = self.watch_var(tk.BooleanVar(value=self.settings["official_hide_unsupported"]))
        for i, (val, key) in enumerate((("api", "ds_api"), ("official", "ds_official"))):
            tk.Radiobutton(f, text=t(key), variable=self.v_ds, value=val, anchor="w", justify="left",
                           wraplength=self.px(660)).grid(row=row + i, column=0, columnspan=4, sticky="w", pady=1)
        ttk.Checkbutton(f, text=t("ds_hide_unsupported"), variable=self.v_hide).grid(row=row + 2, column=0, columnspan=4, sticky="w", pady=(4, 0))
        row = self.section(f, "sec_status", row + 3)
        self.status_label = ttk.Label(f, text="", justify="left", foreground="#404040", font=("Segoe UI", 9), wraplength=self.px(680))
        self.status_label.grid(row=row, column=0, columnspan=4, sticky="w")
        ttk.Button(f, text=t("btn_recheck"), command=lambda: self.refresh_async(manual=True)).grid(row=row + 1, column=0, sticky="w", pady=(8, 0))
        self.fill_status()
        ttk.Label(f, text=t("unofficial_note"), foreground="#808080", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 2, column=0, columnspan=4, sticky="w", pady=(14, 0))

    # --- 탭 4: 시작 · 언어 ---
    def build_tab_startup(self, f, install_mode):
        row = self.section(f, "sec_startup", 0)
        self.v_auto = tk.BooleanVar(value=True if install_mode else os.path.exists(STARTUP_LNK))
        ttk.Checkbutton(f, text=t("autostart"), variable=self.v_auto).grid(row=row, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text=t("run_location", dir=APP_DIR), foreground="#808080", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 1, column=0, columnspan=4, sticky="w", pady=(4, 0))
        row = self.section(f, "sec_language", row + 2)
        self.lang_codes = ["auto"] + list(SUPPORTED)
        names = [t("lang_auto")] + [LANG_NAMES[c] for c in SUPPORTED]
        self.v_lang = self.watch_var(tk.StringVar(value=names[self.lang_codes.index(self.settings["language"])]))
        ttk.Combobox(f, textvariable=self.v_lang, values=names, state="readonly", width=20).grid(row=row, column=0, sticky="w")

    # --- 탭 5: 정보 ---
    def build_tab_about(self, f):
        ttk.Label(f, text=f"{APP_TITLE}  v{__version__}", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(f, text=t("app_desc"), foreground="#606060", wraplength=self.px(690), justify="left").grid(row=1, column=0, columnspan=4, sticky="w", pady=(2, 0))
        ttk.Label(f, text=" · ".join(p.name for p in PROVIDERS), foreground="#808080", font=("Segoe UI", 9)).grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        row = self.section(f, "about_transparency", 3)
        for i, key in enumerate(("about_reads", "about_sends", "about_stores", "about_stores_cache", "about_launches")):
            ttk.Label(f, text="•  " + t(key), wraplength=self.px(690), justify="left").grid(row=row + i, column=0, columnspan=4, sticky="w", pady=(0, 3))
        row += 2
        links = ttk.Frame(f)
        links.grid(row=row + 3, column=0, columnspan=4, sticky="w", pady=(10, 0))
        for key, url in (("link_readme", README_URL), ("menu_support", SUPPORT_URL)):
            lk = ttk.Label(links, text=t(key), foreground="#0a66c2", cursor="hand2", wraplength=self.px(690), justify="left")
            lk.pack(anchor="w", pady=(0, 3))
            lk.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))
        bts = ttk.Frame(f)
        bts.grid(row=row + 4, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Button(bts, text=t("btn_why_missing"), command=self.open_help).pack(side="left")
        ttk.Button(bts, text=t("btn_open_logs"), command=self.open_logs).pack(side="left", padx=(6, 0))
        ttk.Label(f, text=t("tos_note"), foreground="#a05020", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 5, column=0, columnspan=4, sticky="w", pady=(14, 0))
        ttk.Label(f, text=t("about_remove"), foreground="#606060", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 6, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(f, text=t("unofficial_note"), foreground="#808080", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 7, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(f, text=t("trademark_note"), foreground="#808080", font=("Segoe UI", 8), justify="left", wraplength=self.px(690)).grid(
            row=row + 8, column=0, columnspan=4, sticky="w", pady=(4, 0))

    def open_logs(self):
        """오류 로그 폴더를 탐색기로 연다 (없으면 만든다). 이슈에 첨부할 error.log 가 여기 있다."""
        try:
            os.makedirs(applog.LOG_DIR, exist_ok=True)
            os.startfile(applog.LOG_DIR)
        except Exception as e:
            applog.warn("open_logs", e)

    # --- 항목 조작 ---
    def toggle_statusline(self, r):
        """그 계정 폴더의 settings.json 에 statusLine 내보내기를 설치/해제한다 — 반드시 확인 대화상자 뒤에."""
        path = r["path"]
        sp, bp = cc.settings_path(path), cc.backup_path(path)
        try:
            if cc.statusline_installed(path):
                if not messagebox.askyesno(APP_TITLE, t("statusline_confirm_uninstall", path=sp), parent=self.settings_win):
                    return
                cc.statusline_uninstall(path)
                messagebox.showinfo(APP_TITLE, t("statusline_done_uninstall"), parent=self.settings_win)
            else:
                if not messagebox.askyesno(APP_TITLE, t("statusline_confirm_install", path=sp, backup=bp), parent=self.settings_win):
                    return
                backup = cc.statusline_install(path, PS1_PATH)
                messagebox.showinfo(APP_TITLE, t("statusline_done_install", backup=backup), parent=self.settings_win)
        except Exception as e:
            messagebox.showerror(APP_TITLE, t("statusline_failed", e=e), parent=self.settings_win)
        self.rebuild_rows()
        self.fill_status()

    def add_found_row(self, p, d):
        """폴더 하나를 폼 목록에 → ("known" | "attached" | "added", 행). 같은 계정이면 그 행의 다른 폴더로 붙인다."""
        view = list(self.rows)
        st, e = acc.add_found(view, p, d)
        if st == "added":
            r = self.row_from_entry(e)
            self.rows.append(r)
            return st, r
        return st, e

    def add_folder_dialog(self):
        p = self.pick_provider()
        if not p:
            return
        d = filedialog.askdirectory(parent=self.settings_win, title=t("dialog_pick_folder", name=p.name, file=p.cred_file),
                                    initialdir=os.path.expanduser("~"))
        if not d:
            return
        d = os.path.abspath(d)
        if (p.id, acc.norm(d)) in acc.known_dirs(self.rows):
            messagebox.showinfo(APP_TITLE, t("dup_folder"), parent=self.settings_win)
            return
        if not os.path.isfile(os.path.join(d, p.cred_file)):
            if not messagebox.askyesno(APP_TITLE, t("no_cred_confirm", file=p.cred_file, name=p.name), parent=self.settings_win):
                return
        self.form_dismissed = acc.undismiss(self.form_dismissed, p, d)    # 직접 추가한 폴더는 삭제 목록에서 뺀다
        st, r = self.add_found_row(p, d)
        if st == "attached":
            messagebox.showinfo(APP_TITLE, t("attached_same_account", label=r["label"].get()), parent=self.settings_win)
        self.rebuild_rows()

    def pick_provider(self, title_key="pick_provider_title", body_key="pick_provider_body"):
        """«폴더 추가…»·«계정 추가…» 앞에 어느 서비스인지 고르는 작은 대화상자."""
        dlg = tk.Toplevel(self.settings_win)
        dlg.title(t(title_key))
        dlg.transient(self.settings_win)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)
        fr = ttk.Frame(dlg, padding=16)
        fr.pack()
        ttk.Label(fr, text=t(body_key)).pack(anchor="w", pady=(0, 8))
        v = tk.StringVar(value=PROVIDERS[0].id)
        for p in PROVIDERS:
            ttk.Radiobutton(fr, text=f"{p.name}  ({p.cred_file})", variable=v, value=p.id).pack(anchor="w")
        result = {"ok": False}
        bt = ttk.Frame(fr)
        bt.pack(anchor="e", pady=(12, 0))
        ttk.Button(bt, text=t("btn_ok"), command=lambda: (result.update(ok=True), dlg.destroy())).pack(side="left", padx=(0, 6))
        ttk.Button(bt, text=t("btn_cancel"), command=dlg.destroy).pack(side="left")
        dlg.update_idletasks()
        dlg.geometry(f"+{self.settings_win.winfo_rootx() + 60}+{self.settings_win.winfo_rooty() + 80}")
        dlg.grab_set()
        self.settings_win.wait_window(dlg)
        return get_provider(v.get()) if result["ok"] else None

    def rescan(self):
        """«다시 탐색» — 사용자가 누른 것이므로 전에 지운 계정도 다시 붙인다. 같은 계정의 폴더는 그 항목에 붙인다.
        폴더의 로그인 계정이 바뀐 것도 여기서 확정한다(reconcile_rows)."""
        changed = self.reconcile_rows()
        added = attached = skipped = 0
        dismissed = set(self.form_dismissed)
        for p in discovery_providers():
            try:
                found = p.discover_sources()
            except Exception:
                found = []
            for d, _src in found:
                if acc.is_dismissed(dismissed, p, d):       # 사용자가 삭제한 계정은 건너뛴다
                    skipped += 1
                    continue
                st, _ = self.add_found_row(p, d)
                added += st == "added"
                attached += st == "attached"
        self.rebuild_rows()
        msg = t("rescan_found", n=added) if added else t("rescan_none")
        if skipped:
            msg += "  " + t("rescan_skipped_removed", n=skipped)
        if attached:
            msg += "  " + t("rescan_attached", n=attached)
        if changed:
            msg += "  " + t("account_changed_applied", n=changed)
        self.rescan_label.configure(text=msg)

    def restore_removed(self):
        """«삭제한 계정 복원» — 삭제 목록을 비우고 다시 탐색한다."""
        self.form_dismissed = []
        self.rescan()

    def reconcile_rows(self, only=None):
        """설정 창 목록에서 폴더의 계정 바뀜을 확정 (accounts.reconcile). 바뀐 폴더 수.
        주 폴더가 다른 계정이 된 행은 그 계정을 따른다 — 라벨은 새 계정 이름으로, 값은 비운다(«저장» 하면 반영).
        다른 계정이 된 다른 폴더는 떼어 그 계정의 행에 붙이거나 새 행으로."""
        adopted, detached = acc.reconcile(self.rows, PROVIDERS, only=only)
        for r in adopted:                               # 이전 값은 «저장» 때 버린다 (apply_settings → forget_entry_data)
            self.row_name_refresh(r)
        for p, d in detached:
            self.add_found_row(p, d)
        return len(adopted) + len(detached)

    def reconcile_saved(self, only):
        """저장된 설정에서 같은 확정 (설정 창이 닫혀 있을 때의 «다시 로그인» 성공). 바뀐 폴더 수."""
        adopted, detached = acc.reconcile(self.settings["entries"], PROVIDERS, only=only)
        for e in adopted:
            self.forget_entry_data(entry_key(e))
        acc.apply_names(self.settings["entries"], PROVIDERS, self.settings["names"])
        for p, d in detached:
            acc.add_found(self.settings["entries"], p, d)
        if adopted or detached:
            save_settings(self.settings)
        return len(adopted) + len(detached)

    def forget_entry_data(self, key):
        """계정이 바뀐 항목의 이전 값·백오프를 버린다 (새 계정의 값은 다음 조회에서)."""
        self.data.pop(key, None)
        self.backoff.ok(key)
        self._cache_sig = None

    # --- «계정 추가» · «다시 로그인» : 공식 CLI 로그인을 새 터미널에서 (앱은 자격증명을 다루지 않는다) ---
    def add_account(self):
        p = self.pick_provider(title_key="add_account_title", body_key="add_account_body")
        if not p:
            return
        if not shutil.which(p.cli_name):
            messagebox.showwarning(APP_TITLE, t("login_cli_missing", cli=p.cli_name, name=p.name,
                                                cmd=acc.manual_login_command(p, os.path.join(acc.accounts_dir(CONFIG_DIR), p.cli_name + "-…"))),
                                   parent=self.settings_win)
            return
        if not messagebox.askokcancel(APP_TITLE, t("add_account_confirm", name=p.name, dir=acc.accounts_dir(CONFIG_DIR),
                                                   cmd=f"{p.cli_name} {' '.join(p.login_args)}", var=p.env_var), parent=self.settings_win):
            return
        try:
            folder = acc.make_managed_dir(CONFIG_DIR, p)
        except Exception as e:
            messagebox.showerror(APP_TITLE, t("login_failed", e=e), parent=self.settings_win)
            return
        self.start_login(p, folder, new=True)

    def relogin(self, r):
        p = get_provider(r["provider"])
        folder = r["path"]
        note = t("relogin_orca_note") if (p.id == "claude_code" and cc.orca_profile_id(folder)) else ""
        how = t("login_how_default", var=p.env_var, dir=folder) if p.is_default_dir(folder) else f"{p.env_var}={folder}"
        if not messagebox.askokcancel(APP_TITLE, t("relogin_confirm", name=p.name, label=r["label"].get(), how=how,
                                                   cmd=f"{p.cli_name} {' '.join(p.login_args)}") + note,
                                      parent=self.settings_win):
            return
        self.start_login(p, folder, new=False)

    def start_login(self, p, folder, new):
        spec = acc.login_spec(p, folder, message=t("login_console_msg", name=p.name, dir=folder), title=f"{APP_TITLE} — {p.name}")
        if spec is None:
            messagebox.showwarning(APP_TITLE, t("login_cli_missing", cli=p.cli_name, name=p.name, cmd=acc.manual_login_command(p, folder)),
                                   parent=self.settings_win)
            if new:
                self.cleanup_empty_managed(folder)
            return
        stamp = acc.cred_stamp(p, folder)
        try:
            proc = acc.launch_login(spec)
        except Exception as e:
            messagebox.showerror(APP_TITLE, t("login_failed", e=e), parent=self.settings_win)
            if new:
                self.cleanup_empty_managed(folder)
            return
        job = {"p": p, "folder": folder, "new": new, "stamp": stamp, "proc": proc, "t0": time.time(), "seen": False}
        self.logins.append(job)
        if getattr(self, "rescan_label", None) and self.settings_win:
            self.rescan_label.configure(text=t("login_waiting", name=p.name))
        self.root.after(LOGIN_WATCH_MS, lambda: self.watch_login(job))

    def cleanup_empty_managed(self, folder):
        """방금 만든 빈 폴더만 조용히 지운다 (안에 뭐라도 있으면 남긴다)."""
        try:
            if acc.is_managed(folder, CONFIG_DIR) and not os.listdir(folder):
                os.rmdir(folder)
        except Exception as e:
            applog.warn("cleanup_empty_managed", e)

    def watch_login(self, job):
        """로그인 파일이 생기거나 바뀌었고 그 안의 토큰이 아직 유효하면 성공 (accounts.login_finished — 수정 시각만으로 판정하지 않는다).
        한 박자 더 기다려 계정 정보 파일까지 쓰이게. 터미널이 먼저 닫히면 중단."""
        p, folder = job["p"], job["folder"]
        if job not in self.logins:
            return
        if acc.login_finished(p, folder, job["stamp"]):
            if job["seen"]:
                self.logins.remove(job)
                self.login_succeeded(job)
                return
            job["seen"] = True
        elif job["proc"].poll() is not None:
            self.logins.remove(job)
            self.login_aborted(job)
            return
        elif time.time() - job["t0"] > LOGIN_WATCH_MAX_SEC:
            self.logins.remove(job)
            if self.settings_win and getattr(self, "rescan_label", None):
                self.rescan_label.configure(text=t("login_timeout"))
            return
        self.root.after(LOGIN_WATCH_MS, lambda: self.watch_login(job))

    def login_succeeded(self, job):
        p, folder = job["p"], job["folder"]
        parent = self.settings_win
        if job["new"]:
            if self.settings_win:
                self.form_dismissed = acc.undismiss(self.form_dismissed, p, folder)
                st, r = self.add_found_row(p, folder)
                label = r["label"].get() if r else ""
                self.rebuild_rows()
            else:
                self.settings["dismissed"] = acc.undismiss(self.settings.get("dismissed") or [], p, folder)
                st, e = acc.add_found(self.settings["entries"], p, folder)
                label = e["label"] if e else ""
                self.settings.setdefault("discovered", [])
                self.settings["discovered"] = sorted(set(self.settings["discovered"] or []) | {f"{p.id}|{acc.norm(folder)}"})
                save_settings(self.settings)
            msg = t("login_attached", label=label) if st == "attached" else t("login_added", name=p.name, label=label)
        else:
            # 같은 폴더에 다른 계정으로 들어갔을 수 있다 — 그 폴더를 가진 항목의 계정을 확정한다
            # (창이 열려 있으면 목록에만 → «저장» 때 반영, 닫혀 있으면 저장된 설정에 바로)
            only = {acc.norm(folder)}
            changed = self.reconcile_rows(only) if self.settings_win else self.reconcile_saved(only)
            if self.settings_win and changed:
                self.rebuild_rows()
            msg = t("login_relogin_done", name=p.name)
            if changed:
                msg += " " + t("account_changed_applied", n=changed)
        if self.settings_win and getattr(self, "rescan_label", None):
            self.rescan_label.configure(text=msg)
        self.notify(msg)
        for k in list(self.data):
            if k.startswith(p.id + "|"):
                self.backoff.ok(k)
        self.root.after(1500, self.refresh_async)
        if parent:
            self.root.after(1600, lambda: self.settings_win and self.rebuild_rows())

    def login_aborted(self, job):
        p, folder = job["p"], job["folder"]
        if self.settings_win and getattr(self, "rescan_label", None):
            self.rescan_label.configure(text=t("login_aborted", name=p.name))
        if job["new"] and acc.is_managed(folder, CONFIG_DIR):
            if not os.listdir(folder):
                self.cleanup_empty_managed(folder)
            elif messagebox.askyesno(APP_TITLE, t("login_aborted_delete", dir=folder), parent=self.settings_win):
                try:
                    acc.remove_managed(folder, CONFIG_DIR)
                except Exception as e:
                    applog.warn("remove_managed", e)
                    messagebox.showerror(APP_TITLE, t("remove_failed", path=folder, e=e), parent=self.settings_win)

    def fill_status(self):
        if not self.settings_win or not hasattr(self, "status_label"):
            return
        lines = []
        for e in self.settings["entries"]:
            p = get_provider(e["provider"])
            info = self.entry_info(e)
            d = self.data.get(entry_key(e)) or {}
            if info["connected"]:
                s = t("status_connected", label=e["label"], name=p.name, plan=info["plan"] or "?",
                      exp=info["expires_at"].strftime("%m/%d %H:%M") if info["expires_at"] else "?")
            else:
                s = t("status_disconnected", label=e["label"], name=p.name, reason=tr_error(info["reason"]))
            if d.get("error"):
                s += t("status_error", err=tr_error(d["error"]))
                if d.get("next_try"):
                    s += " " + t("tt_next_try", time=d["next_try"].strftime("%H:%M"))
                if d.get("usage") and d["usage"].get("fetched_at"):
                    s += " · " + t("tt_cached_ago", ago=bm.age_text((datetime.now() - d["usage"]["fetched_at"]).total_seconds()))
            elif d.get("last_ok"):
                s += t("status_last_ok", time=d["last_ok"].strftime("%H:%M:%S"))
            if len(acc.entry_paths(e)) > 1:
                s += " · " + t("tag_more_folders", n=len(acc.entry_paths(e)) - 1)
            if p.supports_official and cc.statusline_installed(e["path"]):
                s += t("status_statusline_on")
            lines.append(s)
        self.status_label.configure(text="\n".join(lines) if lines else "")

    # --- 저장 / 닫기 ---
    def apply_settings(self, close=False):
        """저장 + 바에 즉시 반영. close=False 면 창은 그대로 두고 «저장됨 ✓» 만 잠깐 보여준다."""
        new = self.form_settings()
        lang_changed = new["language"] != self.settings["language"]
        old_acct = {entry_key(e): e.get("acct") or "" for e in self.settings["entries"]}
        self.settings = new
        self.form_names = dict(new["names"])
        save_settings(self.settings)
        for e in new["entries"]:                           # 다른 계정을 따르게 된 항목 — 이전 계정의 값은 버린다
            k = entry_key(e)
            if old_acct.get(k) and old_acct[k] != (e.get("acct") or ""):
                self.forget_entry_data(k)
        self.apply_pending_deletes()
        try:
            set_autostart(self.v_auto.get())
        except Exception as e:
            tb.message_box(t("autostart_failed", e=e), APP_TITLE, 0x30)
        self._baseline = self.snapshot()
        first = not self.started
        if lang_changed:
            set_language(new["language"])
            self.menu = self.build_menu()
            self.update_tray()
        if first:
            self.close_settings(force=True)
            self.close_help()
            self.start()
            return
        self.cur = 0
        self.data = {k: v for k, v in self.data.items()}   # 값은 유지, 원본이 바뀌었으면 다음 조회가 덮어쓴다
        self.schedule_cycle()
        self.refresh_async()
        self.relayout(force=True)
        if lang_changed:                                   # 바뀐 언어로 설정 창을 다시 연다
            tab = self.nb.index(self.nb.select()) if self.settings_win else 0
            self.close_settings(force=True)
            self.close_help()
            self.root.after(100, lambda: self.open_settings(tab=tab))
            return
        if close:
            self.close_settings(force=True)
            return
        self.fill_status()
        self.saved_label.configure(text=t("btn_saved"))
        self.root.after(2000, lambda: self.saved_label.configure(text="") if self.settings_win else None)

    def apply_pending_deletes(self):
        """«저장» 때만: 지운 항목 중 앱이 만든 계정 폴더를 (확인받은 것만) 지운다. 지금 목록이 아직 쓰는 폴더는 건드리지 않는다.
        그 계정의 사용량 캐시도 남기지 않는다."""
        keep = {acc.norm(p_) for e in self.settings["entries"] for p_ in acc.entry_paths(e)}
        busy = {acc.norm(j["folder"]) for j in self.logins}   # 로그인이 진행 중인 폴더는 지우지 않는다
        failed = []
        for path in self.pending_delete:
            if acc.norm(path) in keep:
                continue
            if acc.norm(path) in busy:
                failed.append(t("remove_skipped_login", path=path))
                continue
            try:
                acc.remove_managed(path, CONFIG_DIR)
            except Exception as e:
                applog.warn("remove_managed", e)
                failed.append(t("remove_failed", path=path, e=e))
        self.pending_delete = []
        if failed:                                         # 실패를 삼키지 않는다
            messagebox.showerror(APP_TITLE, "\n\n".join(failed), parent=self.settings_win)
        live = {entry_key(e) for e in self.settings["entries"]}
        for k in [k for k in self.data if k not in live]:
            self.data.pop(k, None)
        self._cache_sig = None
        self.save_usage_cache(self.settings["entries"])

    def close_settings(self, force=False):
        if not self.settings_win:
            return
        if not force and not getattr(self, "install_mode", False) and self.is_dirty():
            r = messagebox.askyesnocancel(APP_TITLE, t("unsaved_prompt"), parent=self.settings_win)
            if r is None:
                return
            if r:
                self.apply_settings(close=True)
                return
        self.pending_delete = []                           # 저장하지 않고 닫으면 아무것도 지우지 않는다
        try:
            self.settings_win.unbind_all("<MouseWheel>")
        except Exception:
            pass
        self.settings_win.destroy()
        self.settings_win = None
        self.blocks_frame = None
        self.layout_cards = []
        self._combos = []
        try:                                               # 창이 열린 동안 미뤘던 «폴더 계정 바뀜 따라가기»
            if self.follow_accounts():
                self.root.after(300, self.refresh_async)
                self.relayout(force=True)
        except Exception as e:
            applog.warn("follow_accounts", e)

    # --- «계정이 안 보여요?» 안내 창 ---
    def open_help(self):
        if self.help_win:
            self.help_win.lift()
            self.help_win.focus_force()
            return
        w = tk.Toplevel(self.root)
        self.help_win = w
        w.title(f"{APP_TITLE} — {t('help_title')}")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        try:
            w.iconbitmap(ICON_PATH)
        except Exception:
            pass
        f = ttk.Frame(w, padding=18)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=t("help_title"), font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 6))
        ttk.Label(f, text=t("help_intro"), justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        for p in PROVIDERS:
            ttk.Label(f, text=f"■ {p.name}", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 2))
            ttk.Label(f, text=t(p.help_key), justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        ttk.Label(f, text=f"■ {t('help_multi_title')}", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 2))
        ttk.Label(f, text=t("help_multi_body"), justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        ttk.Label(f, text=f"■ {t('help_orca_title')}", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 2))
        ttk.Label(f, text=t("help_orca_body"), justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        ttk.Button(f, text=t("btn_close"), command=self.close_help).pack(anchor="e", pady=(14, 0))
        w.protocol("WM_DELETE_WINDOW", self.close_help)
        w.update_idletasks()
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        w.geometry(f"+{(sw - w.winfo_width()) // 2}+{max(0, (sh - w.winfo_height()) // 2)}")
        w.focus_force()

    def close_help(self):
        if self.help_win:
            self.help_win.destroy()
            self.help_win = None

    def quit(self):
        if self.tray:
            try:
                self.tray.stop()
            except Exception as e:
                applog.warn("tray.stop", e)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def short_path(path, limit=46):
    """설정 창 행에 보일 경로 — 홈은 ~ 로, 길면 가운데를 … 로 (Orca 프로필 경로가 길어 행이 창 밖으로 밀리지 않게)."""
    p = str(path)
    home = os.path.expanduser("~")
    if os.path.normcase(p).startswith(os.path.normcase(home.rstrip("\\/") + os.sep)):
        p = "~" + p[len(home.rstrip("\\/")):]
    if len(p) <= limit:
        return p
    head = (limit - 1) * 2 // 5
    return p[:head] + "…" + p[-(limit - 1 - head):]


def elide_middle(text, measure, width):
    """measure(글자) 가 width(px) 안에 들게 가운데를 … 로 줄인다 (경로·태그·상태처럼 길이를 모르는 글자)."""
    text = str(text)
    if width <= 0 or measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:                                   # 남길 글자 수 n 을 이분 탐색
        n = (lo + hi + 1) // 2
        cand = text[:(n + 1) // 2] + "…" + text[len(text) - n // 2:]
        if measure(cand) <= width:
            lo = n
        else:
            hi = n - 1
    return text[:(lo + 1) // 2] + "…" + text[len(text) - lo // 2:] if lo else "…"


def elided_label(parent, text, **kw):
    """폭을 요구하지 않는 라벨(width=1) — 받은 칸 폭에 맞춰 가운데를 … 로 줄여 보인다. 긴 글자가 옆 열·버튼을 밀어내지 않게.
    전체 글자는 lbl.full_text."""
    import tkinter.font as tkfont
    kw.setdefault("anchor", "w")
    lbl = tk.Label(parent, text=text, width=1, **kw)
    lbl.full_text = str(text)
    f = tkfont.Font(font=lbl.cget("font"))

    def fit(_e=None):
        w = lbl.winfo_width() - 4
        if w > 4:
            shown = elide_middle(lbl.full_text, f.measure, w)
            if lbl.cget("text") != shown:
                lbl.configure(text=shown)
    lbl.bind("<Configure>", fit, add="+")
    return lbl


def follow_wrap(lbl, anchor):
    """줄바꿈 글(라벨·라디오)의 wraplength = 기준 프레임(anchor: 탭 안쪽·창 머리)의 오른쪽 끝까지 남은 폭.
    라벨 자신의 폭이 아니라 기준 프레임 폭으로 재므로 «좁아진 폭 → 더 좁게 줄바꿈» 되먹임이 없다.
    창 크기·DPI·언어가 바뀌어도 설명 글이 창 밖으로 나가지 않는다."""
    if getattr(lbl, "_wrap_anchor", None) is anchor:
        return
    lbl._wrap_anchor = anchor
    pad = getattr(anchor, "wrap_pad", 8)
    extra = getattr(lbl, "wrap_extra", 0)            # 라디오·체크의 표시 칸처럼 글자 앞에 붙는 폭

    def fit(_e=None):
        try:
            if not lbl.winfo_exists() or not anchor.winfo_exists():
                return
            aw = anchor.winfo_width()
            if aw <= 1:
                return
            relx = lbl.winfo_rootx() - anchor.winfo_rootx()
            w = max(80, aw - max(0, relx) - pad - extra)
            if int(float(str(lbl.cget("wraplength")) or 0)) != w:
                lbl.configure(wraplength=w)
        except (tk.TclError, ValueError):
            pass
    lbl.bind("<Configure>", fit, add="+")
    anchor.bind("<Configure>", fit, add="+")


class Flow(ttk.Frame):
    """넘치면 다음 줄로 내려가는 가로 줄 (위젯을 place 로 놓는다). 요청 폭 = 가장 넓은 항목 하나 —
    부모가 가로로 늘려 줘야 한다(grid sticky="ew" / pack fill="x"). 긴 언어·높은 배율·좁은 창에서도 오른쪽이 잘리지 않는다."""

    def __init__(self, parent, gap=6, vgap=3, **kw):
        ttk.Frame.__init__(self, parent, **kw)
        self.gap, self.vgap, self.items = gap, vgap, []
        self.bind("<Configure>", self._layout, add="+")

    def add(self, w, gap=None):
        self.items.append((w, self.gap if gap is None else gap))
        w.bind("<Configure>", self._soon, add="+")     # 항목 크기가 나중에 바뀌어도(안의 위젯이 나중에 붙는 등) 다시 놓는다
        self._layout()
        return w

    def _soon(self, _e=None):
        if not getattr(self, "_pending", False):
            self._pending = True

            def run():
                self._pending = False
                try:
                    if self.winfo_exists():
                        self._layout()
                except tk.TclError:
                    pass
            self.after_idle(run)

    def _layout(self, _e=None):
        items = [(w, g) for w, g in self.items if w.winfo_exists()]
        if not items:
            return
        W = self.winfo_width()
        if W <= 1:                                   # 아직 크기를 모름 — 한 줄로 놓는다
            W = sum(w.winfo_reqwidth() + g for w, g in items)
        lines, cur, x = [], [], 0
        for w, g in items:
            rw = w.winfo_reqwidth()
            if cur and x + g + rw > W:
                lines.append(cur)
                cur, x = [], 0
            x += (g if cur else 0)
            cur.append((w, x))
            x += rw
        lines.append(cur)
        y = 0
        for ln in lines:
            lh = max(w.winfo_reqheight() for w, _x in ln)
            for w, x in ln:
                w.place(in_=self, x=x, y=y + (lh - w.winfo_reqheight()) // 2)
            y += lh + self.vgap
        want_w, want_h = max(w.winfo_reqwidth() for w, _g in items), max(1, y - self.vgap)
        if int(str(self.cget("width")) or 0) != want_w or int(str(self.cget("height")) or 0) != want_h:
            self.configure(width=want_w, height=want_h)


class ScrollArea:
    """세로 스크롤 영역 — 안쪽 프레임의 폭은 보이는 폭에 맞춘다(가로로 넘치지 않게), 높이가 넘치면 스크롤.
    마우스 휠은 설정 창이 한 곳(on_wheel)에서 포인터 아래의 ScrollArea 로 보낸다."""

    def __init__(self, parent, bg="#f3f3f3", padding=(14, 8, 14, 12), width=400, height=300, style=None):
        self.outer = ttk.Frame(parent)
        self.canvas = tk.Canvas(self.outer, highlightthickness=0, bd=0, bg=bg, width=width, height=height)
        self.sb = ttk.Scrollbar(self.outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas, padding=padding, **({"style": style} if style else {}))
        self.inner.wrap_pad = padding[2] + 6          # 줄바꿈 글의 기준 (fit_wraps)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=(0, 0, e.width, e.height)))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.scroll_area = self

    def scroll(self, units):
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(units, "units")
            return True
        return False


def rounded_points(x0, y0, x1, y1, r, segs=6):
    """둥근 사각형 꼭짓점 (Canvas polygon 용)."""
    import math
    r = max(1, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -math.pi / 2), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, math.pi / 2), (x0 + r, y0 + r, math.pi)):
        for k in range(segs + 1):
            a = a0 + (math.pi / 2) * k / segs
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return pts


def single_instance():
    import ctypes
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ai-status-bar")
    return ctypes.windll.kernel32.GetLastError() != 183


# ---------- 자동 시작 (시작프로그램 폴더 바로가기, 프로세스 안 COM — 외부 프로세스를 띄우지 않는다) ----------

def set_autostart(on):
    """시작프로그램 폴더에 바로가기를 만들거나 지운다. 관리자 권한·레지스트리·자기 복사 없음."""
    if not on:
        if os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
        return
    import pythoncom
    from win32com.shell import shell
    if FROZEN:
        target, args = sys.executable, ""
    else:
        target, args = sys.executable, f'"{os.path.abspath(__file__)}"'
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(target)
    link.SetArguments(args)
    link.SetWorkingDirectory(os.path.dirname(target))
    link.SetDescription(APP_TITLE)
    if os.path.exists(ICON_PATH):
        link.SetIconLocation(ICON_PATH, 0)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(STARTUP_LNK, 0)


def first_run():
    """설정 파일이 아직 없으면 (처음 실행) 시작 설정 창을 먼저 보여준다. 이전 이름의 설정이 있으면 조용히 이전한다."""
    if os.path.exists(SETTINGS_PATH):
        return False
    if os.path.exists(OLD_SETTINGS_PATH):
        try:
            save_settings(load_settings())
            return False
        except Exception as e:
            applog.warn("first_run migrate", e)
    return True


def unlink_statusline_all():
    """--unlink-statusline: 설정에 있는 Claude Code 계정 폴더 전부에서 상태줄 연결을 해제한다 (폴더 삭제 전에 실행).
    settings.json 이 없어도 자동 탐색한 폴더를 본다."""
    s = load_settings()
    dirs = [e["path"] for e in s["entries"] if e["provider"] == "claude_code"]
    if not dirs:
        dirs = get_provider("claude_code").discover()
    return cc.unlink_all(dirs)


if __name__ == "__main__":
    if "--autostart" in sys.argv:      # 조용히 자동 시작만 켜고 끝 (배포 스크립트용)
        set_autostart(True)
        sys.exit(0)
    if "--no-autostart" in sys.argv:
        set_autostart(False)
        sys.exit(0)
    if "--unlink-statusline" in sys.argv:   # 제거 전: 계정 폴더 settings.json 의 statusLine 을 원래대로
        unlink_statusline_all()
        sys.exit(0)
    if not single_instance():
        sys.exit(0)
    StatusBar(install_mode=first_run() or "--setup" in sys.argv).run()
