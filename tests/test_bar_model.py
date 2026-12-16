"""바 구성 모델(블록 → 줄): 설정 정리·이전 판과 같은 auto 모습·프리셋·지표 고르기·«—»·리셋 지난 값 추정·오래된 값·
리셋 표기·작업 표시줄 높이 안 1~3줄 배치(DPI 100~200%)."""
from datetime import datetime, timedelta

import pytest

import bar_model as bm
import i18n

KEY = lambda e: f"{e['provider']}|{e['path']}"            # noqa: E731
SHORT = lambda e: {"claude_code": "Claude", "codex": "Codex"}[e["provider"]]   # noqa: E731
NOW = datetime(2026, 12, 3, 10, 0, 0)


@pytest.fixture(autouse=True)
def english():
    prev = i18n.current_language()
    i18n.set_language("en")
    yield
    i18n.set_language(prev)


def ent(provider, path, label, windows=None):
    return {"provider": provider, "path": path, "label": label, "enabled": True, "windows": windows or {}}


def usage(p5=42.0, p7=71.0, fetched=NOW, r5=NOW + timedelta(hours=2, minutes=13), r7=NOW + timedelta(days=3, hours=4), scoped=()):
    return {"windows": [{"key": "5h", "pct": p5, "resets_at": r5}, {"key": "7d", "pct": p7, "resets_at": r7}],
            "scoped": [{"model": m, "pct": p} for m, p in scoped], "fetched_at": fetched}


def ctx(entries, data, look=None, label=False, show_scoped=True, stale_after=600):
    S = {"style": {"label": label}, "show_scoped": show_scoped}
    return {"settings": S, "look": look or dict(bm.DEFAULT_LOOK), "now": NOW, "official": False, "stale_after": stale_after,
            "data": data, "entries": {KEY(e): e for e in entries}, "key_of": KEY, "short_of": SHORT}


A = ent("claude_code", "A", "work")
B = ent("claude_code", "B", "home")
C = ent("codex", "C", "me")


# ---------- 설정 정리 ----------

def test_sanitize_bar_defaults_and_limits():
    assert bm.sanitize_bar(None) == bm.DEFAULT_BAR
    assert bm.sanitize_bar({"layout": "custom", "blocks": []})["layout"] == "auto"      # 블록 없는 custom → auto
    raw = {"layout": "custom", "look": {"reset": "left", "bar_w": 9999, "font": 10, "warn": 90, "danger": 60},
           "blocks": [
               {"id": "b1", "lines": [{"account": "k", "metric": m} for m in ("5h", "7d", "long", "short")]},
               {"id": "b1", "label": "x" * 99, "lines": [{"account": "k", "metric": "scoped:Fable", "text": "{account}",
                                                         "show": {"bar": False, "evil": True}}]},
               {"id": "bad id!", "lines": [{"account": "k", "metric": "rm -rf"}]},        # 잘못된 지표만 → 블록째 버림
               "junk",
           ]}
    b = bm.sanitize_bar(raw)
    assert b["layout"] == "custom" and len(b["blocks"]) == 2
    assert len(b["blocks"][0]["lines"]) == bm.MAX_LINES
    assert b["blocks"][1]["id"] != "b1" and len(b["blocks"][1]["label"]) == bm.TEXT_MAX
    assert b["blocks"][1]["lines"][0]["show"] == {"label": True, "bar": False, "pct": True, "reset": True}
    assert b["look"] == {"reset": "left", "bar_w": 200, "font": 70, "warn": 59, "danger": 60}
    many = {"layout": "custom", "blocks": [{"lines": [{"account": "k", "metric": "7d"}]}] * 50}
    assert len(bm.sanitize_bar(many)["blocks"]) == bm.MAX_BLOCKS


def test_drop_accounts_removes_and_remaps():
    bar = bm.sanitize_bar({"layout": "custom", "blocks": [
        {"id": "b1", "lines": [{"account": "x", "metric": "7d"}, {"account": "gone", "metric": "7d"}]},
        {"id": "b2", "lines": [{"account": "gone", "metric": "5h"}]},
        {"id": "b3", "lines": [{"account": "merged", "metric": "5h"}]}]})
    out = bm.drop_accounts(bar, {"x"}, remap={"merged": "x"})
    assert [b["id"] for b in out["blocks"]] == ["b1", "b3"]
    assert [ln["account"] for ln in out["blocks"][0]["lines"]] == ["x"] and out["blocks"][1]["lines"][0]["account"] == "x"
    assert bm.drop_accounts(bar, set())["layout"] == "auto"


# ---------- auto = 이전 판 모습 ----------

def test_auto_layout_matches_previous_version():
    bar = bm.sanitize_bar(None)
    blocks = bm.blocks_for(bar, [A, C], KEY)
    assert [b["id"] for b in blocks] == ["claude_code|A", "codex|C"]          # 이전 판 fixed_entry 값이 그대로 블록 id
    data = {"claude_code|A": {"usage": usage(scoped=[("Fable", 56.0)])}, "codex|C": {"error": "err_network"}}
    r = bm.resolve(blocks, ctx([A, C], data))
    a, c = r
    assert [ln["label"] for ln in a["lines"]] == ["5h", "7d"]
    assert [ln["pct_text"] for ln in a["lines"]] == ["42%", "71%"]
    assert a["lines"][0]["reset_text"] == "↺12:13" and a["lines"][1]["reset_text"].startswith("↺12/06")
    assert [x["kind"] for x in a["after"]] == ["scoped"] and a["after"][0]["pct_text"] == "56%"
    assert a["lines"][1]["level"] == "warn" and all(ln["bar"] for ln in a["lines"])
    assert c["message"].startswith("⚠") and c["message_warn"]


def test_auto_respects_window_choice_and_scoped_off():
    a = ent("claude_code", "A", "work", windows={"5h": False})
    r = bm.resolve(bm.blocks_for(bm.DEFAULT_BAR, [a], KEY),
                   ctx([a], {"claude_code|A": {"usage": usage(scoped=[("Fable", 5.0)])}}, show_scoped=False, label=True))
    assert [ln["label"] for ln in r[0]["lines"]] == ["7d"] and r[0]["after"] == [] and r[0]["label"] == "work"


def test_materialize_auto_starts_from_current_look():
    a = ent("claude_code", "A", "work", windows={"7d": False})
    blocks = bm.materialize_auto([a, C], KEY, {"claude_code|A": {"usage": usage()}}, show_scoped=True, label_on=False)
    assert [[ln["metric"] for ln in b["lines"]] for b in blocks] == [["5h"], ["5h", "7d"]]
    assert all(b["tail"] for b in blocks) and [b["id"] for b in blocks] == ["b1", "b2"]


# ---------- 프리셋 ----------

def test_presets():
    ents = [A, B, C]
    assert bm.preset_bar("per_account", ents, KEY, SHORT)["layout"] == "auto"
    sw = bm.preset_bar("service_weekly", ents, KEY, SHORT)
    assert sw["layout"] == "custom" and [b["label"] for b in sw["blocks"]] == ["Claude", "Codex"]
    assert [[ln["account"] for ln in b["lines"]] for b in sw["blocks"]] == [["claude_code|A", "claude_code|B"], ["codex|C"]]
    assert {ln["metric"] for b in sw["blocks"] for ln in b["lines"]} == {"long"}
    aw = bm.preset_bar("all_weekly", ents + [ent("codex", "D", "x")], KEY, SHORT)
    assert [len(b["lines"]) for b in aw["blocks"]] == [3, 1]
    assert aw["blocks"][0]["lines"][0]["text"] == "{service} {account}"
    one = bm.preset_bar("one_line", ents, KEY, SHORT)
    assert len(one["blocks"]) == 3 and all(len(b["lines"]) == 1 and not b["lines"][0]["show"]["reset"] for b in one["blocks"])
    ss = bm.preset_bar("session", ents, KEY, SHORT)
    assert {ln["metric"] for b in ss["blocks"] for ln in b["lines"]} == {"short"}
    assert bm.preset_bar("service_weekly", [], KEY, SHORT)["layout"] == "auto"
    assert bm.same_layout(sw, bm.preset_bar("service_weekly", ents, KEY, SHORT, look={"bar_w": 50}))
    assert not bm.same_layout(sw, one)
    for p in bm.PRESETS:      # 프리셋 결과는 그대로 저장해도 정리(sanitize) 뒤 같은 모습
        pb = bm.preset_bar(p, ents, KEY, SHORT)
        assert bm.same_layout(bm.sanitize_bar(pb), pb)


def test_two_claude_accounts_weekly_two_lines():
    """사용자 예시: Claude 계정 2개의 주간 사용량을 두 줄로."""
    bar = bm.preset_bar("service_weekly", [A, B], KEY, SHORT)
    data = {"claude_code|A": {"usage": usage(p7=71.0)}, "claude_code|B": {"usage": usage(p7=12.0)}}
    (blk,) = bm.resolve(bm.blocks_for(bar, [A, B], KEY), ctx([A, B], data))
    assert [(ln["label"], ln["pct_text"]) for ln in blk["lines"]] == [("work", "71%"), ("home", "12%")]
    assert blk["align"] and blk["accounts"] == ["claude_code|A", "claude_code|B"]


# ---------- 지표 ----------

def test_pick_metric():
    u = usage(scoped=[("Fable", 30.0)])
    u["windows"].append({"key": "30d", "pct": 5.0, "resets_at": None})
    assert bm.pick_metric(u, "short")["key"] == "5h"
    assert bm.pick_metric(u, "long")["key"] == "30d"
    assert bm.pick_metric(u, "30d")["pct"] == 5.0
    assert bm.pick_metric(u, "scoped:Fable")["pct"] == 30.0
    assert bm.pick_metric(u, "scoped:Nope") is None and bm.pick_metric(u, "1h") is None and bm.pick_metric(None, "5h") is None
    keys = [k for k, _ in bm.metric_choices({"x": {"usage": u}})]
    assert keys[:4] == ["5h", "7d", "short", "long"] and "30d" in keys and "scoped:Fable" in keys


def test_missing_metric_and_missing_data_show_dash():
    five_only = {"windows": [{"key": "5h", "pct": 10.0, "resets_at": None}], "scoped": [], "fetched_at": NOW}
    blk = bm.new_block([bm.new_line("claude_code|A", "7d"), bm.new_line("codex|C", "5h"), bm.new_line("claude_code|B", "5h")])
    data = {"claude_code|A": {"usage": five_only}, "codex|C": {"error": "err_token_expired"}}
    (r,) = bm.resolve([blk], ctx([A, B, C], data))
    assert [ln["pct_text"] for ln in r["lines"]] == ["—", "—", "…"]
    assert r["lines"][1]["warn"] and not r["lines"][2]["warn"]


def test_line_text_placeholders():
    ln = bm.new_line("claude_code|A", "7d", "{service} {account} {metric}")
    assert bm.line_text(ln, A, "Claude", "7d") == "Claude work 7d"
    assert bm.line_text(bm.new_line("k", "7d", "{nope} {"), A, "Claude", "7d") == "{nope} {"
    assert bm.line_text(bm.new_line("k", "7d", ""), A, "Claude", "7d") == "7d"


# ---------- 만료·오래된 값 ----------

def test_reset_passed_shows_estimate_not_old_percent():
    old = usage(p5=93.0, fetched=NOW - timedelta(hours=6), r5=NOW - timedelta(hours=1))
    blk = bm.new_block([bm.new_line("claude_code|A", "5h"), bm.new_line("claude_code|A", "7d")])
    (r,) = bm.resolve([blk], ctx([A], {"claude_code|A": {"usage": old, "error": "err_token_expired"}}))
    five, seven = r["lines"]
    assert five["pct_text"] == "≈0%" and five["estimated"] and five["dim"] and five["fill"] == 0.0
    assert five["reset_text"] == "↺reset" and "93" not in five["pct_text"]
    assert seven["pct_text"] == "71%" and seven["dim"] and seven["suffix"] == "(6 h ago)" and seven["warn"]
    # auto 블록도 같은 규칙 (이전 판은 옛 % 를 그렸다)
    (a,) = bm.resolve(bm.blocks_for(bm.DEFAULT_BAR, [A], KEY), ctx([A], {"claude_code|A": {"usage": old}}))
    assert a["lines"][0]["pct_text"] == "≈0%" and a["after"][0] == {"kind": "stale", "text": "(6 h ago)"}


def test_value_fetched_after_reset_is_kept():
    u = usage(p5=3.0, fetched=NOW, r5=NOW - timedelta(minutes=1))     # 리셋 뒤에 받은 값이면 그대로
    w = bm.pick_metric(u, "5h")
    v = bm.resolve_value(w, u, NOW, bm.DEFAULT_LOOK, False, {k: True for k in bm.SHOW_KEYS})
    assert v["pct_text"] == "3%" and not v["estimated"]


def test_stale_and_age_text():
    d = {"usage": usage(fetched=NOW - timedelta(minutes=5))}
    assert bm.stale_seconds(d, NOW, False, 600) is None
    d = {"usage": usage(fetched=NOW - timedelta(days=2, hours=1))}
    assert bm.age_text(bm.stale_seconds(d, NOW, False, 600)) == "(2 d ago)"
    assert bm.age_text(90) == i18n.t("stale_ago", m=1)
    assert bm.stale_seconds({"usage": usage(fetched=NOW), "saved_at": NOW - timedelta(hours=1)}, NOW, True, 600) == 3600


def test_fmt_reset_modes():
    assert bm.fmt_reset(NOW + timedelta(hours=2, minutes=13), "time", NOW) == "12:13"
    assert bm.fmt_reset(NOW + timedelta(days=1), "time", NOW) == "12/04 10:00"
    assert bm.fmt_reset(NOW + timedelta(hours=2, minutes=13), "left", NOW) == "2h13m"
    assert bm.fmt_reset(NOW + timedelta(days=3, hours=4), "left", NOW) == "3d4h"
    assert bm.fmt_reset(NOW + timedelta(seconds=20), "left", NOW) == "1m"
    assert bm.fmt_reset(None, "left", NOW) == ""
    i18n.set_language("ko")
    assert bm.fmt_reset(NOW + timedelta(hours=2, minutes=13), "left", NOW) == "2시간13분"


def test_look_thresholds_drive_level():
    look = bm.sanitize_look({"warn": 20, "danger": 40})
    assert [bm.level(p, look) for p in (10, 20, 39, 40)] == ["ok", "warn", "warn", "danger"]


# ---------- 세로 배치 ----------

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("base_h", (48, 40))
@pytest.mark.parametrize("n", (1, 2, 3))
@pytest.mark.parametrize("font", (70, 100, 150))
def test_lines_fit_inside_taskbar(scale, base_h, n, font):
    h = int(round(base_h * scale))
    s = bm.line_slots(h, n, scale, font)
    ys, em = s["ys"], s["em_big"]
    assert len(ys) == n and ys == sorted(ys)
    assert ys[0] - bm.INK_TOP * em >= 1 - 1e-6, "위로 잘림"
    assert ys[-1] + bm.INK_BOTTOM * em <= h - 1 + 1e-6, "아래로 잘림"
    for a, b in zip(ys, ys[1:]):
        assert b - a - bm.INK_H * em >= 1 - 1e-6, "줄끼리 겹침"
        assert b - a >= s["bar_h"] + 1, "막대끼리 겹침"
    assert ys[0] - s["bar_h"] / 2 >= 0 and ys[-1] + s["bar_h"] / 2 <= h
    small_em = -s["small"] if s["small"] < 0 else s["small"] * scale * 96 / 72
    assert small_em <= em + 1e-6


def test_legacy_fonts_kept_for_one_or_two_lines():
    assert bm.line_slots(48, 2, 1.0, 100)["big"] == 11 and bm.line_slots(48, 2, 1.0, 100)["small"] == 9
    assert bm.slot_ys(48, 2) == [13, 34]
    assert bm.line_slots(48, 3, 1.0, 100)["big"] < 0        # 3줄은 px 로 맞춘다


@pytest.mark.parametrize("text", ["{account.x}", "{account[0]}", "{0}", "{}", "{metric!r}", "{service:>{x}}", "}{", "{{metric}}"])
def test_line_text_never_raises_on_user_text(text):
    """사용자가 넣은 줄 글자가 무엇이든 예외 없이 글자로 — str.format 을 쓰던 판은 {account.x} 에서 바 그리기가 멈췄다."""
    out = bm.line_text(bm.new_line("k", "7d", text), A, "Claude", "7d")
    assert isinstance(out, str)


def test_line_text_replaces_only_three_tokens_once():
    e = dict(A, label="{metric}")                                   # 라벨 안의 토큰은 다시 바꾸지 않는다
    assert bm.line_text(bm.new_line("k", "7d", "{account}/{service}/{metric} {account.x}"), e, "Claude", "7d") == \
        "{metric}/Claude/7d {account.x}"
    assert bm.line_text(bm.new_line("k", "7d", "{{metric}}"), A, "Claude", "7d") == "{7d}"


def test_block_label_tokens_follow_account_name():
    """auto → 직접 구성 변환은 계정 이름을 글자로 굳히지 않고 {account} 토큰으로 — 이름이 바뀌면 블록 라벨도 따라간다."""
    blocks = bm.materialize_auto([A], KEY, {}, show_scoped=False, label_on=True)
    assert blocks[0]["label"] == "{account}"
    bar = {"layout": "custom", "blocks": blocks, "look": dict(bm.DEFAULT_LOOK)}
    by = {KEY(A): A}
    assert bm.block_name(blocks[0], by, lambda e: "Claude") == A["label"]
    renamed = dict(A, label="새이름")
    assert bm.block_name(blocks[0], {KEY(A): renamed}, lambda e: "Claude") == "새이름"
    assert bm.fill_tokens("{service}·{account}", renamed, "Claude") == "Claude·새이름"
    assert bm.sanitize_bar(bar)["blocks"][0]["label"] == "{account}"


# ---------- custom 인데 어느 블록에도 없는 켜진 계정은 자동 블록으로 보인다 ----------

def test_custom_layout_appends_unreferenced_enabled_accounts():
    bar = bm.sanitize_bar({"layout": "custom", "blocks": [{"id": "b1", "label": "Claude", "lines": [{"account": KEY(A), "metric": "long"}]}]})
    blocks = bm.blocks_for(bar, [A, B, C], KEY)
    assert [b["id"] for b in blocks] == ["b1", KEY(B), KEY(C)]            # 지정 블록 + 나머지 켜진 계정 (Codex 가 안 뜨던 버그)
    assert blocks[1].get("auto") and blocks[2].get("auto")
    assert [b["id"] for b in bm.blocks_for(bar, [A], KEY)] == ["b1"]     # 다 가리키고 있으면 그대로
    assert [b["id"] for b in bm.blocks_for(bar, [C], KEY)] == [KEY(C)]   # 지정 블록의 계정이 꺼졌으면 블록은 빠진다
