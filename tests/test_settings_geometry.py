"""설정 창 — 실제 위젯 좌표로 «보이는 영역 밖으로 나간 컨트롤 0개» 검사 (탭 × 언어 × 배율 × 창 크기).

1.4.0 에서 «항목» 탭의 ▲▼✕·«상태줄 연결 설치» 가 창 밖으로 잘렸다 (긴 Orca 경로·태그가 열을 밀고, 창은 폭 고정·크기 조절 불가).
여기서는 진짜 Tk 창을 띄우되(화면 밖 위치), 설정 폴더·홈·APPDATA 는 tmp, 계정 폴더·토큰은 가짜, 네트워크·트레이·시작프로그램은 끈다.
배율은 tk scaling + app.scale 로 흉내 낸다 (Windows 테마가 그리는 체크박스 칸 같은 시스템 DPI 요소는 실제 배율과 다를 수 있다).

검사:
- 모든 보이는 컨트롤의 가로 범위가 창 안 · 부모 안 · 스크롤 영역(탭) 안
- 버튼·체크·라디오·콤보·입력칸은 요청 폭만큼 받았는지 (눌려 찌그러지지 않았는지)
- 탭 밖(머리·아래 버튼 줄)은 세로까지 창 안 — «저장»·«닫기» 가 늘 보인다
- 창이 화면(작업 표시줄 제외) 안
"""
import json
import os
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows 작업 표시줄 판 전용", allow_module_level=True)

import tkinter as tk  # noqa: E402

import accounts as acc  # noqa: E402
import ai_status_bar as B  # noqa: E402
import i18n  # noqa: E402
import providers.http as http  # noqa: E402
from providers import claude_code as cc  # noqa: E402

FAR, PAST = 4102444800000, 946684800000
LONG_NAME = "회사-프로젝트-아주-긴-이름-Long-Display-Name-40"[:acc.NAME_MAX]
SCALES = (1.0, 1.25, 1.5, 2.0)
SCREENS = ((1366, 768), (1920, 1080))
CONTROLS = {"Button", "TButton", "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton",
            "TCombobox", "TEntry", "TSpinbox", "Entry", "Spinbox"}
TEXTS = {"Label", "TLabel"}


def claude_dir(path, account, expires=FAR, email=None):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, ".credentials.json"), "w", encoding="utf-8") as f:
        json.dump({"claudeAiOauth": {"accessToken": "fake-not-a-token", "expiresAt": expires,
                                     "accountUuid": account, "organizationUuid": "fake-org"}}, f)
    oa = {"accountUuid": account, "organizationUuid": "fake-org"}
    if email:
        oa["emailAddress"] = email
    with open(os.path.join(path, ".claude.json"), "w", encoding="utf-8") as f:
        json.dump({"oauthAccount": oa}, f)
    return str(path)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("geo")
    home, appdata, cfg = root / "home", root / "appdata", root / "cfg"
    for d in (home, appdata, cfg):
        d.mkdir()
    mp.setenv("USERPROFILE", str(home))
    mp.setenv("APPDATA", str(appdata))
    mp.delenv("CLAUDE_CONFIG_DIR", raising=False)
    mp.delenv("CODEX_HOME", raising=False)
    mp.setattr(B, "CONFIG_DIR", str(cfg))
    mp.setattr(B, "SETTINGS_PATH", str(cfg / "settings.json"))
    mp.setattr(B, "OLD_SETTINGS_PATH", str(root / "old" / "settings.json"))
    mp.setattr(cc, "orca_root", lambda: str(appdata / "orca"))
    mp.setattr(B, "discovery_providers", lambda: [])          # 진짜 홈(~/.claude 등)은 읽지 않는다
    mp.setattr(B, "migrate_old_shortcut", lambda: None)
    mp.setattr(B, "set_autostart", lambda on: None)
    mp.setattr(B.StatusBar, "start_tray", lambda self: None)
    mp.setattr(B.StatusBar, "refresh_async", lambda self, manual=False: None)
    mp.setattr(B.StatusBar, "start", lambda self: None)
    mp.setattr(B.applog, "install_crash_handlers", lambda root: None)
    mp.setattr(B.applog, "LOG_DIR", str(root / "logs"))       # 모듈 범위 픽스처라 conftest(함수 범위)보다 먼저 돈다 — 여기서도 막는다
    mp.setattr(B.applog, "LOG_PATH", str(root / "logs" / "error.log"))
    mp.setattr(B.applog, "_logger", None)

    def blocked(*a, **k):
        raise RuntimeError("network blocked in test")
    mp.setattr(http, "get_json", blocked)

    # 긴 문자열 가짜 데이터: 긴 Orca 경로 + «다른 계정이 된 폴더» 태그 + 만료(다시 로그인) + 긴 사용자 폴더 + 긴 직접 입력 이름
    main = claude_dir(str(home / ".claude"), "fake-A", email="someone@example.test")
    orca_a = claude_dir(str(appdata / "orca" / "claude-profiles" / "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0-fake" / "home"), "fake-A")
    orca_c = claude_dir(str(appdata / "orca" / "claude-profiles" / "9a8b7c6d-5e4f-3a2b-1c0d-ffeeddccbbaa-fake" / "home"),
                        "fake-C", expires=PAST)
    deep = claude_dir(str(home / "아주-긴-폴더-이름-for-a-very-long-path" / "another-quite-long-subfolder-name" / ".claude-work"), "fake-D")
    codex = home / ".codex"
    codex.mkdir()
    (codex / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {}}), encoding="utf-8")
    ents = [
        {"provider": "claude_code", "path": main, "label": "x", "enabled": True, "windows": {}, "alt_paths": [orca_a],
         "acct": acc.acct_id(B.get_provider("claude_code"), main)},
        {"provider": "claude_code", "path": orca_c, "label": "x", "enabled": True, "windows": {}, "alt_paths": [],
         "acct": acc.acct_id(B.get_provider("claude_code"), orca_c)},
        {"provider": "claude_code", "path": deep, "label": "x", "enabled": True, "windows": {}, "alt_paths": [],
         "acct": acc.acct_id(B.get_provider("claude_code"), deep)},
        {"provider": "codex", "path": str(codex), "label": "x", "enabled": True, "windows": {}, "alt_paths": [], "acct": ""},
    ]
    names = {ents[0]["acct"]: LONG_NAME, ents[2]["acct"]: LONG_NAME[::-1]}
    (cfg / "settings.json").write_text(json.dumps({"entries": ents, "names": names, "discovered": []}), encoding="utf-8")
    a = B.StatusBar(install_mode=False)
    claude_dir(orca_a, "fake-A2")                               # 창을 연 뒤 «다른 계정이 된 폴더 1» 태그가 붙게
    k_c = B.entry_key(a.settings["entries"][1])
    a.data[k_c] = {"usage": None, "error": "err_token_expired", "last_ok": None, "saved_at": None, "next_try": None}
    k_d = B.entry_key(a.settings["entries"][2])
    a.data[k_d] = {"usage": None, "error": "err_network", "last_ok": None, "saved_at": None, "next_try": None}
    a.gaps = [(0, 120)]                                          # 빈 공간이 좁다 → 미리보기 설명이 가장 길어지는 경우
    yield a
    try:
        if a.settings_win:
            a.settings_win.destroy()
        a.root.destroy()
    finally:
        mp.undo()


def rect(w):
    return w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()


def offenders(win):
    """보이는 영역 밖으로 나간 위젯 목록 [(설명, ...)]."""
    win.update()
    wx0, wy0, wx1, wy1 = rect(win)
    bad = []
    stack = [(win, None, (wx0, wx1))]           # (위젯, 스크롤 영역 안인지, 가로 허용 범위)
    while stack:
        w, in_scroll, (cx0, cx1) = stack.pop()
        if not w.winfo_ismapped():
            continue
        x0, y0, x1, y1 = rect(w)
        cls = w.winfo_class()
        name = f"{cls} {str(w)[-40:]} text={str(w.cget('text'))[:30]!r}" if "text" in w.keys() else f"{cls} {str(w)[-40:]}"
        if w is not win and (cls in CONTROLS or cls in TEXTS or cls == "Canvas"):
            if x0 < cx0 - 1 or x1 > cx1 + 1:
                bad.append(("x-outside", name, (x0, x1), (cx0, cx1)))
            if in_scroll is None and (y0 < wy0 - 1 or y1 > wy1 + 1):
                bad.append(("y-outside", name, (y0, y1), (wy0, wy1)))
            if cls in CONTROLS and w.winfo_width() < w.winfo_reqwidth() - 1:
                bad.append(("squeezed", name, w.winfo_width(), w.winfo_reqwidth()))
            if cls in TEXTS and str(w.cget("width")) != "1" and w.winfo_width() < w.winfo_reqwidth() - 1:   # width=1 = 가운데 … 로 줄이는 라벨
                bad.append(("text-cut", name, w.winfo_width(), w.winfo_reqwidth()))
        # 자식의 허용 범위 = 이 위젯 안 (스크롤 캔버스면 보이는 폭)
        nx0, nx1 = max(cx0, x0), min(cx1, x1)
        sa = getattr(w, "scroll_area", None)
        child_scroll = in_scroll or (sa is not None)
        for c in w.winfo_children():
            if isinstance(c, tk.Toplevel):
                continue
            stack.append((c, child_scroll, (nx0, nx1)))
    return bad


def open_at(app, lang, scale, screen):
    i18n.set_language(lang)
    app.scale = scale
    app.root.tk.call("tk", "scaling", scale * 96 / 72)
    app.h = int(round(48 * scale))
    app.screen_size = lambda: screen
    if app.settings_win:
        app.settings_win.destroy()
        app.settings_win = None
    app.open_settings(tab=0)
    w = app.settings_win
    w.update()
    return w


@pytest.mark.parametrize("lang", i18n.SUPPORTED)
def test_no_control_outside_visible_area(app, lang):
    problems = []
    for scale in SCALES:
        for screen in SCREENS:
            w = open_at(app, lang, scale, screen)
            sw, sh = screen
            width, height, x, y, mw, mh = app.settings_geometry(w.winfo_reqheight())
            assert width <= sw and y + height <= sh - max(app.h, 40), (lang, scale, screen)
            for size in ("default", "min"):
                if size == "min":
                    w.geometry(f"{mw}x{mh}")
                for ti in range(len(app.nb.tabs())):
                    app.nb.select(ti)
                    for _ in range(3):
                        w.update()
                    for b in offenders(w):
                        problems.append((lang, scale, screen, size, ti, b))
                    # 탭(스크롤 영역)이 짜부라지지 않았는지: 보이는 높이가 최소 몇 줄.
                    # 1366x768 에 200% (실효 683x384) 는 머리만으로 화면 절반이라 제외 — 그때도 위의 «창 밖 0개»·저장 버튼은 검사한다
                    sa = app.scroll_areas[ti]
                    if screen[1] / scale >= 480 and sa.canvas.winfo_height() < app.px(90):
                        problems.append((lang, scale, screen, size, ti, ("scroll-too-short", sa.canvas.winfo_height())))
            w.destroy()
            app.settings_win = None
    assert not problems, "\n".join(map(str, problems[:30])) + f"\n... total {len(problems)}"


def test_entries_tab_shows_switched_tag_relogin_and_custom_name(app):
    """사용자 화면과 같은 조건(긴 Orca 경로 + «다른 계정이 된 폴더» 태그 + 만료)에서 카드에 필요한 것이 다 보인다."""
    w = open_at(app, "ko", 1.0, (1366, 768))
    texts = []
    stack = [w]
    while stack:
        x = stack.pop()
        stack.extend(x.winfo_children())
        if "text" in x.keys() and x.winfo_ismapped():
            texts.append(getattr(x, "full_text", None) or str(x.cget("text")))
    joined = "\n".join(texts)
    assert i18n.t("tag_account_changed", n=1) in joined
    assert i18n.t("btn_relogin") in joined
    assert i18n.t("name_mode_custom") in [r["name_mode"].get() and i18n.t("name_mode_" + r["name_mode"].get()) for r in app.rows]
    assert app.rows[0]["label"].get() == LONG_NAME
    w.destroy()
    app.settings_win = None
