import json
import logging
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

from . import analysis, github, source, store
from .store import Problem, db, now

lock = threading.Lock()
logger = logging.getLogger("desk")


def message(exc):
    if isinstance(exc, Problem):
        return str(exc)
    # Avoid logging raw URLs, media and provider payloads.
    logger.error("Task error: %s", type(exc).__name__)
    return "处理异常（" + type(exc).__name__ + "），可重试"


def resolve(clue, config):
    if clue["slug"]:
        info = github.project(clue["slug"], config)
        if info:
            store.save_project(clue, info)
            return
    options = github.candidates(clue["name"], config)
    with db() as c:
        c.execute(
            "UPDATE clues SET state='review',options=? WHERE id=?",
            (json.dumps(options), clue["id"]),
        )


def enrich(config):
    with db() as c:
        clues = store.records(c.execute("SELECT * FROM clues WHERE state='lookup'"))
    errors = []
    for clue in clues:
        try:
            resolve(clue, config)
        except Exception as exc:  # noqa: BLE001 - isolate failures at task boundaries
            errors.append(message(exc))
    return errors


def sync_collection_times(config, history_batch=30):
    """Catch up from the latest known cursor, then resume a bounded history scan."""
    with db() as c:
        checkpoints = dict(
            c.execute("SELECT key,value FROM meta WHERE key LIKE 'dates_%'")
        )
    head = int(checkpoints.get("dates_head", 0))
    tail = int(checkpoints.get("dates_tail", 0))
    complete = checkpoints.get("dates_complete") == "1"

    def save(key, value):
        with db() as c:
            c.execute(
                "INSERT OR REPLACE INTO meta VALUES(?,?)", ("dates_" + key, str(value))
            )

    if head:
        latest = None
        with closing(source.read_pages(config, single=True)) as pages:
            for batch, cursor, more in pages:
                store.index_items(batch)
                if latest is None and cursor:
                    latest = cursor
                if not more or cursor <= head:
                    break
        if latest:
            save("head", latest)
    if complete and head:
        return

    target = store.yesterday()
    with closing(source.read_pages(config, single=True, after=tail)) as pages:
        older = 0
        for batch, cursor, more in pages:
            store.index_items(batch)
            if not head and cursor:
                save("head", cursor)
                head = cursor
            if cursor:
                save("tail", cursor)
            if not more:
                if head:
                    save("complete", 1)
                break
            if (
                not batch
                or not batch[0]["collected"]
                or batch[0]["collected"][:10] < target
            ):
                older += 1
                if older >= history_batch:
                    break


def collect_index(run_id, config, pending):
    seen = set()
    with closing(source.collection_pages(config)) as pages:
        for batch in pages:
            store.index_items(batch)
            with db() as c:
                for item in batch:
                    seen.add(item["id"])
                    row = c.execute(
                        "SELECT state,collected FROM items WHERE id=?", (item["id"],)
                    ).fetchone()
                    if row["state"] != "done":
                        item["collected"] = row["collected"]
                        pending[item["id"]] = item
                c.execute(
                    "UPDATE runs SET indexed=?,message='正在读取收藏列表' WHERE id=?",
                    (len(seen), run_id),
                )
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO meta VALUES('last_index',?)", (now().isoformat(),)
        )


def process_item(config, item):
    try:
        with tempfile.TemporaryDirectory(dir=store.TEMP, prefix="task-") as work:
            result = analysis.analyze(config, item, Path(work))
            store.save_analysis(item["id"], result)
    except Exception as exc:  # noqa: BLE001 - isolate failures at task boundaries
        problem = message(exc)
        with db() as c:
            c.execute(
                "UPDATE items SET state='error',error=? WHERE id=?",
                (problem, item["id"]),
            )
        return problem


def sync(run_id, config):
    pending = {}
    errors = []
    deferred = 0
    if config["time_field"] == store.CURSOR_TIME:
        try:
            sync_collection_times(config)
        except Exception as exc:  # noqa: BLE001 - keep the ordinary index available
            errors.append(message(exc))
    try:
        collect_index(run_id, config, pending)
    except Exception as exc:  # noqa: BLE001 - isolate failures at task boundaries
        errors.append(message(exc))
    with db() as c:
        indexed = c.execute(
            "SELECT indexed FROM runs WHERE id=?", (run_id,)
        ).fetchone()[0]
    incomplete = bool(errors)
    if config["api_key"] and config["model"]:
        target = store.yesterday()

        def priority(item):
            collected = item["collected"] or ""
            return collected.startswith(target), collected

        ordered = sorted(pending.values(), key=priority, reverse=True)
        yesterday_count = sum(priority(item)[0] for item in ordered)
        # Backfill a small batch so a first sync cannot analyze an entire
        # account's media at once. All verified yesterday items take priority.
        limit = yesterday_count + 10
        deferred = max(0, len(ordered) - limit)
        ordered = ordered[:limit]
        for n, item in enumerate(ordered, 1):
            with db() as c:
                c.execute(
                    "UPDATE runs SET message=? WHERE id=?",
                    (f"正在分析第 {n} / {len(ordered)} 条收藏", run_id),
                )
            failure = process_item(config, item)
            if failure:
                errors.append(failure)
        errors.extend(enrich(config))
    elif pending:
        errors.append("已建立索引，配置 AI 后可继续分析")
    if incomplete and not indexed:
        return "error", errors[0]
    detail = f"已读取 {indexed} 条收藏"
    if deferred:
        detail += f" · 另有 {deferred} 条排队，下次同步继续"
    if errors:
        return "partial", detail + f" · {len(errors)} 项待处理 · {errors[0]}"
    return "done", detail


def lookup(run_id, config):
    errors = enrich(config)
    return ("partial", errors[0]) if errors else ("done", "项目线索查询完成")


def execute(run_id, config, action):
    try:
        try:
            state, detail = action(run_id, config)
        except Exception as exc:  # noqa: BLE001 - isolate failures at task boundaries
            state, detail = "error", message(exc)
        with db() as c:
            c.execute(
                "UPDATE runs SET state=?,message=?,ended=? WHERE id=?",
                (state, detail, now().isoformat(timespec="seconds"), run_id),
            )
    finally:
        lock.release()


def start(scheduled=False, projects_only=False):
    if not lock.acquire(blocking=False):
        raise Problem("已有任务运行中")
    try:
        config = store.settings()
        if projects_only and not (config["api_key"] and config["model"]):
            raise Problem("请先配置 AI 模型")
        if not projects_only and not config["cookie"]:
            raise Problem("请先到设置页配置抖音 Cookie")
        with db() as c:
            label = "正在查询 GitHub" if projects_only else "准备读取收藏"
            run_id = c.execute(
                "INSERT INTO runs(started,state,message) VALUES(?,'running',?)",
                (now().isoformat(timespec="seconds"), label),
            ).lastrowid
            if scheduled:
                c.execute(
                    "INSERT OR REPLACE INTO meta VALUES('scheduled',?)",
                    (now().date().isoformat(),),
                )
        action = lookup if projects_only else sync
        threading.Thread(
            target=execute, args=(run_id, config, action), daemon=True
        ).start()
    except Exception:
        lock.release()
        raise


def scheduler():
    while True:
        try:
            cfg = store.settings()
            moment = now()
            with db() as c:
                last = c.execute(
                    "SELECT value FROM meta WHERE key='scheduled'"
                ).fetchone()
            if (
                cfg["cookie"]
                and moment.strftime("%H:%M") >= cfg["daily"]
                and (not last or last[0] != moment.date().isoformat())
            ):
                start(scheduled=True)
        except Problem:
            pass
        except Exception as exc:  # noqa: BLE001 - isolate failures at task boundaries
            message(exc)
        time.sleep(30)
