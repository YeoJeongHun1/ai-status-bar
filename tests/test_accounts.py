"""여러 계정: Orca 탐색·같은 계정 합치기·이전 판 설정 이행·조회 폴더 고르기·조회 단위·앱 폴더 지우기 가드·로그인 명세·사용량 캐시.

모든 계정 폴더·식별자·토큰은 tmp_path 아래의 가짜 값이다 (실제 계정 폴더를 읽거나 쓰지 않는다)."""
import base64
import json
import os
from datetime import datetime, timezone

import pytest

import accounts as acc
from providers import claude_code as cc
from providers import get as get_provider

CLAUDE = get_provider("claude_code")
CODEX = get_provider("codex")
FAR = 4102444800000          # 2100-01-01 (ms) — 만료 안 된 가짜 토큰
PAST = 946684800000          # 2000-01-01 (ms) — 만료된 가짜 토큰


@pytest.fixture
def home(tmp_path, monkeypatch):
    """홈·Orca 위치를 tmp 로 바꾼다. 환경변수 탐색 소스는 끈다."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(cc, "orca_root", lambda: str(tmp_path / "orca"))
    monkeypatch.setattr(cc, "IS_MAC", False)
    return tmp_path


def claude_dir(path, account="acc-1", org="org-A", expires=FAR, email=None, oauth_account=True):
    """가짜 Claude 설정 폴더: .credentials.json(가짜 토큰) + .claude.json(oauthAccount)."""
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, ".credentials.json"), "w", encoding="utf-8") as f:
        json.dump({"claudeAiOauth": {"accessToken": "fake-access", "expiresAt": expires,
                                     "accountUuid": account, "organizationUuid": org}}, f)
    if oauth_account:
        oa = {"accountUuid": account, "organizationUuid": org}
        if email:
            oa["emailAddress"] = email
        with open(os.path.join(path, ".claude.json"), "w", encoding="utf-8") as f:
            json.dump({"oauthAccount": oa}, f)
    return str(path)


def orca_home(root, pid):
    return os.path.join(str(root), "orca", "claude-profiles", pid, "home")


def _jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"x.{body}.y"


def codex_dir(path, account="ws-1", user="user-1", exp=4102444800):
    os.makedirs(path, exist_ok=True)
    tok = _jwt({"exp": exp, "https://api.openai.com/auth": {"chatgpt_user_id": user}})
    with open(os.path.join(path, "auth.json"), "w", encoding="utf-8") as f:
        json.dump({"tokens": {"account_id": account, "access_token": tok, "id_token": tok}}, f)
    return str(path)


def fresh_settings():
    return {"entries": [], "discovered": [], "seen_providers": []}


# ---------- 탐색 ----------

def test_orca_profiles_are_discovered_only_with_credentials(home):
    claude_dir(home / "home" / ".claude")
    p1 = claude_dir(orca_home(home, "1a2b3c4d-0000"), account="acc-2")
    os.makedirs(orca_home(home, "no-cred-profile"))                # 로그인 파일이 없는 프로필은 건너뛴다
    found = CLAUDE.discover_sources()
    assert [s for _, s in found] == ["home", "orca"]
    assert os.path.normcase(found[1][0]) == os.path.normcase(os.path.abspath(p1))
    assert CLAUDE.label(p1) == "orca-1a2b3c"                       # 이메일이 없으면 프로필 id 앞 6자
    assert cc.orca_profile_id(p1) == "1a2b3c4d-0000"
    assert cc.orca_profile_id(str(home / "home" / ".claude")) is None


def test_same_account_folders_merge_into_one_entry_but_other_org_is_separate(home):
    d = claude_dir(home / "home" / ".claude", account="acc-1", org="org-A")
    o1 = claude_dir(orca_home(home, "p1"), account="acc-1", org="org-A")
    claude_dir(orca_home(home, "p2"), account="acc-1", org="org-B")     # 같은 사람, 다른 조직 → 다른 계정
    s = fresh_settings()
    added, changed = acc.startup_discover(s, [CLAUDE])
    assert added == 2 and changed
    first, second = s["entries"]
    assert first["path"] == os.path.abspath(d) and [os.path.normcase(p) for p in first["alt_paths"]] == [os.path.normcase(os.path.abspath(o1))]
    assert first["acct"] and second["acct"] and first["acct"] != second["acct"]
    assert len(first["acct"]) == 16 and "acc-1" not in json.dumps(s)    # 식별자 원문은 설정에 남지 않는다


def test_identity_falls_back_to_credentials_fields(home):
    a = claude_dir(home / "a", account="acc-9", org="org-9", oauth_account=False)
    b = claude_dir(home / "b", account="acc-9", org="org-9")
    assert acc.acct_id(CLAUDE, a) == acc.acct_id(CLAUDE, b) != ""
    assert acc.acct_id(CLAUDE, str(home / "missing")) == ""


def test_codex_identity_uses_account_and_user(home):
    a = codex_dir(home / "c1", account="team", user="u1")
    b = codex_dir(home / "c2", account="team", user="u2")              # 팀 워크스페이스 공유 → 사람이 다르면 다른 계정
    c = codex_dir(home / "c3", account="team", user="u1")
    assert acc.acct_id(CODEX, a) != acc.acct_id(CODEX, b)
    assert acc.acct_id(CODEX, a) == acc.acct_id(CODEX, c)
    assert CODEX.token_expiry(a) == datetime.fromtimestamp(4102444800)


def test_legacy_settings_get_new_orca_accounts_but_deleted_ones_stay_deleted(home):
    claude_dir(home / "home" / ".claude", account="acc-1")               # 이전 판이 보여 줬고 사용자가 지운 계정
    o = claude_dir(orca_home(home, "p1"), account="acc-2")               # 새 소스(Orca)
    legacy = {"entries": [], "discovered": None, "seen_providers": ["claude_code", "codex"]}
    added, changed = acc.startup_discover(legacy, [CLAUDE])
    assert added == 1 and changed
    assert [os.path.normcase(e["path"]) for e in legacy["entries"]] == [os.path.normcase(os.path.abspath(o))]
    assert isinstance(legacy["discovered"], list) and len(legacy["discovered"]) == 2
    # 다음 실행: 바뀐 것 없음
    assert acc.startup_discover(legacy, [CLAUDE]) == (0, False)
    # Orca 항목도 지우면 다음 시작 때 되살아나지 않는다
    legacy["entries"] = []
    assert acc.startup_discover(legacy, [CLAUDE])[0] == 0 and legacy["entries"] == []
    # «다시 탐색» 은 사용자가 누른 것 — 지운 계정도 다시 붙인다(같은 계정은 한 항목)
    assert acc.rescan(legacy["entries"], [CLAUDE]) == (2, 0)


def test_legacy_settings_keep_existing_entries_and_fill_acct(home):
    d = claude_dir(home / "home" / ".claude", account="acc-1")
    o = claude_dir(orca_home(home, "p1"), account="acc-1")              # 같은 계정의 Orca 사본 → 기존 항목에 붙는다
    legacy = {"entries": [{"provider": "claude_code", "path": os.path.abspath(d), "label": "me", "enabled": True,
                           "windows": {"5h": True, "7d": False}}],
              "discovered": None, "seen_providers": ["claude_code", "codex"]}
    added, _ = acc.startup_discover(legacy, [CLAUDE])
    assert added == 0 and len(legacy["entries"]) == 1
    e = legacy["entries"][0]
    assert e["label"] == "me" and e["windows"] == {"5h": True, "7d": False} and e["acct"]
    assert [os.path.normcase(p) for p in e["alt_paths"]] == [os.path.normcase(os.path.abspath(o))]


def test_first_run_discovers_everything(home):
    claude_dir(home / "home" / ".claude", account="acc-1")
    codex_dir(home / "home" / ".codex")
    s = fresh_settings()
    s["discovered"] = None          # 이전 판 설정이라도 처음 보는 제공자(seen_providers 에 없음)의 폴더는 다 붙는다
    added, _ = acc.startup_discover(s, [CLAUDE, CODEX])
    assert added == 2 and sorted(s["seen_providers"]) == ["claude_code", "codex"]


# ---------- 합치기 · 조회 ----------

def test_merge_duplicates_remaps_keys(home):
    entries = [
        {"provider": "claude_code", "path": "A", "label": "a", "enabled": False, "windows": {}, "alt_paths": [], "acct": "aaaa"},
        {"provider": "claude_code", "path": "B", "label": "b", "enabled": True, "windows": {}, "alt_paths": ["C"], "acct": "aaaa"},
        {"provider": "codex", "path": "D", "label": "d", "enabled": True, "windows": {}, "alt_paths": [], "acct": "aaaa"},
    ]
    assert acc.duplicate_groups(entries) == [[0, 1]]
    remap = acc.merge_duplicates(entries)
    assert remap == {"claude_code|B": "claude_code|A"}
    assert [e["path"] for e in entries] == ["A", "D"]
    assert entries[0]["alt_paths"] == ["B", "C"] and entries[0]["enabled"] is True


def test_pick_folder_prefers_valid_token(home):
    expired = claude_dir(home / "x", expires=PAST)
    valid = claude_dir(home / "y", expires=FAR)
    assert acc.pick_folder(CLAUDE, [expired, valid]) == valid
    assert acc.pick_folder(CLAUDE, [expired, claude_dir(home / "z", expires=PAST)]) == expired     # 다 만료 → 첫 폴더
    assert acc.pick_folder(CLAUDE, [valid]) == valid and acc.pick_folder(CLAUDE, []) is None


def test_fetch_units_dedupe_same_account():
    key = lambda e: f"{e['provider']}|{e['path']}"
    entries = [
        {"provider": "claude_code", "path": "A", "alt_paths": ["A2"], "acct": "x"},
        {"provider": "claude_code", "path": "B", "alt_paths": [], "acct": "x"},
        {"provider": "claude_code", "path": "C", "alt_paths": [], "acct": ""},
        {"provider": "claude_code", "path": "D", "alt_paths": [], "acct": ""},
        {"provider": "codex", "path": "E", "alt_paths": [], "acct": "x"},
    ]
    units = acc.fetch_units(entries, key)
    assert [u["key"] for u in units] == ["claude_code|A", "claude_code|C", "claude_code|D", "codex|E"]
    assert units[0]["entry_keys"] == ["claude_code|A", "claude_code|B"] and units[0]["paths"] == ["A", "A2", "B"]


# ---------- 앱이 만든 폴더 ----------

def test_managed_folder_guard(tmp_path):
    cfg = tmp_path / "cfg"
    d = acc.make_managed_dir(str(cfg), CLAUDE, now=datetime(2026, 12, 3, 9, 0, 0))
    assert os.path.basename(d) == "claude-20261203-090000"
    d2 = acc.make_managed_dir(str(cfg), CLAUDE, now=datetime(2026, 12, 3, 9, 0, 0))
    assert os.path.basename(d2) == "claude-20261203-090000-2"
    assert acc.is_managed(d, str(cfg))
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "keep.txt").write_text("x")
    nested = os.path.join(d2, "sub")
    os.makedirs(nested)
    assert not acc.is_managed(str(other), str(cfg))
    assert not acc.is_managed(nested, str(cfg))                       # 바로 아래가 아니면 아님
    assert not acc.is_managed(acc.accounts_dir(str(cfg)), str(cfg))   # accounts 폴더 자체도 아님
    with pytest.raises(ValueError):
        acc.remove_managed(str(other), str(cfg))
    assert (other / "keep.txt").exists()
    with open(os.path.join(d, ".credentials.json"), "w") as f:
        f.write("{}")
    os.chmod(os.path.join(d, ".credentials.json"), 0o444)             # 읽기 전용 파일도 지운다
    acc.remove_managed(d, str(cfg))
    assert not os.path.exists(d)


def test_managed_guard_rejects_junction(tmp_path):
    _winapi = pytest.importorskip("_winapi")
    cfg = tmp_path / "cfg"
    target = tmp_path / "real-account"
    target.mkdir()
    (target / "keep.txt").write_text("x")
    os.makedirs(acc.accounts_dir(str(cfg)))
    link = os.path.join(acc.accounts_dir(str(cfg)), "claude-junction")
    try:
        _winapi.CreateJunction(str(target), link)
    except Exception as e:      # 권한·파일시스템 문제면 건너뛴다
        pytest.skip(f"junction not available: {e}")
    try:
        assert not acc.is_managed(link, str(cfg))
        with pytest.raises(ValueError):
            acc.remove_managed(link, str(cfg))
        assert (target / "keep.txt").exists()
    finally:
        os.rmdir(link)


# ---------- 로그인 명세 ----------

NASTY = r'C:\Users\me\AI Status Bar\accounts\a b&c"d%PATH%;$(x)`e'


def test_login_spec_passes_values_only_through_env():
    spec = acc.login_spec(CLAUDE, NASTY, message="msg \"&", title="t;x", which=lambda name: r"C:\bin\claude.exe", platform="win32")
    cmd = spec["argv"][-1]
    assert spec["argv"][1:5] == ["-NoLogo", "-NoProfile", "-NoExit", "-Command"]
    assert cmd == "$Host.UI.RawUI.WindowTitle = $env:AISB_TITLE; Write-Host $env:AISB_MSG; & $env:AISB_CLI auth login"
    assert NASTY not in " ".join(spec["argv"])
    assert spec["env"]["CLAUDE_CONFIG_DIR"] == NASTY and spec["env"]["AISB_CLI"] == r"C:\bin\claude.exe"
    assert spec["env"]["AISB_MSG"] == "msg \"&" and spec["env"]["AISB_TITLE"] == "t;x"
    cx = acc.login_spec(CODEX, NASTY, which=lambda name: "codex.cmd", platform="win32")
    assert cx["env"]["CODEX_HOME"] == NASTY and cx["argv"][-1].endswith("& $env:AISB_CLI login")


def test_login_spec_none_without_cli_or_off_windows():
    assert acc.login_spec(CLAUDE, "x", which=lambda name: None, platform="win32") is None
    assert acc.login_spec(CLAUDE, "x", which=lambda name: "/usr/bin/claude", platform="darwin") is None


def test_launch_login_never_uses_shell(monkeypatch):
    seen = {}

    def fake_popen(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return "proc"
    monkeypatch.setattr(acc.subprocess, "Popen", fake_popen)
    spec = acc.login_spec(CLAUDE, NASTY, which=lambda name: "claude.exe", platform="win32")
    assert acc.launch_login(spec) == "proc"
    assert seen["kw"]["shell"] is False and isinstance(seen["argv"], list)


def test_login_finished_needs_changed_file_and_valid_token(tmp_path):
    d = str(tmp_path)
    before = acc.cred_stamp(CLAUDE, d)
    assert before is None and not acc.login_finished(CLAUDE, d, before)
    claude_dir(d, expires=PAST)                                       # 파일은 생겼지만 토큰이 만료 — 아직 성공 아님
    assert not acc.login_finished(CLAUDE, d, before)
    stamp = acc.cred_stamp(CLAUDE, d)
    st = os.stat(os.path.join(d, ".credentials.json"))
    os.utime(os.path.join(d, ".credentials.json"), ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert not acc.login_finished(CLAUDE, d, stamp)                   # 수정 시각만 바뀐 만료 토큰 — 성공 아님
    claude_dir(d, expires=FAR)                                        # 새 토큰이 들어옴
    assert acc.login_finished(CLAUDE, d, stamp)
    assert not acc.login_finished(CLAUDE, d, acc.cred_stamp(CLAUDE, d))   # 그대로면 아님
    cx = str(tmp_path / "cx")
    codex_dir(cx, exp=946684800)
    assert not acc.login_finished(CODEX, cx, None)
    codex_dir(cx, exp=4102444800)
    assert acc.login_finished(CODEX, cx, None)


# ---------- 사용량 캐시 ----------

def test_cache_round_trip_keeps_only_numbers(tmp_path):
    reset = datetime(2026, 12, 3, 12, 9, tzinfo=timezone.utc)
    fetched = datetime(2026, 12, 3, 10, 0, 0)
    usage = {"windows": [{"key": "5h", "pct": 42.0, "resets_at": reset}, {"key": "7d", "pct": 71.0, "resets_at": None}],
             "scoped": [{"model": "Fable", "pct": 56.0}], "fetched_at": fetched,
             "token": "fake-secret", "email": "someone@example.com"}
    key = r"claude_code|C:\Users\me\.claude"
    path = acc.cache_path(str(tmp_path))
    acc.save_cache(path, {key: usage, "codex|x": None})
    raw = open(path, encoding="utf-8").read()
    assert "fake-secret" not in raw and "@" not in raw and "Users" not in raw and ".claude" not in raw
    back = acc.load_cache(path)
    assert list(back) == [acc.cache_key(key)]
    u = back[acc.cache_key(key)]
    assert u["fetched_at"] == fetched
    assert u["windows"][0]["pct"] == 42.0 and u["windows"][0]["resets_at"] == reset.astimezone().replace(tzinfo=None)
    assert u["windows"][1]["resets_at"] is None and u["scoped"] == [{"model": "Fable", "pct": 56.0}]
    assert set(u) == {"windows", "scoped", "fetched_at"}


def test_cache_tolerates_garbage(tmp_path):
    p = tmp_path / "usage.json"
    assert acc.load_cache(str(p)) == {}
    p.write_text("not json")
    assert acc.load_cache(str(p)) == {}
    p.write_text(json.dumps({"items": {"k": {"fetched_at": "x"}, "j": {"fetched_at": 1.0, "windows": [{"key": "5h", "pct": "9"}]}}}))
    out = acc.load_cache(str(p))
    assert list(out) == ["j"] and out["j"]["windows"] == []


def test_entry_extras_and_discovered_sanitize():
    assert acc.entry_extras({}) == {"alt_paths": [], "acct": ""}
    assert acc.entry_extras({"alt_paths": ["a", 3, ""], "acct": "XYZ"}) == {"alt_paths": ["a"], "acct": ""}
    assert acc.entry_extras({"alt_paths": "a", "acct": "0123abcd"}) == {"alt_paths": [], "acct": "0123abcd"}
    assert acc.sanitize_discovered(None) is None and acc.sanitize_discovered(["a", 1]) == ["a"]


# ---------- 리뷰 수정 (02ecda3) ----------

def test_codex_identity_none_without_user_claim(home):
    """사람(user id) 클레임이 없으면 None — 워크스페이스(account_id)만으로 두 사람을 합치지 않는다."""
    def no_user(path, ws):
        os.makedirs(path, exist_ok=True)
        tok = _jwt({"exp": 4102444800, "https://api.openai.com/auth": {"chatgpt_plan_type": "team"}})
        with open(os.path.join(path, "auth.json"), "w", encoding="utf-8") as f:
            json.dump({"tokens": {"account_id": ws, "access_token": tok, "id_token": tok}}, f)
        return str(path)
    a = no_user(home / "home" / ".codex", "ws-team")
    b = no_user(home / "home" / ".codex-b", "ws-team")
    assert CODEX.identity(a) is None and acc.acct_id(CODEX, a) == ""
    entries = []
    assert acc.add_found(entries, CODEX, a)[0] == "added"
    assert acc.add_found(entries, CODEX, b)[0] == "added"           # 합치지 않는다
    assert len(entries) == 2


def test_usable_paths_drop_folder_switched_to_other_account(home):
    a = claude_dir(home / "a", account="acc-1")
    a2 = claude_dir(home / "a2", account="acc-1", expires=FAR - 1000)
    e = acc.new_entry(CLAUDE, a, acc.acct_id(CLAUDE, a))
    e["alt_paths"] = [a2]
    assert acc.usable_paths(CLAUDE, e["acct"], acc.entry_paths(e)) == [a, a2]
    claude_dir(a, account="acc-OTHER")                               # 같은 폴더에서 다른 계정으로 로그인
    assert acc.usable_paths(CLAUDE, e["acct"], acc.entry_paths(e)) == [a2]
    assert acc.foreign_paths(CLAUDE, e) == [a]
    unknown = str(home / "unknown")
    os.makedirs(unknown)                                             # 계정을 알 수 없는 폴더는 빼지 않는다
    assert acc.usable_paths(CLAUDE, e["acct"], [a, unknown]) == [unknown]
    claude_dir(a2, account="acc-OTHER")
    assert acc.usable_paths(CLAUDE, e["acct"], acc.entry_paths(e)) == []
    assert acc.usable_paths(CLAUDE, "", [a, a2]) == [a, a2]          # 항목 계정을 모르면 그대로
    units = acc.fetch_units([e], lambda x: x["path"])
    assert units[0]["acct"] == e["acct"]


def test_reconcile_primary_switch_adopts_new_account_and_detaches_old_alt(home):
    a = claude_dir(home / "a", account="acc-1")
    a2 = claude_dir(home / "a2", account="acc-1")
    other = claude_dir(home / "o", account="acc-9")
    entries = []
    acc.add_found(entries, CLAUDE, a)
    acc.add_found(entries, CLAUDE, a2)
    acc.add_found(entries, CLAUDE, other)
    e, old = entries[0], entries[0]["acct"]
    assert e["alt_paths"] == [a2]
    claude_dir(a, account="acc-2", email="new@example.invalid")
    assert acc.reconcile(entries, [CLAUDE, CODEX], only={acc.norm(other)}) == ([], [])   # 다른 폴더만 보면 그대로
    assert e["acct"] == old
    adopted, detached = acc.reconcile(entries, [CLAUDE, CODEX], only={acc.norm(a)})
    assert adopted == [e] and e["acct"] == acc.acct_id(CLAUDE, a) != old
    assert detached == [(CLAUDE, a2)] and e["alt_paths"] == []
    st, back = acc.add_found(entries, CLAUDE, a2)                    # 떼어 낸 폴더는 이전 계정의 새 항목으로
    assert st == "added" and back["acct"] == old


def test_reconcile_alt_switch_detaches_only_that_folder(home):
    a = claude_dir(home / "a", account="acc-1")
    a2 = claude_dir(home / "a2", account="acc-1")
    b = claude_dir(home / "b", account="acc-2")
    entries = []
    for d in (a, a2, b):
        acc.add_found(entries, CLAUDE, d)
    claude_dir(a2, account="acc-2")
    adopted, detached = acc.reconcile(entries, [CLAUDE])
    assert adopted == [] and detached == [(CLAUDE, a2)]
    assert acc.add_found(entries, CLAUDE, a2)[0] == "attached" and entries[1]["alt_paths"] == [a2]


def test_cache_key_includes_account(tmp_path):
    k = r"claude_code|C:\\x"
    u = {"windows": [{"key": "5h", "pct": 1.0, "resets_at": None}], "scoped": [], "fetched_at": datetime(2026, 12, 3, 10)}
    path = acc.cache_path(str(tmp_path))
    acc.save_cache(path, {k: u}, {k: "aaaa"})
    back = acc.load_cache(path)
    assert acc.cache_key(k, "aaaa") in back
    assert acc.cache_key(k, "bbbb") not in back and acc.cache_key(k) not in back   # 같은 폴더의 다른 계정은 못 읽는다


def test_login_spec_default_dir_drops_env_var(home, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "inherited"))   # 앱이 물려받은 값 (예: Orca 터미널)
    monkeypatch.setenv("CODEX_HOME", str(home / "inherited-codex"))
    w = lambda name: "cli.exe"   # noqa: E731
    default = os.path.join(str(home / "home"), ".claude")
    spec = acc.login_spec(CLAUDE, default, which=w, platform="win32")
    assert "CLAUDE_CONFIG_DIR" not in spec["env"]
    spec = acc.login_spec(CLAUDE, default.upper() + "\\", which=w, platform="win32")   # 대소문자·끝 구분자 무시
    assert "CLAUDE_CONFIG_DIR" not in spec["env"]
    cx = acc.login_spec(CODEX, os.path.join(str(home / "home"), ".codex"), which=w, platform="win32")
    assert "CODEX_HOME" not in cx["env"]
    other = str(home / "home" / ".claude-b")
    assert acc.login_spec(CLAUDE, other, which=w, platform="win32")["env"]["CLAUDE_CONFIG_DIR"] == other


def test_manual_login_command_quotes_for_powershell(home):
    cmd = acc.manual_login_command(CLAUDE, r"C:\it's $HOME `x" + '"y')
    assert cmd == "$env:CLAUDE_CONFIG_DIR = 'C:\\it''s $HOME `x\"y'; claude auth login"
    d = acc.manual_login_command(CLAUDE, os.path.join(str(home / "home"), ".claude"))
    assert "$env:CLAUDE_CONFIG_DIR =" not in d and d.endswith("claude auth login") and "Remove-Item Env:CLAUDE_CONFIG_DIR" in d
    assert acc.manual_login_command(CODEX, os.path.join(str(home / "home"), ".codex")).endswith("; codex login")


def _junction(target, link):
    _winapi = pytest.importorskip("_winapi")
    try:
        _winapi.CreateJunction(str(target), str(link))
    except Exception as e:
        pytest.skip(f"junction not available: {e}")


def test_managed_guard_rejects_linked_accounts_or_config_dir(tmp_path):
    real = tmp_path / "real-accounts"
    victim = real / "claude-20261203-090000"
    victim.mkdir(parents=True)
    (victim / "keep.txt").write_text("x")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    _junction(real, acc.accounts_dir(str(cfg)))                      # accounts 폴더 자체가 정션
    try:
        p = os.path.join(acc.accounts_dir(str(cfg)), "claude-20261203-090000")
        assert os.path.isdir(p) and not acc.is_managed(p, str(cfg))
        with pytest.raises(ValueError):
            acc.remove_managed(p, str(cfg))
    finally:
        os.rmdir(acc.accounts_dir(str(cfg)))
    real_cfg = tmp_path / "real-cfg"
    v2 = real_cfg / "accounts" / "claude-x"
    v2.mkdir(parents=True)
    (v2 / "keep.txt").write_text("x")
    cfg_link = tmp_path / "cfg-link"
    _junction(real_cfg, cfg_link)                                    # 설정 폴더가 정션
    try:
        p = os.path.join(str(cfg_link), "accounts", "claude-x")
        assert not acc.is_managed(p, str(cfg_link))
        with pytest.raises(ValueError):
            acc.remove_managed(p, str(cfg_link))
    finally:
        os.rmdir(cfg_link)
    assert (victim / "keep.txt").exists() and (v2 / "keep.txt").exists()


def test_remove_managed_rechecks_right_before_rmtree(tmp_path):
    cfg = tmp_path / "cfg"
    d = acc.make_managed_dir(str(cfg), CLAUDE)
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("x")

    def swap():                                                      # 검사 뒤에 폴더가 정션으로 바뀐 상황
        os.rmdir(d)
        _junction(target, d)
    try:
        with pytest.raises(ValueError):
            acc.remove_managed(d, str(cfg), _before_rmtree=swap)
        assert (target / "keep.txt").exists()
    finally:
        if os.path.lexists(d):
            os.rmdir(d)


def test_remove_managed_reports_failure(tmp_path):
    if os.name != "nt":
        pytest.skip("열린 파일 삭제 실패는 Windows 동작")
    cfg = tmp_path / "cfg"
    d = acc.make_managed_dir(str(cfg), CLAUDE)
    f = open(os.path.join(d, "locked.txt"), "w")
    try:
        with pytest.raises(OSError):
            acc.remove_managed(d, str(cfg))                          # 다 못 지우면 삼키지 않고 오류
    finally:
        f.close()
    acc.remove_managed(d, str(cfg))
    assert not os.path.exists(d)


# ---------- v1.4.1: 표시 이름(계정 ID / 직접 입력) · 폴더 계정 전환 자동 따라가기 ----------

def test_custom_name_follows_account_a_b_a(home):
    """한 폴더에서 계정 A → B → A 로 전환: 직접 입력 이름은 계정에 묶여 A 로 돌아오면 돌아오고, B 는 B 의 ID."""
    d = claude_dir(home / "home" / ".claude", account="acc-A", email="alice@example.invalid")
    entries = []
    acc.add_found(entries, CLAUDE, d)
    e = entries[0]
    names = {}
    acc.set_name(names, acc.name_key(e), "회사 계정")
    acc.apply_names(entries, [CLAUDE], names)
    assert e["label"] == "회사 계정"
    claude_dir(d, account="acc-B", email="bob@example.invalid")           # 같은 폴더에서 B 로
    adopted, added, changed = acc.follow_accounts(entries, [CLAUDE])
    acc.apply_names(entries, [CLAUDE], names)
    assert adopted == [e] and added == [] and changed
    assert e["acct"] == acc.acct_id(CLAUDE, d) and e["label"] == "bob"      # A 의 이름이 B 에 붙지 않는다
    claude_dir(d, account="acc-A", email="alice@example.invalid")         # 다시 A
    acc.follow_accounts(entries, [CLAUDE])
    acc.apply_names(entries, [CLAUDE], names)
    assert e["label"] == "회사 계정" and len(entries) == 1 and len(names) == 1
    assert acc.follow_accounts(entries, [CLAUDE]) == ([], [], False)      # 그대로면 아무것도 안 바뀜


def test_follow_keeps_old_account_alt_as_its_own_entry_without_growth(home):
    """주 폴더만 B 로 바뀌고 같은 계정(A)의 다른 폴더가 남으면 그 폴더는 A 의 항목으로 남는다. 전환을 반복해도 항목 수는 폴더 수까지."""
    p = claude_dir(home / "p", account="acc-A")
    x = claude_dir(home / "x", account="acc-A")
    entries = []
    acc.add_found(entries, CLAUDE, p)
    acc.add_found(entries, CLAUDE, x)
    assert len(entries) == 1 and entries[0]["alt_paths"] == [x]
    key_before = entries[0]["path"]
    for who in ("acc-B", "acc-A", "acc-B", "acc-A"):
        claude_dir(p, account=who)
        acc.follow_accounts(entries, [CLAUDE])
        assert len(entries) <= 2
    assert entries[0]["path"] == key_before                             # 바의 줄·고정 항목이 가리키는 항목 키는 그대로
    assert {e["path"] for e in entries} == {p, x}


def test_follow_does_not_revive_other_account_from_alt(home):
    """다른 폴더가 목록에 없는 제3의 계정(C — 사용자가 지운 계정일 수 있음)이 되면 떼기만 하고 새 항목을 만들지 않는다."""
    p = claude_dir(home / "p", account="acc-A")
    x = claude_dir(home / "x", account="acc-A")
    entries = []
    acc.add_found(entries, CLAUDE, p)
    acc.add_found(entries, CLAUDE, x)
    claude_dir(x, account="acc-C")
    adopted, added, changed = acc.follow_accounts(entries, [CLAUDE])
    assert adopted == [] and added == [] and changed
    assert len(entries) == 1 and entries[0]["alt_paths"] == []
    b = claude_dir(home / "b", account="acc-D")                         # 목록에 있는 계정이면 그 항목에 붙는다
    acc.add_found(entries, CLAUDE, b)
    entries[0]["alt_paths"] = [x]
    claude_dir(x, account="acc-D")
    acc.follow_accounts(entries, [CLAUDE])
    assert entries[1]["alt_paths"] == [x]


def test_unknown_identity_binds_name_to_folder(home):
    d = str(home / "home" / ".codex-x")
    os.makedirs(d)
    e = acc.new_entry(CODEX, d, "")
    assert acc.name_key(e).startswith("dir:") and d not in acc.name_key(e)   # 경로 원문 없음
    names = acc.set_name({}, acc.name_key(e), "  mine  ")
    assert acc.display_name(CODEX, e, names) == "mine"
    assert acc.display_name(CODEX, e, {}) == CODEX.folder_label(d)


def test_names_sanitize_and_cap():
    assert acc.sanitize_names(None) is None and acc.sanitize_names([]) is None
    raw = {"0123abcd0123abcd": " x ", "dir:00ff": "y", "NOPE": "z", "abcd": "", "dir:../x": "w", "beef": 3}
    assert acc.sanitize_names(raw) == {"0123abcd0123abcd": "x", "dir:00ff": "y"}
    names = {}
    for i in range(acc.NAMES_MAX + 5):
        acc.set_name(names, f"{i:016x}", f"n{i}")
    assert len(names) == acc.NAMES_MAX and "0000000000000000" not in names    # 오래된 것부터 버림
    acc.set_name(names, f"{5:016x}", "")
    assert f"{5:016x}" not in names


def test_migrate_names_from_previous_version(home):
    """이전 판: 저장 label 이 그 계정의 ID 면 «계정 ID», 다르면 «직접 입력»(저장 acct 에). 폴더가 다른 계정이 됐으면 옛 이름은 옛 계정에만."""
    same = claude_dir(home / "s", account="acc-1", email="one@example.invalid")
    custom = claude_dir(home / "c", account="acc-2", email="two@example.invalid")
    switched = codex_dir(str(home / "home" / ".codex"), user="user-OLD")
    entries = []
    for d, p in ((same, CLAUDE), (custom, CLAUDE), (switched, CODEX)):
        acc.add_found(entries, p, d)
    entries[0]["label"] = "one"                 # = ID
    entries[1]["label"] = "업무"                 # 직접 입력
    entries[2]["label"] = "이상한이름"            # 직접 입력 — 그 뒤 폴더가 다른 계정으로 바뀜
    old_codex = entries[2]["acct"]
    codex_dir(switched, user="user-NEW")
    names = acc.migrate_names(entries, [CLAUDE, CODEX])
    assert names == {entries[1]["acct"]: "업무", old_codex: "이상한이름"}
    acc.follow_accounts(entries, [CLAUDE, CODEX])
    acc.apply_names(entries, [CLAUDE, CODEX], names)
    assert entries[2]["acct"] != old_codex and entries[2]["label"] != "이상한이름"   # 옛 이름이 새 계정에 붙지 않는다
    assert entries[0]["label"] == "one" and entries[1]["label"] == "업무"


# ---------- 삭제한 계정은 «다시 탐색» 이 되살리지 않는다 · 서비스별 활성 계정(전환) ----------

def _codex_dir(path, user="u1", account="a1"):
    os.makedirs(path, exist_ok=True)
    claims = base64.urlsafe_b64encode(json.dumps({"exp": 4102444800, "https://api.openai.com/auth": {"chatgpt_user_id": user}}).encode()).decode().rstrip("=")
    with open(os.path.join(path, "auth.json"), "w", encoding="utf-8") as f:
        json.dump({"auth_mode": "chatgpt", "tokens": {"access_token": f"h.{claims}.s", "id_token": f"h.{claims}.s", "account_id": account}}, f)
    return str(path)


def test_rescan_skips_dismissed_and_restore_brings_back(home):
    d = _codex_dir(home / "home" / ".codex")
    entries = []
    assert acc.rescan(entries, [CODEX]) == (1, 0)
    dismissed = acc.dismiss([], entries.pop())                       # 사용자가 삭제
    skipped = []
    assert acc.rescan(entries, [CODEX], dismissed, skipped) == (0, 0) and entries == [] and len(skipped) == 1
    assert acc.rescan(entries, [CODEX], []) == (1, 0)                # «삭제한 계정 복원» = 목록을 비우고 탐색


def test_dismissed_matches_same_account_in_another_folder_and_undismiss(home):
    a = _codex_dir(home / "home" / ".codex")
    b = _codex_dir(home / "home" / ".codex-b")                       # 같은 계정(같은 user/account)의 다른 폴더
    entry = acc.new_entry(CODEX, a, acc.acct_id(CODEX, a))
    dismissed = acc.dismiss([], entry)
    assert acc.is_dismissed(set(dismissed), CODEX, a) and acc.is_dismissed(set(dismissed), CODEX, b)
    assert not acc.is_dismissed(set(dismissed), CLAUDE, a)           # 다른 서비스는 영향 없음
    left = acc.undismiss(dismissed, CODEX, b)                        # 직접 추가한 폴더 + 그 계정은 목록에서 빠지고
    assert not any(k.startswith("acct:") for k in left) and len(left) == 1   # 옛 폴더 키만 남는다
    assert acc.dismiss(dismissed, entry) == dismissed                # 중복으로 쌓이지 않는다


def test_sanitize_dismissed_and_active():
    assert acc.sanitize_dismissed(None) == [] and acc.sanitize_dismissed(["a", 3, ""]) == ["a"]
    assert acc.sanitize_view_mode("switch") == "switch" and acc.sanitize_view_mode("x") == "all"
    assert acc.sanitize_active({"codex": "codex|C", "bad": 1, "x": ""}) == {"codex": "codex|C"}


def test_shown_entries_switch_picks_one_per_provider():
    key = lambda e: f"{e['provider']}|{e['path']}"                   # noqa: E731
    es = [{"provider": "claude_code", "path": "A"}, {"provider": "codex", "path": "C"},
          {"provider": "claude_code", "path": "B"}, {"provider": "codex", "path": "D"}]
    assert acc.shown_entries(es, "all", {}, key) == es
    assert [key(e) for e in acc.shown_entries(es, "switch", {}, key)] == ["claude_code|A", "codex|C"]          # 활성 없으면 첫 항목
    act = {"claude_code": "claude_code|B", "codex": "codex|D"}
    assert [key(e) for e in acc.shown_entries(es, "switch", act, key)] == ["claude_code|B", "codex|D"]        # 원래 순서 유지
    assert [key(e) for e in acc.shown_entries(es, "switch", {"codex": "codex|gone"}, key)] == ["claude_code|A", "codex|C"]
