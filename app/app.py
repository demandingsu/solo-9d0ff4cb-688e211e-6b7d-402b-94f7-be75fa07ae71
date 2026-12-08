"""实训卡网页应用。

页面：
  /                     首页：卡列表（草稿 / 已发）
  /teacher/<slug>       老师编辑页（最多 30 步、12 项检查）
  /run/<slug>           学生端：按卡点选操作（仅已发卡）
  /replay/<slug>        核查报告路线复走（草稿用，老师端）

关键规则：
  * 保存草稿只做结构校验；发卡前必须重新核查且 ok=True；
  * 退回修改时草稿与已发卡分行存储，学生页原卡照常使用；
  * 学生端每次推进都走 engine.replay，服务端判定，不信前端。
"""

from __future__ import annotations

import os
import re

from flask import (
    Flask,
    abort,
    jsonify,
    render_template,
    request,
    url_for,
)

from .engine import (
    CardError,
    describe_route,
    find_option,
    replay,
    validate_card,
    verify,
)
from .sample import SAMPLE_CARD
from .storage import Store

SAMPLE_SLUG = "camera-white-balance"

app = Flask(__name__)
app.config["DB_PATH"] = os.environ.get("CARD_DB_PATH", "/data/cards.db")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-training-card-secret")
store = Store(app.config["DB_PATH"])
store.seed_if_empty(SAMPLE_SLUG, SAMPLE_CARD)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def _slug_ok(slug: str) -> bool:
    return bool(SLUG_RE.match(slug or ""))


def _json_body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise CardError(["请求体必须是 JSON 对象"])
    return data


# --------------------------------------------------------------------------- #
# 页面
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    return render_template("index.html", cards=store.list_cards())


@app.get("/teacher/<slug>")
def teacher_edit(slug: str):
    if not _slug_ok(slug):
        abort(404)
    draft = store.get_draft(slug)
    published = store.get_published(slug)
    if draft is None and published is None:
        abort(404)
    card = draft["content"] if draft else published["content"]
    report = draft["report"] if draft else None
    return render_template(
        "editor.html",
        slug=slug,
        card=card,
        report=report,
        revision=(draft or published)["revision"],
        has_published=published is not None,
        published_version=published["version"] if published else None,
        limits={"max_steps": 30, "max_checks": 12},
    )


@app.get("/run/<slug>")
def student_run(slug: str):
    if not _slug_ok(slug):
        abort(404)
    published = store.get_published(slug)
    if published is None:
        return render_template("not_published.html", slug=slug), 404
    return render_template(
        "runner.html",
        slug=slug,
        card=published["content"],
        mode="student",
        card_version=published["version"],
    )


@app.get("/replay/<slug>")
def teacher_replay(slug: str):
    """核查报告的网页复走：把 route 选项序列带进 runner 逐步重放。"""
    if not _slug_ok(slug):
        abort(404)
    draft = store.get_draft(slug)
    if draft is None:
        abort(404)
    return render_template(
        "runner.html",
        slug=slug,
        card=draft["content"],
        mode="replay",
        card_version=draft["version"],
    )


# --------------------------------------------------------------------------- #
# 老师端 API
# --------------------------------------------------------------------------- #
@app.post("/api/cards")
def api_create_card():
    data = _json_body()
    slug = str(data.get("slug", "")).strip()
    if not _slug_ok(slug):
        return jsonify({"ok": False, "errors": ["卡标识只能用小写字母、数字和中划线（2-64 位）"]}), 400
    if store.get_draft(slug) or store.get_published(slug):
        return jsonify({"ok": False, "errors": [f"卡 {slug} 已存在"]}), 409
    try:
        store.save_draft(slug, data.get("card", {}))
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    return jsonify({"ok": True, "redirect": url_for("teacher_edit", slug=slug)})


@app.post("/api/cards/<slug>/draft")
def api_save_draft(slug: str):
    if not _slug_ok(slug):
        abort(404)
    if not store.get_draft(slug) and not store.get_published(slug):
        abort(404)
    try:
        content = validate_card(_json_body().get("card", {}))
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    # 保存即产生新修订并清掉旧核查报告：别的页面正在进行的核查/发卡
    # 之后会因修订号对不上而失败，不会把旧结果写到这份新稿上。
    saved = store.save_draft(slug, content, report=None)
    return jsonify({
        "ok": True,
        "id": saved["id"],
        "version": saved["version"],
        "revision": saved["revision"],
    })


def _submission(data: dict) -> tuple[dict | None, int | None, list[str]]:
    """解析核查/发卡请求里「本次提交的稿」及其修订号。"""
    errors: list[str] = []
    if "card" not in data:
        errors.append("缺少本次提交的卡片内容 card")
    if "base_revision" not in data:
        errors.append("缺少本次提交的修订号 base_revision")
    if errors:
        return None, None, errors
    try:
        base_revision = int(data["base_revision"])
    except (TypeError, ValueError):
        return None, None, ["base_revision 必须是整数"]
    if base_revision <= 0:
        return None, None, ["base_revision 必须为正整数"]
    return data.get("card", {}), base_revision, []


def _stale_payload() -> tuple:
    return jsonify({
        "ok": False,
        "stale": True,
        "errors": [
            "草稿已被另一页面更新：本次核查/发卡针对的是旧稿，结果已作废。"
            "新草稿与学生页已发卡均保持不变，请刷新页面后重新核查。"
        ],
    }), 409


@app.post("/api/cards/<slug>/verify")
def api_verify(slug: str):
    """核查本次提交的稿；仅当草稿仍是同一修订时才把报告写回。"""
    if not _slug_ok(slug):
        abort(404)
    draft = store.get_draft(slug)
    if draft is None:
        return jsonify({"ok": False, "errors": ["没有草稿，请先保存"]}), 404
    data = _json_body()
    content, base_revision, errors = _submission(data)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    try:
        content = validate_card(content)
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    # 核查的是请求里带来的本次提交，不读库里的「最新稿」
    report = verify(content)
    # 写回前原子校验修订号：期间另一页存了新稿 => 409，报告不写回
    saved = store.attach_report_if_current(slug, base_revision, report)
    if saved is None:
        return _stale_payload()
    return jsonify(_report_with_routes(slug, content, report))


@app.post("/api/cards/<slug>/publish")
def api_publish(slug: str):
    """核查本次提交的稿，通过且修订号仍匹配时才发卡。"""
    if not _slug_ok(slug):
        abort(404)
    draft = store.get_draft(slug)
    if draft is None:
        return jsonify({"ok": False, "errors": ["没有草稿，无法发卡"]}), 404
    data = _json_body()
    content, base_revision, errors = _submission(data)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    try:
        content = validate_card(content)
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    # 发卡前强制核查「本次提交」，杜绝拿着别的页面/旧报告的稿发卡
    report = verify(content)
    if not report["ok"]:
        # 退回报告同样只允许挂在同一修订的草稿上
        saved = store.attach_report_if_current(slug, base_revision, report)
        if saved is None:
            return _stale_payload()
        return jsonify({
            "ok": False,
            "errors": ["核查未通过，已退回，学生页继续使用原卡"],
            "report": _report_with_routes(slug, content, report),
        }), 422
    outcome, published = store.publish_if_current(
        slug, base_revision, content, report
    )
    if outcome == "stale":
        return _stale_payload()
    return jsonify({
        "ok": True,
        "version": published["version"],
        "revision": published["revision"],
        "redirect": url_for("student_run", slug=slug),
    })


def _report_with_routes(slug: str, card: dict, report: dict) -> dict:
    """给报告里的每条路线补上人类可读步骤与复走链接。"""
    replay_url = url_for("teacher_replay", slug=slug)

    def enrich(route: list[str]) -> dict:
        return {
            "option_ids": route,
            "lines": describe_route(card, route),
            "replay_url": f"{replay_url}?route={','.join(route)}" if route else replay_url,
        }

    out = dict(report)
    out["leaks"] = [
        {**leak, "route_detail": enrich(leak["route"])} for leak in report["leaks"]
    ]
    if report["no_pass"]:
        out["no_pass"] = {
            **report["no_pass"],
            "route_detail": enrich(report["no_pass"]["route"]),
        }
    if report["passing_route"] is not None:
        out["passing_route_detail"] = enrich(report["passing_route"])
    return out


# --------------------------------------------------------------------------- #
# 学生端 API（服务端权威推进）
# --------------------------------------------------------------------------- #
@app.post("/api/run/<slug>/start")
def api_run_start(slug: str):
    published = store.get_published(slug)
    if published is None:
        return jsonify({"ok": False, "errors": ["该卡尚未发布"]}), 404
    card = published["content"]
    state = replay(card, [])
    return jsonify({"ok": True, "state": _state_payload(card, state)})


@app.post("/api/run/<slug>/choose")
def api_run_choose(slug: str):
    published = store.get_published(slug)
    if published is None:
        return jsonify({"ok": False, "errors": ["该卡尚未发布"]}), 404
    card = published["content"]
    data = _json_body()
    route = [str(x) for x in data.get("route", [])]
    option_id = str(data.get("option_id", "")).strip()
    try:
        # 从开头整段重放，保证历史不可被前端篡改
        state = replay(card, route)
        if state["finished"]:
            raise CardError(["已经交卷，不能继续操作"])
        option, _opt_step = find_option(card, option_id)
        if option is None:
            raise CardError([f"卡片中不存在选项 {option_id}"])
        if option_id not in [o["id"] for o in state["step"]["options"]]:
            raise CardError(
                [f"选项 {option_id} 不在当前步骤 {state['step']['id']} 上，不能选择"]
            )
        valid = frozenset(state["valid"])
        missing = [c for c in option["requires"] if c not in valid]
        if missing:
            raise CardError([f"前置检查未通过，不能选择该操作：{'、'.join(missing)}"])
        state = replay(card, route + [option_id])
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    return jsonify({"ok": True, "state": _state_payload(card, state)})


@app.post("/api/replay/<slug>/start")
def api_replay_start(slug: str):
    """草稿复走起点帧。"""
    draft = store.get_draft(slug)
    if draft is None:
        return jsonify({"ok": False, "errors": ["草稿不存在"]}), 404
    state = replay(draft["content"], [])
    return jsonify({"ok": True, "state": _state_payload(draft["content"], state)})


@app.post("/api/replay/<slug>/choose")
def api_replay_choose(slug: str):
    """草稿复走：同样服务端重放，但允许在未发卡上操作。"""
    draft = store.get_draft(slug)
    if draft is None:
        return jsonify({"ok": False, "errors": ["草稿不存在"]}), 404
    card = draft["content"]
    data = _json_body()
    route = [str(x) for x in data.get("route", [])]
    option_id = str(data.get("option_id", "")).strip()
    try:
        state = replay(card, route)
        if state["finished"]:
            raise CardError(["路线已到交卷终局"])
        option, _opt_step = find_option(card, option_id)
        if option is None:
            raise CardError([f"卡片中不存在选项 {option_id}"])
        if option_id not in [o["id"] for o in state["step"]["options"]]:
            raise CardError(
                [f"选项 {option_id} 不在当前步骤 {state['step']['id']} 上，不能选择"]
            )
        valid = frozenset(state["valid"])
        missing = [c for c in option["requires"] if c not in valid]
        if missing:
            raise CardError([f"前置检查未通过：{'、'.join(missing)}"])
        state = replay(card, route + [option_id])
    except CardError as exc:
        return jsonify({"ok": False, "errors": exc.errors}), 400
    return jsonify({"ok": True, "state": _state_payload(card, state)})


def _state_payload(card: dict, state: dict) -> dict:
    valid = frozenset(state["valid"])
    step = state["step"]
    options = []
    if step:
        for op in step["options"]:
            opts, _st = find_option(card, op["id"])
            options.append(
                {
                    "id": op["id"],
                    "label": op["label"],
                    "submit": op["submit"],
                    "requires": op["requires"],
                    "records": op["records"],
                    "invalidates": op["invalidates"],
                    "available": opts is not None and all(c in valid for c in opts["requires"]),
                    "missing": [c for c in op["requires"] if c not in valid],
                }
            )
    checks = [
        {
            "id": c["id"],
            "label": c["label"],
            "required": c["required"],
            "valid": c["id"] in valid,
        }
        for c in card["checks"]
    ]
    required = {c["id"] for c in card["checks"] if c["required"]}
    submitted_ok = state["finished"] and required <= valid
    submitted_bad = state["finished"] and not required <= valid
    return {
        "finished": state["finished"],
        "step": step,
        "options": options,
        "checks": checks,
        "valid": state["valid"],
        "events": state["events"],
        "required_missing": sorted(required - valid) if state["finished"] else [],
        "submitted_ok": submitted_ok,
        "submitted_bad": submitted_bad,
    }


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


@app.context_processor
def inject_helpers():
    from .engine import describe_route

    return {
        "describe": lambda card, route: describe_route(card, route),
        "sample_card": SAMPLE_CARD,
    }


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
