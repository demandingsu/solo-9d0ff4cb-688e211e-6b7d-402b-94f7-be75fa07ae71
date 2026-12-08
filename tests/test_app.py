"""Flask 端到端测试：草稿→核查→发卡→学生操作→返工再发卡。"""

import copy
import os
import tempfile

import pytest


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("CARD_DB_PATH", os.path.join(tmp, "test.db"))
    # 延迟导入，确保 Store 使用临时库路径
    import importlib

    import app.app as appmod
    importlib.reload(appmod)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client(), appmod


def fixed_card():
    """删掉样卡里的漏检分支，得到一张能通过核查的卡。"""
    from app.sample import SAMPLE_CARD

    card = copy.deepcopy(SAMPLE_CARD)
    s1 = next(s for s in card["steps"] if s["id"] == "s1")
    s1["options"] = [op for op in s1["options"] if op["id"] != "o1b"]
    return card


def test_pages_render(client):
    c, _ = client
    assert c.get("/").status_code == 200
    assert c.get("/healthz").status_code == 200
    # 样卡以草稿种子存在，学生页 404
    assert c.get("/run/camera-white-balance").status_code == 404
    assert c.get("/teacher/camera-white-balance").status_code == 200


def test_verify_reports_leak_and_blocks_publish(client):
    c, _appmod = client
    slug = "camera-white-balance"
    # 样卡草稿自带漏检分支
    r = c.post(f"/api/cards/{slug}/verify")
    data = r.get_json()
    assert data["ok"] is False
    assert data["leaks"][0]["route"] == ["o1b"]
    assert data["leaks"][0]["route_detail"]["replay_url"].startswith("/replay/")
    # 发卡必须被拒
    r = c.post(f"/api/cards/{slug}/publish")
    assert r.status_code == 422
    assert r.get_json()["ok"] is False
    # 学生页仍未发布
    assert c.get(f"/run/{slug}").status_code == 404


def test_full_publish_and_student_run(client):
    c, _appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    assert c.post(f"/api/cards/{slug}/draft", json={"card": good}).status_code == 200
    r = c.post(f"/api/cards/{slug}/verify")
    assert r.get_json()["ok"] is True
    r = c.post(f"/api/cards/{slug}/publish")
    pub = r.get_json()
    assert pub["ok"] is True and pub["version"] == 1

    # 学生页可用
    assert c.get(f"/run/{slug}").status_code == 200

    # 起点帧
    state = c.post(f"/api/run/{slug}/start").get_json()["state"]
    assert state["step"]["id"] == "s1"
    assert len(state["options"]) == 1  # o1b 已删

    # 走合格路线
    route = []
    for oid in ["o1a", "o2a", "o3a", "o4a", "o5a"]:
        r = c.post(f"/api/run/{slug}/choose", json={"route": route, "option_id": oid})
        assert r.status_code == 200, r.get_json()
        route.append(oid)
    final = r.get_json()["state"]
    assert final["finished"] is True
    assert final["submitted_ok"] is True
    assert final["submitted_bad"] is False

    # 前置锁：s2 的 o2a 需要 c1；篡改路线（跳过 o1a）必须被拒
    r = c.post(f"/api/run/{slug}/choose", json={"route": [], "option_id": "o2a"})
    assert r.status_code == 400
    assert "不在当前步骤" in r.get_json()["errors"][0]

    # 真正的前置不满足：构造一张在当前步骤可选、但缺前置的卡
    gate_card = {
        "title": "前置锁卡",
        "description": "",
        "checks": [{"id": "c1", "label": "必检", "required": True}],
        "start": "s1",
        "steps": [
            {"id": "s1", "title": "起点", "body": "", "options": [
                {"id": "og", "label": "没拿 c1 就交卷", "goto": None,
                 "requires": ["c1"], "records": [], "invalidates": [],
                 "submit": True},
                {"id": "ok1", "label": "拿到 c1", "goto": "s1",
                 "requires": [], "records": ["c1"], "invalidates": [],
                 "submit": False},
            ]}
        ],
    }
    r = c.post("/api/cards/gate-card/draft", json={"card": gate_card})
    # 该 slug 不存在 => 404，先建卡
    if r.status_code == 404:
        r = c.post("/api/cards", json={"slug": "gate-card", "card": gate_card})
        assert r.status_code == 200
    r = c.post("/api/cards/gate-card/publish")
    assert r.status_code == 200
    r = c.post("/api/run/gate-card/choose",
               json={"route": [], "option_id": "og"})
    assert r.status_code == 400
    assert "前置检查未通过" in r.get_json()["errors"][0]
    # 拿到 c1 后即可交卷
    r = c.post("/api/run/gate-card/choose",
               json={"route": ["ok1"], "option_id": "og"})
    assert r.status_code == 200
    assert r.get_json()["state"]["submitted_ok"] is True


def test_student_cannot_tamper_history(client):
    c, _ = client
    slug = "camera-white-balance"
    c.post(f"/api/cards/{slug}/draft", json={"card": fixed_card()})
    c.post(f"/api/cards/{slug}/publish")
    # 伪造一条不存在的路线
    r = c.post(f"/api/run/{slug}/choose",
               json={"route": ["o999"], "option_id": "o1a"})
    assert r.status_code == 400


def test_rework_keeps_old_card_live(client):
    """返工：发卡后修改草稿，核查失败被退回，学生页原卡照常；修好后发 v2。"""
    c, appmod = client
    slug = "camera-white-balance"
    c.post(f"/api/cards/{slug}/draft", json={"card": fixed_card()})
    c.post(f"/api/cards/{slug}/publish")

    # 老师改稿：把漏检分支加回来
    broken = fixed_card()
    s1 = next(s for s in broken["steps"] if s["id"] == "s1")
    s1["options"].append({
        "id": "o1b", "label": "跳过白平衡直接交卷", "goto": None,
        "requires": [], "records": [], "invalidates": [], "submit": True,
    })
    r = c.post(f"/api/cards/{slug}/draft", json={"card": broken})
    assert r.status_code == 200
    r = c.post(f"/api/cards/{slug}/publish")
    assert r.status_code == 422  # 核查失败，退回

    # 学生页原卡（v1，没有 o1b）照常可用
    state = c.post(f"/api/run/{slug}/start").get_json()["state"]
    assert all(op["id"] != "o1b" for op in state["options"])

    # 老师修好重新发卡 v2
    r = c.post(f"/api/cards/{slug}/draft", json={"card": fixed_card()})
    assert r.status_code == 200
    r = c.post(f"/api/cards/{slug}/publish")
    assert r.get_json()["version"] == 2

    cards = appmod.store.list_cards()
    item = next(x for x in cards if x["slug"] == slug)
    assert item["published_versions"] == 1  # 只有一行 published（旧版已 superseded）
    assert item["draft"] is None
    assert item["published"]["version"] == 2


def test_replay_api_on_draft(client):
    c, _ = client
    slug = "camera-white-balance"
    # 复走漏检路线 o1b
    r = c.post(f"/api/replay/{slug}/start")
    assert r.status_code == 200
    r = c.post(f"/api/replay/{slug}/choose",
               json={"route": [], "option_id": "o1b"})
    state = r.get_json()["state"]
    assert state["finished"] is True
    assert state["submitted_bad"] is True
    assert set(state["required_missing"]) == {"c1", "c2", "c3", "c4", "c5"}


def test_draft_validation_errors(client):
    c, _ = client
    slug = "camera-white-balance"
    bad = fixed_card()
    bad["title"] = "  "
    r = c.post(f"/api/cards/{slug}/draft", json={"card": bad})
    assert r.status_code == 400
    assert any("标题" in e for e in r.get_json()["errors"])

    bad = fixed_card()
    bad["steps"][0]["options"][0]["goto"] = "nope"
    r = c.post(f"/api/cards/{slug}/draft", json={"card": bad})
    assert r.status_code == 400


def test_create_and_superfluous_goto_rejected(client):
    c, _ = client
    body = {
        "slug": "new-card",
        "card": {
            "title": "新卡",
            "description": "",
            "checks": [{"id": "c1", "label": "必检", "required": True}],
            "start": "s1",
            "steps": [
                {"id": "s1", "title": "起点", "body": "", "options": [
                    {"id": "o1", "label": "交卷", "goto": "s1",
                     "requires": [], "records": ["c1"],
                     "invalidates": [], "submit": True}
                ]}
            ],
        },
    }
    r = c.post("/api/cards", json=body)
    assert r.status_code == 400
    assert any("不应再填写去向" in e for e in r.get_json()["errors"])


def test_replay_page_renders_with_route(client):
    c, _ = client
    r = c.get("/replay/camera-white-balance?route=o1b")
    assert r.status_code == 200
    assert b"o1b" in r.data
