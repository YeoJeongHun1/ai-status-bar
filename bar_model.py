"""
바 구성 — «블록(열) → 줄(1~3)» 모델. 순수 로직 (tkinter 없음, pytest 대상: tests/test_bar_model.py).

설정 settings["bar"]:
    {"layout": "auto" | "custom",
     "blocks": [ {"id": "b1", "label": "Claude", "tail": False,
                  "lines": [ {"account": "<항목 키 provider|path>", "metric": "7d", "text": "{account}",
                              "show": {"label": True, "bar": True, "pct": True, "reset": True}} , ... (1~3) ]} , ... ],
     "look": {"reset": "time" | "left", "bar_w": 90, "font": 100, "warn": 50, "danger": 80}}

- layout "auto" = 이전 판과 똑같은 모습: 켜진 계정마다 블록 하나, 줄 = 그 계정의 창(5h/7d, 계정별 선택), 모델별 한도는 오른쪽에 이어서.
  기존 사용자의 설정은 이 값으로 이행되므로 화면이 그대로다 (look 기본값 = 이전 판의 막대 폭·글자 크기·색 경계).
- layout "custom" = 사용자가 고른 블록들. 한 블록에 서로 다른 계정·서비스의 줄을 섞을 수 있다.
- metric: "5h" · "7d" · 응답에 오는 다른 창 키("30d" 등) · "short"(가장 짧은 창) · "long"(가장 긴 창) · "scoped:<모델>".
  데이터가 없으면 «—». 줄 text 의 {account} {service} {metric} 은 계정 라벨·서비스 짧은 이름·지표 이름으로 바뀐다.
- resolve_*() 가 그릴 내용(글자·색 단계·흐림·추정 여부)을 정하고, 측정·그리기만 tk 쪽(ai_status_bar.py)이 한다.
"""
import copy
import re
from datetime import datetime

from i18n import t, tr_error

MAX_LINES = 3
MAX_BLOCKS = 12
LAYOUTS = ("auto", "custom")
RESET_FORMATS = ("time", "left")
SHOW_KEYS = ("label", "bar", "pct", "reset")
BAR_W_RANGE = (30, 200)
FONT_RANGE = (70, 150)
TEXT_MAX = 40
METRIC_RE = re.compile(r"^(short|long|\d{1,4}[hd]|scoped:[^\n]{1,40})$")
DEFAULT_LOOK = {"reset": "time", "bar_w": 90, "font": 100, "warn": 50, "danger": 80}
DEFAULT_BAR = {"layout": "auto", "blocks": [], "look": dict(DEFAULT_LOOK)}
PRESETS = ("per_account", "service_weekly", "all_weekly", "one_line", "session")


# ---------- 설정 정리 (화이트리스트·범위) ----------

def _int(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def new_line(account, metric="7d", text="", show=None):
    sh = {k: True for k in SHOW_KEYS}
    sh.update({k: bool(v) for k, v in (show or {}).items() if k in SHOW_KEYS})
    return {"account": account, "metric": metric, "text": text, "show": sh}


def new_block(lines, label="", bid="b1", tail=False):
    return {"id": bid, "label": label, "tail": bool(tail), "lines": list(lines)[:MAX_LINES]}


def next_block_id(blocks):
    used = {b.get("id") for b in blocks}
    n = len(blocks) + 1
    while f"b{n}" in used:
        n += 1
    return f"b{n}"


def sanitize_look(raw):
    lk = dict(DEFAULT_LOOK)
    if not isinstance(raw, dict):
        return lk
    if raw.get("reset") in RESET_FORMATS:
        lk["reset"] = raw["reset"]
    lk["bar_w"] = _int(raw.get("bar_w"), *BAR_W_RANGE, DEFAULT_LOOK["bar_w"])
    lk["font"] = _int(raw.get("font"), *FONT_RANGE, DEFAULT_LOOK["font"])
    lk["danger"] = _int(raw.get("danger"), 2, 100, DEFAULT_LOOK["danger"])
    lk["warn"] = _int(raw.get("warn"), 1, 99, DEFAULT_LOOK["warn"])
    if lk["warn"] >= lk["danger"]:
        lk["warn"] = lk["danger"] - 1
    return lk


def sanitize_line(raw):
    if not isinstance(raw, dict):
        return None
    acc, metric = raw.get("account"), raw.get("metric")
    if not isinstance(acc, str) or not acc or len(acc) > 2048:
        return None
    if not isinstance(metric, str) or not METRIC_RE.match(metric):
        return None
    text = raw.get("text") if isinstance(raw.get("text"), str) else ""
    show = raw.get("show") if isinstance(raw.get("show"), dict) else {}
    return new_line(acc, metric, text[:TEXT_MAX], show)


def sanitize_bar(raw):
    """settings["bar"] 정리. 모르는 값은 기본값, 줄 1~3개, 블록 최대 MAX_BLOCKS, 줄 없는 블록은 버린다.
    custom 인데 블록이 하나도 없으면 auto."""
    b = copy.deepcopy(DEFAULT_BAR)
    if not isinstance(raw, dict):
        return b
    if raw.get("layout") in LAYOUTS:
        b["layout"] = raw["layout"]
    b["look"] = sanitize_look(raw.get("look"))
    used = set()
    for rb in (raw.get("blocks") if isinstance(raw.get("blocks"), list) else [])[:MAX_BLOCKS]:
        if not isinstance(rb, dict):
            continue
        raw_lines = rb.get("lines") if isinstance(rb.get("lines"), list) else []
        lines = [ln for ln in (sanitize_line(x) for x in raw_lines) if ln][:MAX_LINES]
        if not lines:
            continue
        bid = rb.get("id") if isinstance(rb.get("id"), str) and re.match(r"^[A-Za-z0-9_-]{1,32}$", rb.get("id") or "") else ""
        if not bid or bid in used:
            bid = next_block_id(b["blocks"] + [{"id": u} for u in used])
        used.add(bid)
        label = rb.get("label") if isinstance(rb.get("label"), str) else ""
        b["blocks"].append(new_block(lines, label[:TEXT_MAX], bid, rb.get("tail", False)))
    if b["layout"] == "custom" and not b["blocks"]:
        b["layout"] = "auto"
    return b


def drop_accounts(bar, valid_keys, remap=None):
    """없어진 계정을 가리키는 줄을 지운다(합친 계정은 remap 으로 바꿔 단다). 줄이 다 빠진 블록도 지운다."""
    remap = remap or {}
    out = copy.deepcopy(bar)
    blocks = []
    for blk in out["blocks"]:
        lines = []
        for ln in blk["lines"]:
            ln["account"] = remap.get(ln["account"], ln["account"])
            if ln["account"] in valid_keys:
                lines.append(ln)
        if lines:
            blk["lines"] = lines
            blocks.append(blk)
    out["blocks"] = blocks
    if out["layout"] == "custom" and not blocks:
        out["layout"] = "auto"
    return out


# ---------- 블록 목록 ----------

def auto_blocks(entries, key_of):
    """layout=auto: 켜진 계정마다 블록 하나 (id = 항목 키 → 이전 판의 fixed_entry 가 그대로 맞는다)."""
    return [{"id": key_of(e), "auto": True, "account": key_of(e), "label": "", "tail": False, "lines": []} for e in entries]


def blocks_for(bar, entries, key_of):
    """지금 그릴 블록들. custom 은 켜진 계정을 가리키는 줄이 하나라도 있는 블록 + 어느 블록에도 없는 켜진 계정(자동 블록)."""
    if bar["layout"] != "custom":
        return auto_blocks(entries, key_of)
    keys = {key_of(e) for e in entries}
    out = [blk for blk in bar["blocks"] if any(ln["account"] in keys for ln in blk["lines"])]
    # 켜져 있는데 어느 블록의 줄도 가리키지 않는 계정(나중에 추가·로그인한 계정)은 자동 블록으로 덧붙인다 —
    # 그렇지 않으면 «연결됐는데 바에 아무것도 안 뜨는» 계정이 생긴다. 숨기려면 계정을 끄면 된다.
    used = {ln["account"] for blk in out for ln in blk["lines"]}
    out += auto_blocks([e for e in entries if key_of(e) not in used], key_of)
    return out


def block_accounts(block):
    if block.get("auto"):
        return [block["account"]]
    out = []
    for ln in block["lines"]:
        if ln["account"] not in out:
            out.append(ln["account"])
    return out


def block_name(block, entries_by_key, short_of):
    """콤보·점 툴팁용 이름: 블록 라벨, 없으면 «서비스 계정» 들."""
    if block.get("label"):
        if "{" not in block["label"]:
            return block["label"]
        first = next((entries_by_key[k] for k in block_accounts(block) if k in entries_by_key), None)
        return fill_tokens(block["label"], first, short_of(first) if first else "")
    names = []
    for k in block_accounts(block):
        e = entries_by_key.get(k)
        if e:
            names.append(f"{short_of(e)} {e['label']}")
    return " · ".join(names) or block.get("id", "?")


# ---------- 지표 ----------

def window_seconds(key):
    m = re.match(r"^(\d+)([hd])$", str(key))
    if not m:
        return None
    return int(m.group(1)) * (3600 if m.group(2) == "h" else 86400)


def pick_metric(usage, metric):
    """usage 에서 지표 하나 → {"key", "pct", "resets_at"} 또는 None(그 계정에 그 창이 없음)."""
    if not usage:
        return None
    wins = [w for w in usage.get("windows") or [] if w]
    if metric in ("short", "long"):
        timed = [w for w in wins if window_seconds(w["key"]) is not None] or wins
        if not timed:
            return None
        pick = min if metric == "short" else max
        return pick(timed, key=lambda w: window_seconds(w["key"]) or 0)
    if metric.startswith("scoped:"):
        model = metric[len("scoped:"):]
        for s in usage.get("scoped") or []:
            if s.get("model") == model:
                return {"key": model, "pct": s["pct"], "resets_at": s.get("resets_at")}
        return None
    for w in wins:
        if w["key"] == metric:
            return w
    return None


def metric_name(metric):
    if metric == "short":
        return t("metric_short")
    if metric == "long":
        return t("metric_long")
    if metric.startswith("scoped:"):
        return metric[len("scoped:"):]
    return metric


def metric_choices(data_by_key):
    """지표 콤보 목록 (값, 표시) — 기본 창 + 데이터에 실제로 있는 창·모델."""
    out = [("5h", "5h"), ("7d", "7d"), ("short", t("metric_short")), ("long", t("metric_long"))]
    seen = {k for k, _ in out}
    for d in data_by_key.values():
        u = (d or {}).get("usage") or {}
        for w in u.get("windows") or []:
            if w["key"] not in seen and METRIC_RE.match(str(w["key"])):
                seen.add(w["key"])
                out.append((w["key"], w["key"]))
        for s in u.get("scoped") or []:
            k = f"scoped:{s['model']}"
            if k not in seen and METRIC_RE.match(k):
                seen.add(k)
                out.append((k, t("metric_scoped", model=s["model"])))
    return out


# ---------- 시각·나이 ----------

def naive(dt):
    """시간대가 붙은 datetime(Claude 응답) → 현지 naive. Codex·캐시 값은 이미 naive."""
    if dt is not None and dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def fmt_reset(dt, mode="time", now=None):
    """time: 오늘이면 12:09, 아니면 09/01 13:00 (이전 판과 같다) · left: 남은 시간 2h13m / 3d4h / 45m."""
    if not dt:
        return ""
    now = now or datetime.now()
    dt = naive(dt)
    if mode == "left":
        secs = int((dt - now).total_seconds())
        if secs <= 0:
            return t("dur_m", m=0)
        d, rem = divmod(secs, 86400)
        h, rem = divmod(rem, 3600)
        m = rem // 60
        if d:
            return t("dur_dh", d=d, h=h)
        if h:
            return t("dur_hm", h=h, m=m)
        return t("dur_m", m=max(1, m))
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    return dt.strftime("%m/%d %H:%M")


def age_text(seconds):
    """«(N분 전)» / «(N시간 전)» / «(N일 전)»."""
    m = int(max(0, seconds) // 60)
    if m < 60:
        return t("stale_ago", m=m)
    if m < 60 * 24:
        return t("stale_ago_h", h=m // 60)
    return t("stale_ago_d", d=m // (60 * 24))


def stale_seconds(d, now, official, stale_after):
    """값이 오래됐으면 그 나이(초), 아니면 None.
    공식 모드: 상태줄 export 의 saved_at (이전 판과 같은 규칙). 그 밖: 마지막 성공 조회 시각(디스크 캐시 포함)."""
    if not d or not d.get("usage"):
        return None
    ref = d.get("saved_at") if official and d.get("saved_at") else d["usage"].get("fetched_at")
    if not ref:
        return None
    age = (now - naive(ref)).total_seconds()
    return age if age > stale_after else None


def level(pct, look):
    if pct >= look["danger"]:
        return "danger"
    if pct >= look["warn"]:
        return "warn"
    return "ok"


# ---------- 그릴 내용 정하기 ----------

def resolve_value(w, usage, now, look, dim, show, legacy=False):
    """창 값 하나 → 그릴 조각. 리셋 시각이 지났는데 값이 그 전 것이면 옛 % 대신 «≈0%»(추정) + «리셋됨».
    legacy=True (auto 블록): 리셋 시각이 없어도 이전 판처럼 «↺» 를 그린다."""
    fetched = naive(usage.get("fetched_at")) if usage else None
    resets = naive(w.get("resets_at"))
    if resets and resets <= now and (fetched is None or fetched < resets):
        return {"pct": 0.0, "pct_text": t("pct_estimated"), "level": "none", "dim": True, "estimated": True,
                "fill": 0.0, "reset_text": "↺" + t("reset_passed") if show["reset"] else ""}
    pct = float(w["pct"])
    return {"pct": pct, "pct_text": f"{pct:.0f}%", "level": level(pct, look), "dim": dim, "estimated": False,
            "fill": max(0.0, min(pct, 100.0)) / 100.0,
            "reset_text": ("↺" + fmt_reset(resets, look["reset"], now)) if (show["reset"] and (resets or legacy)) else ""}


def _line(label, value, show, suffix="", warn=False, has_bar=True):
    out = {"label": label if show["label"] else "", "bar": bool(show["bar"] and has_bar), "show_pct": bool(show["pct"]),
           "suffix": suffix, "warn": warn}
    out.update(value)
    if not show["reset"]:
        out["reset_text"] = ""
    return out


def _missing(text):
    return {"pct": None, "pct_text": text, "level": "none", "dim": True, "estimated": False, "fill": 0.0, "reset_text": ""}


def resolve_auto(e, d, ctx):
    """layout=auto 블록 — 이전 판 draw_entry 와 같은 규칙."""
    S, now, look = ctx["settings"], ctx["now"], ctx["look"]
    out = {"id": ctx["key_of"](e), "accounts": [ctx["key_of"](e)], "auto": True, "align": False,
           "label": e["label"] if S["style"]["label"] else "", "lines": [], "after": [], "message": None, "message_warn": False}
    u = (d or {}).get("usage")
    if not u:
        if (d or {}).get("error"):
            out["message"], out["message_warn"] = f"⚠ {tr_error(d['error'])}", True
        else:
            out["message"] = t("bar_loading")
        return out
    age = stale_seconds(d, now, ctx["official"], ctx["stale_after"])
    wins = [w for w in u["windows"] if e["windows"].get(w["key"], True)]
    if not wins and not (S["show_scoped"] and u["scoped"]):
        out["message"] = t("bar_pick_items")
        return out
    full = {k: True for k in SHOW_KEYS}
    for w in wins[:2]:
        out["lines"].append(_line(w["key"], resolve_value(w, u, now, look, age is not None, full, legacy=True), full))
    if age is not None:
        out["after"].append({"kind": "stale", "text": age_text(age)})
    if S["show_scoped"]:
        for s in u["scoped"]:
            out["after"].append({"kind": "scoped", "model": s["model"], "pct_text": f"{s['pct']:.0f}%", "level": level(s["pct"], look),
                                 "pct": s["pct"]})
    if d.get("error"):
        out["after"].append({"kind": "warn"})
    return out


def line_text(ln, e, short, metric_shown):
    """줄 글자: {account}·{service}·{metric} 세 토큰만 그대로 바꾼다. str.format 은 쓰지 않는다
    ({account.x}·{0}·{} 같은 입력이 예외를 내 바 그리기가 멈추지 않게). 그 밖의 중괄호는 글자 그대로 둔다."""
    return fill_tokens(str(ln.get("text") or "{metric}"), e, short, metric_shown)


def fill_tokens(text, e, short, metric_shown=""):
    """{account}·{service}·{metric} 만 한 번씩 바꾼다 (줄 글자·블록 라벨 공용). 계정 이름은 항목의 지금 표시 이름(label)."""
    out, i = [], 0
    subs = {"{account}": str((e or {}).get("label") or ""), "{service}": str(short or ""), "{metric}": str(metric_shown or "")}
    while i < len(text):
        for tok, val in subs.items():
            if text.startswith(tok, i):
                out.append(val)
                i += len(tok)
                break
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def resolve_custom(blk, ctx):
    now, look = ctx["now"], ctx["look"]
    out = {"id": blk["id"], "accounts": [], "auto": False, "align": True, "label": blk.get("label") or "",
           "lines": [], "after": [], "message": None, "message_warn": False}
    if "{" in out["label"]:                  # 블록 라벨의 {account}·{service} — 블록 첫 계정 기준 (이름이 글자로 굳지 않게)
        first = next((ctx["entries"][ln["account"]] for ln in blk["lines"] if ln["account"] in ctx["entries"]), None)
        out["label"] = fill_tokens(out["label"], first, ctx["short_of"](first) if first else "")
    for ln in blk["lines"]:
        e = ctx["entries"].get(ln["account"])
        if e is None:
            continue
        if ln["account"] not in out["accounts"]:
            out["accounts"].append(ln["account"])
        d = ctx["data"].get(ln["account"]) or {}
        u = d.get("usage")
        short = ctx["short_of"](e)
        w = pick_metric(u, ln["metric"])
        shown = w["key"] if (w and ln["metric"] in ("short", "long")) else metric_name(ln["metric"])
        label = line_text(ln, e, short, shown)
        if not u:
            out["lines"].append(_line(label, _missing("—" if d.get("error") else "…"), ln["show"], warn=bool(d.get("error"))))
            continue
        age = stale_seconds(d, now, ctx["official"], ctx["stale_after"])
        suffix = age_text(age) if age is not None else ""
        if w is None:
            out["lines"].append(_line(label, _missing("—"), ln["show"], suffix=suffix, warn=bool(d.get("error"))))
            continue
        out["lines"].append(_line(label, resolve_value(w, u, now, look, age is not None, ln["show"]), ln["show"],
                                  suffix=suffix, warn=bool(d.get("error"))))
    if blk.get("tail"):
        for k in out["accounts"]:
            u = (ctx["data"].get(k) or {}).get("usage") or {}
            for s in u.get("scoped") or []:
                out["after"].append({"kind": "scoped", "model": s["model"], "pct_text": f"{s['pct']:.0f}%",
                                     "level": level(s["pct"], look), "pct": s["pct"]})
    if not out["lines"]:
        out["message"] = "—"
    return out


def resolve(blocks, ctx):
    """블록들 → 그릴 내용. ctx: settings, look, now, official, stale_after, data, entries(키→항목), key_of, short_of."""
    out = []
    for blk in blocks:
        if blk.get("auto"):
            e = ctx["entries"].get(blk["account"])
            if e is not None:
                out.append(resolve_auto(e, ctx["data"].get(blk["account"]), ctx))
        else:
            out.append(resolve_custom(blk, ctx))
    return out


# ---------- 세로 배치 (작업 표시줄 높이 안에 1~3줄) ----------

INK_TOP, INK_BOTTOM, INK_H = 0.35, 0.63, 0.98   # Segoe UI, anchor="w" 기준: 글자 잉크가 중심선 위로 0.35em·아래로 0.63em


def slot_ys(h, n):
    if n == 1:
        return [h // 2]
    if n == 2:
        return [int(h * 0.28), int(h * 0.72)]              # 이전 판과 같은 자리
    step, mid = h * 0.31, h * 0.48
    return [int(round(mid - step)), int(round(mid)), int(round(mid + step))]


def slot_cap(h, ys):
    """이 자리들에서 큰 글꼴이 가질 수 있는 최대 em(px) — 잉크가 위아래로 1px 안쪽, 줄끼리 1px 이상 떨어지게."""
    caps = [(ys[0] - 1) / INK_TOP, (h - 1 - ys[-1]) / INK_BOTTOM]
    caps += [(b - a - 1) / INK_H for a, b in zip(ys, ys[1:])]
    return max(6.0, min(caps))


def line_slots(h, n, scale=1.0, font_pct=100):
    """줄 n 개의 세로 중심과 글꼴 크기. 반환 {"ys", "small", "big", "bar_h", "em_big"}.
    small/big 은 tk 글꼴 크기: 1~2줄·글자 100% 면 이전 판과 똑같이 9/11 pt, 그 밖(3줄·크기 조절)은 음수(px)로
    작업 표시줄 높이 안에 들어가게 맞춘다 (DPI 100~200% 모두 — tests/test_bar_model.py)."""
    n = max(1, min(MAX_LINES, int(n)))
    f = max(FONT_RANGE[0], min(FONT_RANGE[1], int(font_pct))) / 100.0
    ys = slot_ys(h, n)
    pt_px = scale * 96 / 72
    if n <= 2 and f == 1.0:
        big, small, em_big = 11, 9, 11 * pt_px
    else:
        em_big = max(6, int(min(11 * f * pt_px, slot_cap(h, ys))))
        em_small = max(6, int(min(9 * f * pt_px, em_big * 9 / 11)))
        big, small = -em_big, -em_small
    bar_h = int(7 * scale)
    if n == 3:
        bar_h = min(bar_h, max(3, int(em_big * 0.5)))
    return {"ys": ys, "small": small, "big": big, "bar_h": bar_h, "em_big": em_big}


# ---------- 원클릭 프리셋 ----------

def _chunks(xs, n=MAX_LINES):
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def preset_bar(name, entries, key_of, short_of, look=None):
    """원클릭 프리셋 → settings["bar"]. entries 는 켜진 계정(표시 순서)."""
    look = sanitize_look(look)
    if name == "per_account" or not entries:
        return {"layout": "auto", "blocks": [], "look": look}
    blocks = []

    def add(lines, label=""):
        blocks.append(new_block(lines, label, next_block_id(blocks)))

    if name in ("service_weekly", "session"):
        metric = "long" if name == "service_weekly" else "short"
        order = []
        for e in entries:
            if e["provider"] not in order:
                order.append(e["provider"])
        for pid in order:
            mine = [e for e in entries if e["provider"] == pid]
            for part in _chunks(mine):
                add([new_line(key_of(e), metric, "{account}") for e in part], short_of(part[0]))
    elif name == "all_weekly":
        for part in _chunks(list(entries)):
            mixed = len({e["provider"] for e in part}) > 1
            add([new_line(key_of(e), "long", "{service} {account}" if mixed else "{account}") for e in part])
    elif name == "one_line":
        for e in entries:
            add([new_line(key_of(e), "long", "{account}", {"reset": False})])
    else:
        return {"layout": "auto", "blocks": [], "look": look}
    return {"layout": "custom", "blocks": blocks, "look": look}


def same_layout(a, b):
    """프리셋 강조용: 블록 id 와 look 은 무시하고 구성만 비교."""
    def shape(x):
        if x["layout"] != "custom":
            return "auto"
        return [(blk.get("label", ""), [(ln["account"], ln["metric"], ln["text"], tuple(sorted(ln["show"].items()))) for ln in blk["lines"]])
                for blk in x["blocks"]]
    return shape(a) == shape(b)


def materialize_auto(entries, key_of, data, show_scoped, label_on):
    """«직접 구성» 으로 바꿀 때 지금 자동 모습에서 시작: 계정마다 블록, 줄 = 그 계정의 켜진 창(데이터 기준, 없으면 5h·7d)."""
    blocks = []
    for e in entries:
        u = ((data.get(key_of(e)) or {}).get("usage")) or {}
        keys = [w["key"] for w in u.get("windows") or [] if METRIC_RE.match(str(w["key"]))] or ["5h", "7d"]
        keys = [k for k in keys if e["windows"].get(k, True)][:2] or keys[:1]
        lines = [new_line(key_of(e), k, "") for k in keys]
        blocks.append(new_block(lines, "{account}" if label_on else "", next_block_id(blocks), tail=show_scoped))   # 이름은 토큰으로 — 계정이 바뀌면 따라간다
    return blocks
