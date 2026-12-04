"""여러 계정 — 앱(ai_status_bar) 쪽 회귀: 폴링 스레드 경합, 다른 계정이 된 폴더, «다시 로그인» 확정, 지우기 실패·로그인 중 폴더.

창(tk)을 띄우지 않고 StatusBar.__new__ 로 필요한 속성만 둔다. 설정 폴더(CONFIG_DIR)는 tmp 로 바꾸고 save_settings 는
가짜로 막는다 — 실제 %LOCALAPPDATA%\\AIStatusBar 와 계정 폴더는 읽지도 쓰지도 않는다. 계정 폴더·토큰은 전부 가짜."""
import json
import os
import queue
import sys
import threading
from datetime import datetime

import pytest

if sys.platform != "win32":   # ai_status_bar(tkinter)·taskbar(ctypes.windll) 는 import 자체가 Windows 전용
    pytest.skip("Windows 작업 표시줄 판 전용", allow_module_level=True)

import accounts as acc  # noqa: E402
import ai_status_bar as B  # noqa: E402
import polling  # noqa: E402
from providers import claude_code as cc  # noqa: E402

FAR = 4102444800000


def claude_dir(path, account="acc-1", email=None):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, ".credentials.json"), "w", encoding="utf-8") as f:
        json.dump({"claudeAiOauth": {"accessToken": "fake-access", "expiresAt": FAR,
                                     "accountUuid": account, "organizationUuid": "org"}}, f)
    oa = {"accountUuid": account, "organizationUuid": "org"}
    if email:
        oa["emailAddress"] = email
    with open(os.path.join(path, ".claude.json"), "w", encoding="utf-8") as f:
        json.dump({"oauthAccount": oa}, f)
    return str(path)


def usage(pct):
    return {"windows": [{"key": "5h", "pct": float(pct), "resets_at": None}], "scoped": [], "fetched_at": datetime.now()}


class FakeRoot:
    def after(self, ms, fn=None):
        return 1


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "CONFIG_DIR", str(tmp_path / "cfg"))
    saved = []
    monkeypatch.setattr(B, "save_settings", lambda s: saved.append(json.loads(json.dumps(s, default=str))))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(cc, "orca_root", lambda: str(tmp_path / "orca"))
    a = B.StatusBar.__new__(B.StatusBar)
    a.root = FakeRoot()
    a.settings = {"entries": [], "data_source": "api", "names": {}}
    a.data = {}
    a.calls = queue.Queue()
    a.backoff = polling.Backoff()
    a.debounce = polling.Debounce()
    a._refresh_lock = threading.Lock()
    a._cache_sig = None
    a.logins = []
    a.pending_delete = []
    a.settings_win = None
    a.after_refresh = lambda: None
    a.notified = []
    a.notify = a.notified.append
    a.saved = saved
    return a


def entry(path, acct, label="old", alts=()):
    return {"provider": "claude_code", "path": path, "label": label, "enabled": True, "windows": {},
            "alt_paths": list(alts), "acct": acct}


# ---------- 5: 폴링 스레드는 공유 상태를 건드리지 않는다 ----------

def test_refresh_thread_works_on_snapshot_and_main_thread_applies(app, monkeypatch):
    a1 = entry("A", "aaaa")
    a2 = entry("B", "aaaa")                                          # 같은 계정의 두 항목 → 조회 한 번
    app.settings["entries"] = [a1, a2]
    calls = []
    monkeypatch.setattr(B.StatusBar, "fetch_unit", staticmethod(lambda u, official: (calls.append(u["key"]), (usage(40), None))[1]))
    job = app.refresh_job()
    before = app.data
    app._refresh(job)                                                # 스레드 본문 (여기서는 직접 부른다)
    assert calls == ["claude_code|A"]
    assert app.data is before and app.data == {}                     # 스레드는 self.data 를 바꾸지 않는다
    assert not os.path.exists(acc.cache_path(B.CONFIG_DIR))          # 캐시 파일도 스레드에서 쓰지 않는다
    app.calls.get_nowait()()                                         # 메인 루프가 처리
    assert app.data["claude_code|A"]["usage"]["windows"][0]["pct"] == 40.0
    assert app.data["claude_code|B"]["usage"]["windows"][0]["pct"] == 40.0
    cached = acc.load_cache(acc.cache_path(B.CONFIG_DIR))
    assert acc.cache_key("claude_code|A", "aaaa") in cached


def test_apply_refresh_skips_entries_whose_account_changed_meanwhile(app, monkeypatch):
    e = entry("A", "aaaa")
    app.settings["entries"] = [e]
    monkeypatch.setattr(B.StatusBar, "fetch_unit", staticmethod(lambda u, official: (usage(70), None)))
    job = app.refresh_job()
    app._refresh(job)
    e["acct"] = "bbbb"                                               # 조회 도중 «다시 로그인» 으로 다른 계정이 됨
    app.calls.get_nowait()()
    assert "claude_code|A" not in app.data                           # 이전 계정의 값을 새 계정에 붙이지 않는다


def test_refresh_async_from_other_thread_is_sent_to_main_loop(app, monkeypatch):
    started, out = [], []
    th = threading.Thread(target=lambda: out.append(app.refresh_async(manual=True)))   # 바꿔 끼우기 전에 만든다
    monkeypatch.setattr(B.threading, "Thread", lambda *a, **k: started.append(1))
    th.start()
    th.join()
    assert out == [False] and started == [] and app.calls.qsize() == 1


# ---------- 1: 다른 계정이 된 폴더 ----------

def test_fetch_and_info_skip_folder_switched_to_other_account(app, tmp_path, monkeypatch):
    a = claude_dir(tmp_path / "a", "acc-1")
    a2 = claude_dir(tmp_path / "a2", "acc-1")
    e = entry(a, acc.acct_id(B.get_provider("claude_code"), a), alts=[a2])
    app.settings["entries"] = [e]
    fetched = []
    monkeypatch.setattr(cc.ClaudeCode, "fetch", lambda self, path: (fetched.append(path), usage(10))[1])
    claude_dir(a, "acc-OTHER")                                       # 주 폴더가 다른 계정이 됨
    u = acc.fetch_units([e], B.entry_key)[0]
    B.StatusBar.fetch_unit(u, False)
    assert fetched == [a2]                                           # 같은 계정으로 남은 폴더로만 조회
    claude_dir(a2, "acc-OTHER")
    with pytest.raises(RuntimeError, match="err_account_changed"):
        B.StatusBar.fetch_unit(u, False)
    assert fetched == [a2]                                           # 다른 계정의 폴더로는 요청하지 않는다
    info = app.entry_info(e)
    assert info["connected"] is False and info["reason"] == "err_account_changed"


def test_relogin_success_adopts_new_account_in_saved_settings(app, tmp_path):
    a = claude_dir(tmp_path / "a", "acc-1")
    old = acc.acct_id(B.get_provider("claude_code"), a)
    e = entry(a, old, label="old-person")
    app.settings["entries"] = [e]
    k = B.entry_key(e)
    app.data[k] = {"usage": usage(90), "error": None, "last_ok": None, "saved_at": None, "next_try": None}
    claude_dir(a, "acc-2", email="newperson@example.invalid")      # 같은 폴더에 다른 계정으로 다시 로그인
    app.login_succeeded({"p": B.get_provider("claude_code"), "folder": a, "new": False})
    assert e["acct"] == acc.acct_id(B.get_provider("claude_code"), a) != old
    assert e["label"] == "newperson"
    assert k not in app.data                                         # 이전 계정의 값은 버린다
    assert app.saved and app.saved[-1]["entries"][0]["acct"] == e["acct"]
    assert app.notified


def test_relogin_same_account_changes_nothing(app, tmp_path):
    a = claude_dir(tmp_path / "a", "acc-1")
    e = entry(a, acc.acct_id(B.get_provider("claude_code"), a))
    app.settings["entries"] = [e]
    app.data[B.entry_key(e)] = {"usage": usage(5)}
    app.login_succeeded({"p": B.get_provider("claude_code"), "folder": a, "new": False})
    assert app.saved == [] and B.entry_key(e) in app.data


def test_usage_cache_is_not_read_across_accounts(app):
    e = entry("A", "aaaa")
    app.settings["entries"] = [e]
    app.data["claude_code|A"] = {"usage": usage(33)}
    app.save_usage_cache(app.settings["entries"])
    app.data = {}
    e["acct"] = "bbbb"                                               # 같은 폴더 키, 다른 계정
    app.load_usage_cache()
    assert app.data == {}
    e["acct"] = "aaaa"
    app.load_usage_cache()
    assert app.data["claude_code|A"]["usage"]["windows"][0]["pct"] == 33.0


# ---------- 6: 지우기 ----------

def test_pending_delete_skips_folder_with_login_in_progress_and_reports(app, monkeypatch):
    p = B.get_provider("claude_code")
    busy = acc.make_managed_dir(B.CONFIG_DIR, p)
    errors = []
    monkeypatch.setattr(B.messagebox, "showerror", lambda title, msg, **k: errors.append(msg))
    app.logins = [{"folder": busy}]
    app.pending_delete = [busy]
    app.apply_pending_deletes()
    assert os.path.isdir(busy) and errors and busy in errors[0]


def test_pending_delete_failure_is_reported(app, monkeypatch):
    p = B.get_provider("claude_code")
    d = acc.make_managed_dir(B.CONFIG_DIR, p)
    errors = []
    monkeypatch.setattr(B.messagebox, "showerror", lambda title, msg, **k: errors.append(msg))

    def boom(path, cfg):
        raise OSError("locked")
    monkeypatch.setattr(B.acc, "remove_managed", boom)
    app.pending_delete = [d]
    app.apply_pending_deletes()
    assert errors and "locked" in errors[0]


def test_tests_never_log_to_real_app_folder():
    import applog
    applog.warn("test-only")
    assert os.path.isfile(applog.LOG_PATH)
    assert os.path.normcase(os.path.join(os.environ.get("LOCALAPPDATA", "~"), "AIStatusBar")) not in os.path.normcase(applog.LOG_PATH)


# ---------- 바 구성 탭 프리셋 카드 (오른쪽 잘림) ----------

def test_card_bar_keeps_structure_but_narrows():
    import bar_model as bm
    ents = [entry("A", "a"), entry("B", "b"), {**entry("C", "c"), "provider": "codex"}]
    pb = bm.preset_bar("service_weekly", ents, B.entry_key, lambda e: e["provider"])
    cb = B.StatusBar.card_bar(pb)
    assert [len(b["lines"]) for b in cb["blocks"]] == [len(b["lines"]) for b in pb["blocks"]]
    assert cb["look"]["bar_w"] <= 44 and all(not ln["show"]["reset"] for b in cb["blocks"] for ln in b["lines"])
    assert pb["look"]["bar_w"] == bm.DEFAULT_LOOK["bar_w"]                       # 원본은 그대로
    order = B.StatusBar.interleave_by_service(ents)
    assert [e["path"] for e in order] == ["A", "C", "B"]


# ---------- v1.4.1: 폴더 계정 전환을 조회 때 자동으로 따른다 ----------

def test_refresh_follows_switched_account_and_keeps_names(app, tmp_path, monkeypatch):
    p = B.get_provider("claude_code")
    d = claude_dir(tmp_path / "d", "acc-A", email="alice@example.invalid")
    e = entry(d, acc.acct_id(p, d), label="회사")
    app.settings["entries"] = [e]
    acc.set_name(app.settings["names"], e["acct"], "회사")
    k = B.entry_key(e)
    app.data[k] = {"usage": usage(80), "error": None, "last_ok": None, "saved_at": None, "next_try": None}
    fetched = []
    monkeypatch.setattr(cc.ClaudeCode, "fetch", lambda self, path: (fetched.append(path), usage(5))[1])
    claude_dir(d, "acc-B", email="bob@example.invalid")             # 같은 폴더에서 B 로 전환
    job = app.refresh_job()                                         # 조회 직전에 따라간다 (다시 탐색 안 눌러도)
    assert e["acct"] == acc.acct_id(p, d) and e["label"] == "bob"
    assert k not in app.data or app.data[k].get("usage") is None or app.data[k]["usage"]["windows"][0]["pct"] != 80.0
    app._refresh(job)
    app.calls.get_nowait()()
    assert fetched == [d] and app.data[k]["usage"]["windows"][0]["pct"] == 5.0 and app.data[k]["error"] is None
    assert app.saved and app.saved[-1]["entries"][0]["label"] == "bob"
    claude_dir(d, "acc-A", email="alice@example.invalid")           # 다시 A → 직접 입력 이름이 돌아온다
    app.refresh_job()
    assert e["label"] == "회사"


def test_follow_waits_while_settings_window_is_open(app, tmp_path):
    p = B.get_provider("claude_code")
    d = claude_dir(tmp_path / "d", "acc-A")
    e = entry(d, acc.acct_id(p, d))
    app.settings["entries"] = [e]
    old = e["acct"]
    claude_dir(d, "acc-B")
    app.settings_win = object()                                     # 창이 열려 있다 — 목록(행)이 저장 때 덮어쓰므로 미룬다
    app.refresh_job()
    assert e["acct"] == old
    info = app.entry_info(e)
    assert info["reason"] == "err_account_changed"                  # 그동안은 다른 계정의 값을 섞지 않는다
    app.settings_win = None
    assert app.follow_accounts() is True and e["acct"] != old

