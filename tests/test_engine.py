"""核查引擎单元测试：结构校验、漏检、死路、前置锁定、作废、复走。"""

import copy

import pytest

from app.engine import (
    CardError,
    apply_option,
    describe_route,
    option_available,
    replay,
    validate_card,
    verify,
)
from app.sample import SAMPLE_CARD


def make_card():
    return copy.deepcopy(SAMPLE_CARD)


# --------------------------------------------------------------------------- #
def test_sample_card_has_leak_but_also_pass_route():
    r = verify(make_card())
    assert r["ok"] is False
    assert len(r["leaks"]) == 1
    leak = r["leaks"][0]
    assert leak["route"] == ["o1b"]
    assert set(leak["missing"]) == {"c1", "c2", "c3", "c4", "c5"}
    # 同时存在一条合格交卷路线，因此不算 no_pass
    assert r["no_pass"] is None
    assert r["passing_route"] == ["o1a", "o2a", "o3a", "o4a", "o5a"]
    # 路线可以逐步复走
    lines = describe_route(make_card(), leak["route"])
    assert lines[-1]["option_id"] == "o1b"


def test_fix_leak_makes_card_pass():
    card = make_card()
    s1 = next(s for s in card["steps"] if s["id"] == "s1")
    # 删掉直接交卷的漏检分支
    s1["options"] = [op for op in s1["options"] if op["id"] != "o1b"]
    r = verify(card)
    assert r["ok"] is True
    assert r["leaks"] == []
    assert r["no_pass"] is None


def test_submit_requires_gate_blocks_leak():
    card = make_card()
    s1 = next(s for s in card["steps"] if s["id"] == "s1")
    bad = next(op for op in s1["options"] if op["id"] == "o1b")
    # 给漏检交卷加上全部必检前置 => 学生端不可直接点
    bad["requires"] = ["c1", "c2", "c3", "c4", "c5"]
    r = verify(card)
    assert r["ok"] is True
    # 该选项在 s1 永远不可用（这些检查在 s1 不可能有效）
    assert not option_available(bad, frozenset())


def test_no_pass_when_all_submits_missing_required():
    card = make_card()
    # 唯一合格路线上的灰卡步骤改成不可能记下 c4
    s4 = next(s for s in card["steps"] if s["id"] == "s4")
    next(op for op in s4["options"] if op["id"] == "o4a")["records"] = []
    r = verify(card)
    assert r["ok"] is False
    assert r["no_pass"] is not None
    assert r["no_pass"]["kind"] == "no_pass"
    # 给出的路线本身可以复走
    replay(card, r["no_pass"]["route"])


def test_dead_end_no_pass():
    card = {
        "title": "死路卡",
        "description": "",
        "checks": [{"id": "c1", "label": "必检", "required": True}],
        "start": "s1",
        "steps": [
            {"id": "s1", "title": "起点", "body": "", "options": [
                {"id": "o1", "label": "去 s2", "goto": "s2", "requires": [],
                 "records": [], "invalidates": [], "submit": False}
            ]},
            {"id": "s2", "title": "断头", "body": "", "options": [
                {"id": "o2", "label": "需要 c1 才能交卷", "goto": None,
                 "requires": ["c1"], "records": [], "invalidates": [], "submit": True}
            ]},
        ],
    }
    r = verify(card)
    assert r["ok"] is False
    assert r["no_pass"]["terminal"] == "dead_end"
    assert r["no_pass"]["route"] == ["o1"]


def test_requires_blocks_option_in_replay():
    card = make_card()
    # 选项前置：o2a 需要 c1，o4a 需要 c3
    s2 = next(s for s in card["steps"] if s["id"] == "s2")
    op = next(o for o in s2["options"] if o["id"] == "o2a")
    assert option_available(op, frozenset()) is False
    assert option_available(op, frozenset(["c1"])) is True
    # o1a 已记下 c1，因此 o2a 可走通
    ok_state = replay(card, ["o1a", "o2a"])
    assert "c2" in ok_state["valid"]
    # 没拿到 c3 就点 o4a（灰卡校准），必须被拒
    with pytest.raises(CardError):
        replay(card, ["o1a", "o2a", "o4a"])


def test_invalidation_revokes_checks():
    card = make_card()
    # o1a 在 s1 记下 c1/c8；o2c 在 s2 换回旧机身并作废新机身检查
    state = replay(card, ["o1a", "o2c"])
    assert "c1" not in state["valid"]
    assert "c8" not in state["valid"]
    assert state["step"]["id"] == "s1"
    # 作废后再重新登记：o1a -> o2a 到 s3
    state2 = replay(card, ["o1a", "o2c", "o1a", "o2a"])
    assert "c1" in state2["valid"]
    assert "c2" in state2["valid"]
    assert state2["step"]["id"] == "s3"


def test_apply_option_record_then_invalidate_order():
    op = {"records": ["c1"], "invalidates": ["c1"], "requires": []}
    # 同项先记后废 => 最终作废
    assert apply_option(op, frozenset()) == frozenset()
    op2 = {"records": ["c2"], "invalidates": ["c1"], "requires": []}
    assert apply_option(op2, frozenset(["c1"])) == frozenset(["c2"])


def test_validate_limits_and_references():
    card = make_card()
    card["checks"] = [
        {"id": f"c{i}", "label": f"检查{i}", "required": i == 1}
        for i in range(13)
    ]
    with pytest.raises(CardError) as ei:
        validate_card(card)
    assert any("最多 12 项" in e for e in ei.value.errors)

    card = make_card()
    # 31 个标识唯一的步骤 => 超过 30 步上限
    card["steps"] = [
        {
            "id": f"s{i}",
            "title": f"步骤{i}",
            "body": "",
            "options": [
                {"id": f"o{i}a", "label": "交卷", "goto": None,
                 "requires": [], "records": ["c1"],
                 "invalidates": [], "submit": True}
            ],
        }
        for i in range(31)
    ]
    with pytest.raises(CardError) as ei:
        validate_card(card)
    assert any("最多 30 步" in e for e in ei.value.errors)

    # 恰好 30 步可以通过
    card["steps"] = card["steps"][:30]
    card["start"] = "s0"
    validate_card(card)


def test_validate_bad_references():
    card = make_card()
    card["steps"][0]["options"][0]["goto"] = "s999"
    with pytest.raises(CardError) as ei:
        validate_card(card)
    assert any("去向步骤不存在" in e for e in ei.value.errors)

    card = make_card()
    card["steps"][0]["options"][0]["requires"] = ["cxxx"]
    with pytest.raises(CardError) as ei:
        validate_card(card)
    assert any("不存在的检查" in e for e in ei.value.errors)


def test_validate_required_check_must_exist():
    card = make_card()
    for c in card["checks"]:
        c["required"] = False
    with pytest.raises(CardError) as ei:
        validate_card(card)
    assert any("必须有效" in e for e in ei.value.errors)


def test_replay_submit_is_terminal():
    state = replay(make_card(), ["o1b"])
    assert state["finished"] is True
    assert state["step"] is None


def test_state_cap_truncation_is_safe(monkeypatch):
    import app.engine as eng
    monkeypatch.setattr(eng, "STATE_CAP", 5)
    r = verify(make_card())  # 样卡实际状态 20 个，超过 5 即截断
    assert r["stats"]["truncated"] is True
    assert r["ok"] is False  # 截断视为核查不完整，不许发卡


def test_state_space_covers_cycles():
    # 样卡有环（s2->s1, s4->s3, s5->s4），BFS 必须能终止且覆盖多状态
    r = verify(make_card())
    assert r["stats"]["states"] >= 15
    # 环上反复作废/重记会产生不同检查集合的状态
    state = replay(make_card(), ["o1a", "o2c", "o1a", "o2a"])
    assert state["step"]["id"] == "s3"
    assert set(state["valid"]) >= {"c1", "c2"}
