"""实训卡核查引擎。

卡片数据结构（JSON 可序列化的 dict）::

    {
      "title": str,
      "description": str,
      "checks": [{"id": "c1", "label": str, "required": bool}, ...],
      "start": "s1",
      "steps": [
        {"id": "s1", "title": str, "body": str,
         "options": [
           {"id": "o1", "label": str,
            "goto": "s2" | None,          # submit=True 时可为 None
            "requires": ["c1"],            # 选择前必须全部有效
            "records": ["c2"],             # 选择后记为有效
            "invalidates": ["c3"],         # 选择后作废
            "submit": bool}                # 交卷选项
         ]}
      ]
    }

核查思路：以 (当前步骤, 有效检查集合) 为状态做广度优先遍历，
覆盖从起点出发所有实际可走到的情况：
  * 走到交卷选项时，若指定的必检项未全部有效 => 漏检交卷；
  * 全程走不到一次合格交卷 => 已走不到合格交卷；
  两类问题都给出一条可在网页复走的选项序列（route）。
"""

from __future__ import annotations

from collections import deque
from typing import Any

MAX_STEPS = 30
MAX_CHECKS = 12
# 12 项检查 => 理论状态上限 30 * 2^12 = 122880，留出余量。
STATE_CAP = 200_000


class CardError(ValueError):
    """卡片结构校验失败，errors 为字段级中文说明列表。"""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("；".join(errors))


# --------------------------------------------------------------------------- #
# 结构校验
# --------------------------------------------------------------------------- #
def _as_list(obj: Any, name: str, errors: list[str]) -> list:
    if not isinstance(obj, list):
        errors.append(f"{name}必须是数组")
        return []
    return obj


def validate_card(data: Any) -> dict:
    """校验并归一化老师编辑的卡片；失败抛 CardError。"""
    errors: list[str] = []
    if not isinstance(data, dict):
        raise CardError(["卡片必须是 JSON 对象"])

    title = str(data.get("title", "")).strip()
    if not title:
        errors.append("卡片标题不能为空")
    description = str(data.get("description", "")).strip()

    raw_checks = _as_list(data.get("checks"), "检查项", errors)
    if len(raw_checks) > MAX_CHECKS:
        errors.append(f"检查项最多 {MAX_CHECKS} 项，当前 {len(raw_checks)} 项")

    checks: list[dict] = []
    check_ids: set[str] = set()
    required_count = 0
    for i, ch in enumerate(raw_checks):
        where = f"检查项 {i + 1}"
        if not isinstance(ch, dict):
            errors.append(f"{where}格式错误")
            continue
        cid = str(ch.get("id", "")).strip()
        label = str(ch.get("label", "")).strip()
        if not cid:
            errors.append(f"{where}缺少标识")
        elif cid in check_ids:
            errors.append(f"检查项标识重复：{cid}")
        else:
            check_ids.add(cid)
        if not label:
            errors.append(f"{where}（{cid or '?'}）名称不能为空")
        required = bool(ch.get("required"))
        if required:
            required_count += 1
        checks.append({"id": cid, "label": label, "required": required})
    if not checks:
        errors.append("至少需要 1 项检查")
    if required_count == 0:
        errors.append("请至少指定 1 项交卷时必须有效的检查")

    raw_steps = _as_list(data.get("steps"), "步骤", errors)
    if len(raw_steps) > MAX_STEPS:
        errors.append(f"步骤最多 {MAX_STEPS} 步，当前 {len(raw_steps)} 步")

    steps: list[dict] = []
    step_ids: set[str] = set()
    option_ids: set[str] = set()
    for i, st in enumerate(raw_steps):
        where = f"步骤 {i + 1}"
        if not isinstance(st, dict):
            errors.append(f"{where}格式错误")
            continue
        sid = str(st.get("id", "")).strip()
        stitle = str(st.get("title", "")).strip()
        if not sid:
            errors.append(f"{where}缺少标识")
        elif sid in step_ids:
            errors.append(f"步骤标识重复：{sid}")
        else:
            step_ids.add(sid)
        if not stitle:
            errors.append(f"{where}（{sid or '?'}）标题不能为空")

        opts: list[dict] = []
        raw_opts = _as_list(st.get("options"), f"{where}的选项", errors)
        for j, op in enumerate(raw_opts):
            owhere = f"{where}的选项 {j + 1}"
            if not isinstance(op, dict):
                errors.append(f"{owhere}格式错误")
                continue
            oid = str(op.get("id", "")).strip()
            olabel = str(op.get("label", "")).strip()
            if not oid:
                errors.append(f"{owhere}缺少标识")
            elif oid in option_ids:
                errors.append(f"选项标识重复：{oid}")
            else:
                option_ids.add(oid)
            if not olabel:
                errors.append(f"{owhere}（{oid or '?'}）文案不能为空")
            submit = bool(op.get("submit"))
            raw_goto = op.get("goto")
            goto = str(raw_goto).strip() if raw_goto is not None else ""
            if not submit and not goto:
                errors.append(f"{owhere}（{oid or '?'}）未交卷且未填写去向步骤")
            if goto and goto not in step_ids:
                # step_ids 此刻可能还没收集全，下面再统一复查一次
                pass
            opts.append(
                {
                    "id": oid,
                    "label": olabel,
                    "goto": goto or None,
                    "requires": [str(x).strip() for x in op.get("requires", []) if str(x).strip()],
                    "records": [str(x).strip() for x in op.get("records", []) if str(x).strip()],
                    "invalidates": [str(x).strip() for x in op.get("invalidates", []) if str(x).strip()],
                    "submit": submit,
                }
            )
        steps.append({"id": sid, "title": stitle,
                      "body": str(st.get("body", "")).strip(), "options": opts})

    start = str(data.get("start", "")).strip()
    if not start:
        errors.append("未指定起始步骤")
    elif start not in step_ids:
        errors.append(f"起始步骤不存在：{start}")

    # 收集完毕后做跨实体引用复查
    for st in steps:
        for op in st["options"]:
            for field in ("requires", "records", "invalidates"):
                for ref in op[field]:
                    if ref not in check_ids:
                        errors.append(
                            f"步骤 {st['id']} 选项 {op['id']} 的{field}引用了不存在的检查：{ref}"
                        )
            if not op["submit"] and op["goto"] not in step_ids:
                errors.append(
                    f"步骤 {st['id']} 选项 {op['id']} 的去向步骤不存在：{op['goto']}"
                )
            if op["submit"] and op["goto"]:
                # 交卷即终局，忽略 goto 但提示老师，避免误解
                errors.append(
                    f"步骤 {st['id']} 选项 {op['id']} 是交卷选项，不应再填写去向"
                )
    if errors:
        raise CardError(errors)

    return {
        "title": title,
        "description": description,
        "checks": checks,
        "start": start,
        "steps": steps,
    }


# --------------------------------------------------------------------------- #
# 运行时：选项可用性 / 状态推进 / 历史回放
# --------------------------------------------------------------------------- #
def option_available(option: dict, valid: frozenset[str]) -> bool:
    """选项的前置检查是否全部有效。"""
    return all(c in valid for c in option["requires"])


def apply_option(option: dict, valid: frozenset[str]) -> frozenset[str]:
    """先记下新检查、再作废旧检查（同项先记后废 => 最终作废）。"""
    return frozenset((set(valid) | set(option["records"])) - set(option["invalidates"]))


def find_step(card: dict, step_id: str) -> dict | None:
    return next((s for s in card["steps"] if s["id"] == step_id), None)


def find_option(card: dict, option_id: str) -> tuple[dict | None, dict | None]:
    for st in card["steps"]:
        for op in st["options"]:
            if op["id"] == option_id:
                return op, st
    return None, None


def replay(card: dict, option_ids: list[str]) -> dict:
    """按选项序列从起点复走，返回当前步骤、有效检查、事件轨迹。

    供学生端推进和核查报告的网页复走共用，保证两条路逻辑一致。
    """
    step = find_step(card, card["start"])
    valid: frozenset[str] = frozenset()
    events: list[dict] = []
    if step is None:
        raise CardError([f"起始步骤不存在：{card['start']}"])

    for seq, oid in enumerate(option_ids, 1):
        option = next((o for o in step["options"] if o["id"] == oid), None)
        if option is None:
            raise CardError([f"步骤 {step['id']} 上不存在选项 {oid}"])
        missing = [c for c in option["requires"] if c not in valid]
        if missing:
            raise CardError(
                [f"选项 {oid} 的前置检查未通过：{'、'.join(missing)}"]
            )
        before = set(valid)
        valid = apply_option(option, valid)
        events.append(
            {
                "seq": seq,
                "step_id": step["id"],
                "step_title": step["title"],
                "option_id": option["id"],
                "option_label": option["label"],
                "recorded": [c for c in option["records"] if c not in before],
                "invalidated": [c for c in option["invalidates"] if c in before],
                "submit": option["submit"],
            }
        )
        if option["submit"]:
            step = None  # 交卷为终局
            break
        step = find_step(card, option["goto"])
        if step is None:
            raise CardError([f"选项 {oid} 的去向步骤不存在：{option['goto']}"])

    return {
        "step": step,  # None 表示已交卷终局
        "valid": sorted(valid),
        "events": events,
        "finished": step is None,
    }


# --------------------------------------------------------------------------- #
# 核查：全量状态空间 BFS
# --------------------------------------------------------------------------- #
def _route_to_option_ids(path: list[tuple[str, str | None]]) -> list[str]:
    return [oid for _sid, oid in path if oid is not None]


def verify(card: dict) -> dict:
    """从开头核查所有能走到的情况。

    返回::

        ok: 能否发卡
        stats: 状态数/步骤数/检查数
        leaks: 漏检交卷问题（含复走路线、缺失检查）
        no_pass: 走不到合格交卷时的说明与复走路线
        unreachable_steps: 走不到的步骤（提示）
        passing_route: 一条合格交卷路线（ok 时必有）
    """
    card = validate_card(card)
    required = frozenset(c["id"] for c in card["checks"] if c["required"])
    steps_by_id = {s["id"]: s for s in card["steps"]}

    # state -> 一条到达它的路径 [(step_id, option_id or None), ...]
    seen: dict[tuple[str, frozenset[str]], list[tuple[str, str | None]]] = {}
    start_state = (card["start"], frozenset())
    seen[start_state] = [(card["start"], None)]
    queue: deque[tuple[str, frozenset[str]]] = deque([start_state])

    leaks: list[dict] = []
    passing_route: list[str] | None = None
    truncated = False

    while queue:
        if len(seen) > STATE_CAP:
            truncated = True
            break
        sid, valid = queue.popleft()
        path = seen[(sid, valid)]
        step = steps_by_id[sid]

        for op in step["options"]:
            if not option_available(op, valid):
                continue  # 前置检查未通过，学生端该选项不可点
            new_valid = apply_option(op, valid)
            route = _route_to_option_ids(path + [(sid, op["id"])])
            if op["submit"]:
                missing = sorted(required - set(new_valid))
                if missing:
                    leaks.append(
                        {
                            "kind": "leak",
                            "route": route,
                            "endpoint_step": sid,
                            "option_id": op["id"],
                            "option_label": op["label"],
                            "missing": missing,
                        }
                    )
                elif passing_route is None:
                    passing_route = route
                continue
            nxt = (op["goto"], new_valid)
            if nxt not in seen:
                # 路径保留本步选择的选项，再压入下一状态所在步骤
                seen[nxt] = path + [(sid, op["id"]), (op["goto"], None)]
                queue.append(nxt)

    # 哪些步骤在任意可达状态中出现过
    reached_steps = {sid for sid, _v in seen}
    unreachable_steps = [
        {"id": s["id"], "title": s["title"]}
        for s in card["steps"]
        if s["id"] not in reached_steps
    ]

    no_pass = None
    if passing_route is None:
        # 优先给一条能走到漏检交卷的路线（学生在此交卷会被拦）；
        # 否则给一条走到断头状态（选项全被前置锁住）的最长路线。
        if leaks:
            first = leaks[0]
            no_pass = {
                "kind": "no_pass",
                "route": first["route"],
                "reason": "所有可达交卷都缺少必检项，没有任何路线能合格交卷",
                "terminal": "submit_blocked",
            }
        else:
            dead_path, dead_sid = _longest_terminal_path(card, seen)
            no_pass = {
                "kind": "no_pass",
                "route": _route_to_option_ids(dead_path),
                "reason": f"走到步骤 {dead_sid} 后所有选项的前置检查都未通过，且无法交卷",
                "terminal": "dead_end",
            }

    check_labels = {c["id"]: c["label"] for c in card["checks"]}
    for leak in leaks:
        leak["missing_labels"] = [
            f"{cid}（{check_labels[cid]}）" if cid in check_labels else cid
            for cid in leak["missing"]
        ]

    issues = len(leaks) + (1 if no_pass else 0)
    return {
        "ok": not leaks and no_pass is None and not truncated,
        "stats": {
            "states": len(seen),
            "steps": len(card["steps"]),
            "checks": len(card["checks"]),
            "required": len(required),
            "truncated": truncated,
        },
        "leaks": leaks,
        "no_pass": no_pass,
        "unreachable_steps": unreachable_steps,
        "passing_route": passing_route,
        "issues": issues,
    }


def _longest_terminal_path(card: dict, seen: dict) -> tuple[list, str]:
    """在已可达状态里找路径最长的断头状态（没有任何可用选项）。"""
    steps_by_id = {s["id"]: s for s in card["steps"]}
    best_path: list = []
    best_sid = card["start"]
    for (sid, valid), path in seen.items():
        step = steps_by_id[sid]
        if any(option_available(op, valid) for op in step["options"]):
            continue
        if len(path) > len(best_path):
            best_path, best_sid = path, sid
    if not best_path:  # 起点本身就是断头
        best_path = [(card["start"], None)]
        best_sid = card["start"]
    return best_path, best_sid


def describe_route(card: dict, option_ids: list[str]) -> list[dict]:
    """把选项序列翻译成给网页/老师看的逐步说明。"""
    result = replay(card, option_ids)
    lines = []
    for ev in result["events"]:
        note = []
        if ev["recorded"]:
            note.append("记下 " + "、".join(ev["recorded"]))
        if ev["invalidated"]:
            note.append("作废 " + "、".join(ev["invalidated"]))
        if ev["submit"]:
            note.append("交卷")
        lines.append(
            {
                "seq": ev["seq"],
                "step_id": ev["step_id"],
                "step_title": ev["step_title"],
                "option_id": ev["option_id"],
                "option_label": ev["option_label"],
                "note": "；".join(note),
            }
        )
    return lines
