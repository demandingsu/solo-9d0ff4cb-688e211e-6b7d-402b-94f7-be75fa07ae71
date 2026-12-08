# 摄影实训卡系统（Flask + SQLite）

摄影课换机白平衡核查实训：老师在网页上编排"实训卡"（步骤、检查项、选项去向、
前置检查、记下/作废检查、交卷必检项），系统从开头遍历**所有能走到的情况**做核查，
发现"能漏检交卷"或"已走不到合格交卷"时给出一条**可在网页复走的路线**。
新稿只有核查通过才能发到学生页；退回修改期间学生继续使用上一张已发的卡。

## 功能与规则对应

| 需求 | 实现 |
| --- | --- |
| 最多 30 步、12 项检查 | 编辑器按钮到上限自动禁用；后端 `validate_card` 硬校验 |
| 每个选项填去向、须先通过的检查、记下/作废的检查 | 选项表单：`goto` / `requires` / `records` / `invalidates` |
| 老师指定交卷时必须有效的检查 | 检查项上的"交卷必检"勾选，至少 1 项否则拒绝保存 |
| 从开头核查所有能走到的情况 | `engine.verify`：以 (步骤, 有效检查集合) 为状态做 BFS，12 项检查理论上限 30×2¹²=122880 态，设 20 万状态保护上限 |
| 漏检交卷 / 走不到合格交卷 | 报告 `leaks`（含缺失必检项）与 `no_pass`（漏检交卷点或断头状态），均附路线与复走链接 |
| 可在网页复走的路线 | `/replay/<slug>?route=o1,o2`，服务端逐选项重放，逐步渲染检查项变化 |
| 学生按卡点选操作 | `/run/<slug>`，前置不满足的选项禁用；每次选择服务端从开头整段重放，前端无法篡改历史 |
| 新稿通过核查才可发卡 | 发卡接口内部强制重新 `verify`，`ok=False` 返回 422 并退回 |
| 退回时原卡照常使用 | 草稿与已发卡分表行存储；发卡才把旧 published 置 `superseded` |
| SQLite 保存已发的卡 | `cards` 表：draft / published / superseded 三态，版本号递增 |
| Docker Compose 启动 | `docker compose up --build`，数据落在命名卷 `card-data` 的 `/data/cards.db` |

## 目录结构

```
app/
  engine.py     # 结构校验、状态推进 replay、全量核查 verify、路线说明
  storage.py    # SQLite：草稿/已发/历史版本
  sample.py     # 换机白平衡样卡（含一个故意的漏检分支用于演示）
  app.py        # Flask 路由与 API
  templates/    # index / editor / runner / not_published
  static/       # style.css、editor.js、runner.js
tests/          # pytest：引擎 13 例 + 网页端到端 10 例
Dockerfile、docker-compose.yml、requirements.txt
```

## 启动方式

### Docker Compose（推荐）

```bash
docker compose up --build
# 打开 http://localhost:8000
```

数据库在容器卷 `card-data`（容器内 `/data/cards.db`），重启不丢卡。

### 本地直接运行

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
CARD_DB_PATH=./cards.db .venv/bin/python -m flask --app app.app run --port 8000
```

首次启动自动写入"换机白平衡核查实训卡"草稿（不自动发卡）。

## 使用流程

1. 首页进入样卡的**老师编辑页**，点「保存并核查」：
   样卡故意保留 `s1 → o1b（跳过白平衡直接交卷）` 的漏检分支，
   核查报告会标出缺失的 5 项必检，并给出复走链接。
2. 删掉该选项（或给它加必检前置）后再次核查，通过后点「发卡到学生页」。
3. 学生从首页「学生进入」，按卡点选：前置未满足的选项置灰，
   交卷时服务端核对必检项；合格显示交卷成功，否则显示被拦下及缺失项。
4. 老师返工改稿：保存的是草稿；若核查失败被退回，学生页仍是上一版已发卡；
   修好重新发卡后版本号 +1，旧版标记 `superseded` 留痕。

## 测试

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest tests/ -q
```

覆盖：漏检发现与复走、死路检测、前置锁定、作废重记、环上 BFS 终止、
30 步/12 项上限、引用完整性、发卡门禁、退回不影响学生页、前端历史防篡改。

## 已知余项

- 没有账号体系，老师页与学生页靠 URL 区分；上线需要加登录鉴权与 CSRF 保护。
- 容器用 Flask 内置服务器，符合实训规模；高并发应换 gunicorn/uwsgi。
- 核查报告保留最近一次（存于草稿行），更早的报告不做长期归档。
