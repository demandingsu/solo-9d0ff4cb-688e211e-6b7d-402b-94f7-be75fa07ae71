"""Flask 端到端测试：草稿→核查→发卡→学生操作→返工再发卡。"""

import copy
import os
import tempfile

import pytest


@pytest.fixture()
def client(monkeypatch):
    # 每个测试独立 DB 文件，避免同进程用例之间的卡片/版本状态串扰
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)
    os.unlink(db_path)
    monkeypatch.setenv("CARD_DB_PATH", db_path)
    # 延迟导入，确保 Store 使用临时库路径
    import importlib

    import app.app as appmod
    importlib.reload(appmod)
    appmod.app.config["TESTING"] = True
    yield appmod.app.test_client(), appmod
    try:
        os.unlink(db_path)
    except OSError:
        pass


def fixed_card():
    """删掉样卡里的漏检分支，得到一张能通过核查的卡。"""
    from app.sample import SAMPLE_CARD

    card = copy.deepcopy(SAMPLE_CARD)
    s1 = next(s for s in card["steps"] if s["id"] == "s1")
    s1["options"] = [op for op in s1["options"] if op["id"] != "o1b"]
    return card


def save_and_get_revision(c, appmod, slug, card):
    r = c.post(f"/api/cards/{slug}/draft", json={"card": card})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["revision"]


def verify_payload(card, revision):
    return {"card": card, "base_revision": revision}


def test_pages_render(client):
    c, _ = client
    assert c.get("/").status_code == 200
    assert c.get("/healthz").status_code == 200
    # 样卡以草稿种子存在，学生页 404
    assert c.get("/run/camera-white-balance").status_code == 404
    assert c.get("/teacher/camera-white-balance").status_code == 200


def test_verify_reports_leak_and_blocks_publish(client):
    c, appmod = client
    slug = "camera-white-balance"
    from app.sample import SAMPLE_CARD

    revision = save_and_get_revision(c, appmod, slug, copy.deepcopy(SAMPLE_CARD))
    # 样卡草稿自带漏检分支
    r = c.post(f"/api/cards/{slug}/verify",
               json=verify_payload(copy.deepcopy(SAMPLE_CARD), revision))
    data = r.get_json()
    assert data["ok"] is False
    assert data["leaks"][0]["route"] == ["o1b"]
    assert data["leaks"][0]["route_detail"]["replay_url"].startswith("/replay/")
    # 发卡必须被拒
    r = c.post(f"/api/cards/{slug}/publish",
               json=verify_payload(copy.deepcopy(SAMPLE_CARD), revision))
    assert r.status_code == 422
    assert r.get_json()["ok"] is False
    # 学生页仍未发布
    assert c.get(f"/run/{slug}").status_code == 404


def test_full_publish_and_student_run(client):
    c, appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    revision = save_and_get_revision(c, appmod, slug, good)
    r = c.post(f"/api/cards/{slug}/verify", json=verify_payload(good, revision))
    assert r.get_json()["ok"] is True
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, revision))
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
    # 该 slug 不存在 => 404，先建卡再保存，拿到修订号
    if r.status_code == 404:
        assert c.post("/api/cards", json={"slug": "gate-card", "card": gate_card}).status_code == 200
    gate_rev = c.post("/api/cards/gate-card/draft",
                      json={"card": gate_card}).get_json()["revision"]
    r = c.post("/api/cards/gate-card/publish",
               json=verify_payload(gate_card, gate_rev))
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
    c, appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    rev = save_and_get_revision(c, appmod, slug, good)
    c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev))
    # 伪造一条不存在的路线
    r = c.post(f"/api/run/{slug}/choose",
               json={"route": ["o999"], "option_id": "o1a"})
    assert r.status_code == 400


def test_rework_keeps_old_card_live(client):
    """返工：发卡后修改草稿，核查失败被退回，学生页原卡照常；修好后发 v2。"""
    c, appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    rev = save_and_get_revision(c, appmod, slug, good)
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev))
    assert r.status_code == 200

    # 老师改稿：把漏检分支加回来
    broken = fixed_card()
    s1 = next(s for s in broken["steps"] if s["id"] == "s1")
    s1["options"].append({
        "id": "o1b", "label": "跳过白平衡直接交卷", "goto": None,
        "requires": [], "records": [], "invalidates": [], "submit": True,
    })
    rev_broken = save_and_get_revision(c, appmod, slug, broken)
    r = c.post(f"/api/cards/{slug}/publish",
               json=verify_payload(broken, rev_broken))
    assert r.status_code == 422  # 核查失败，退回

    # 学生页原卡（v1，没有 o1b）照常可用
    state = c.post(f"/api/run/{slug}/start").get_json()["state"]
    assert all(op["id"] != "o1b" for op in state["options"])

    # 老师修好重新发卡 v2
    rev_fixed = save_and_get_revision(c, appmod, slug, fixed_card())
    r = c.post(f"/api/cards/{slug}/publish",
               json=verify_payload(fixed_card(), rev_fixed))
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


# --------------------------------------------------------------------------- #
# 并发修订号（乐观锁）回归：两老师页交错保存 / 核查 / 发卡
# --------------------------------------------------------------------------- #
def test_save_bumps_revision_and_clears_report(client):
    c, appmod = client
    slug = "camera-white-balance"
    from app.sample import SAMPLE_CARD

    r1 = c.post(f"/api/cards/{slug}/draft", json={"card": copy.deepcopy(SAMPLE_CARD)})
    rev1 = r1.get_json()["revision"]
    # 核查通过/失败都会挂报告（样卡是失败报告）
    c.post(f"/api/cards/{slug}/verify",
           json=verify_payload(copy.deepcopy(SAMPLE_CARD), rev1))
    assert appmod.store.get_draft(slug)["report"] is not None
    # 再次保存：修订号前进，报告被清
    r2 = c.post(f"/api/cards/{slug}/draft", json={"card": copy.deepcopy(SAMPLE_CARD)})
    rev2 = r2.get_json()["revision"]
    assert rev2 > rev1
    assert appmod.store.get_draft(slug)["report"] is None
    assert appmod.store.get_draft(slug)["revision"] == rev2


def test_verify_requires_submission_fields(client):
    c, appmod = client
    slug = "camera-white-balance"
    r = c.post(f"/api/cards/{slug}/verify", json={})
    assert r.status_code == 400
    assert "base_revision" in r.get_json()["errors"][1]
    r = c.post(f"/api/cards/{slug}/publish", json={"card": fixed_card()})
    assert r.status_code == 400


def test_stale_verify_does_not_attach_old_report(client):
    """页面 A 核查期间，页面 B 存了新稿：A 的旧报告不得挂到 B 的新稿。"""
    c, appmod = client
    slug = "camera-white-balance"

    # A 保存修订 1（样卡：含漏检分支，核查必失败）
    from app.sample import SAMPLE_CARD

    rev_a = save_and_get_revision(c, appmod, slug, copy.deepcopy(SAMPLE_CARD))

    # B 保存修订 2（修好的卡，核查能通过）
    good = fixed_card()
    rev_b = save_and_get_revision(c, appmod, slug, good)
    assert rev_b > rev_a

    # A 用旧修订号回写核查结果 => 409
    r = c.post(f"/api/cards/{slug}/verify",
               json=verify_payload(copy.deepcopy(SAMPLE_CARD), rev_a))
    assert r.status_code == 409
    assert r.get_json()["stale"] is True

    # B 的新稿原样保留，且没有挂上 A 的旧报告
    draft = appmod.store.get_draft(slug)
    assert draft["revision"] == rev_b
    assert draft["content"] == good
    assert draft["report"] is None
    # 未发卡，学生页仍 404
    assert c.get(f"/run/{slug}").status_code == 404

    # B 用自己的修订号核查可以正常通过
    r = c.post(f"/api/cards/{slug}/verify", json=verify_payload(good, rev_b))
    assert r.status_code == 200
    assert r.get_json()["ok"] is True
    assert appmod.store.get_draft(slug)["report"]["ok"] is True


def test_stale_publish_keeps_new_draft_and_published_card(client):
    """旧页面的发卡请求不得发出旧稿：新草稿与已发卡都保留。"""
    c, appmod = client
    slug = "camera-white-balance"

    # 先发一张合格卡 v1（学生页在用）
    good = fixed_card()
    rev1 = save_and_get_revision(c, appmod, slug, good)
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev1))
    assert r.status_code == 200
    assert appmod.store.get_published(slug)["version"] == 1

    # 页面 A 打开后保存，拿到修订 2 的草稿
    rev_a = save_and_get_revision(c, appmod, slug, good)
    # 页面 B 又保存了修订 3（改个标题区分内容）
    newer = fixed_card()
    newer["title"] = "B 页面刚存的新稿"
    rev_b = save_and_get_revision(c, appmod, slug, newer)
    assert rev_b > rev_a

    # A 拿着修订 2 请求发卡（即使核查通过）=> 409
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev_a))
    assert r.status_code == 409
    assert r.get_json()["stale"] is True

    # B 的新草稿仍在；学生页还是原来的 v1，没有被旧请求替换
    draft = appmod.store.get_draft(slug)
    assert draft["revision"] == rev_b
    assert draft["content"]["title"] == "B 页面刚存的新稿"
    published = appmod.store.get_published(slug)
    assert published["version"] == 1
    state = c.post(f"/api/run/{slug}/start").get_json()["state"]
    assert state["step"]["id"] == "s1"

    # B 用自己的修订号发卡成功 => v2，内容是 B 的稿
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(newer, rev_b))
    assert r.status_code == 200
    assert r.get_json()["version"] == 2
    assert appmod.store.get_published(slug)["content"]["title"] == "B 页面刚存的新稿"
    assert appmod.store.get_draft(slug) is None


def test_verify_only_checks_submitted_content_not_latest_draft(client):
    """核查必须针对本次提交：提交旧稿不会因为库里有新稿而换成核查新稿。"""
    c, appmod = client
    slug = "camera-white-balance"
    from app.sample import SAMPLE_CARD

    # 页面 A 先存样卡（含漏检分支），拿到旧修订号
    rev_sample = save_and_get_revision(c, appmod, slug, copy.deepcopy(SAMPLE_CARD))
    # 页面 B 随后存合格卡，成为库里的最新草稿（修订号更大）
    good = fixed_card()
    rev_good = save_and_get_revision(c, appmod, slug, good)
    assert rev_good > rev_sample
    # A 仍提交样卡内容 + 旧修订号：核查的是样卡（必失败），且写回被 409 挡住
    r = c.post(f"/api/cards/{slug}/verify",
               json=verify_payload(copy.deepcopy(SAMPLE_CARD), rev_sample))
    assert r.status_code == 409
    # 库里草稿仍是 B 的合格卡，内容与报告均未被 A 改动
    draft = appmod.store.get_draft(slug)
    assert draft["content"] == good
    assert draft["report"] is None


def test_concurrent_save_during_verify_never_blocks(client):
    """核查在 Python 内计算、不持库写锁：另一页面可同时保存，学生照常推进。"""
    import threading

    c, appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    rev = save_and_get_revision(c, appmod, slug, good)
    c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev))

    # 发卡后再造一个待核查草稿
    rev = save_and_get_revision(c, appmod, slug, good)
    errors: list = []

    def verify_old():
        r = c.post(f"/api/cards/{slug}/verify",
                   json=verify_payload(good, rev))
        # 并发下 200 或 409 都合法，绝不能 5xx
        if r.status_code not in (200, 409):
            errors.append(f"verify status={r.status_code} body={r.get_json()}")

    t = threading.Thread(target=verify_old)
    t.start()
    # 主线程并发保存新稿与学生端推进
    newer = fixed_card()
    newer["title"] = "并发保存的新稿"
    r_save = c.post(f"/api/cards/{slug}/draft", json={"card": newer})
    r_student = c.post(f"/api/run/{slug}/start")
    t.join()
    assert not errors
    assert r_save.status_code == 200
    assert r_student.status_code == 200  # 已发卡学生页全程可用
    assert appmod.store.get_draft(slug)["content"]["title"] == "并发保存的新稿"
    # 已发卡未被并发动作替换
    assert appmod.store.get_published(slug)["version"] == 1
    assert appmod.store.get_published(slug)["content"]["title"] != "并发保存的新稿"


def test_revision_monotonic_across_publish_and_redraft(client):
    """修订号同 slug 跨发卡/再建草稿单调递增、不复用，杜绝旧令牌复活。"""
    c, appmod = client
    slug = "camera-white-balance"
    good = fixed_card()
    rev1 = save_and_get_revision(c, appmod, slug, good)
    c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev1))
    # 发卡后再返工存草稿
    rev2 = save_and_get_revision(c, appmod, slug, good)
    assert rev2 > rev1
    # 旧修订号的发卡请求必须失败
    r = c.post(f"/api/cards/{slug}/publish", json=verify_payload(good, rev1))
    assert r.status_code == 409
    assert appmod.store.get_draft(slug) is not None
