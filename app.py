import fcntl
import os
import re
import secrets
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from desk import analysis, github, source, store, worker
from desk.store import Problem, db

app = Flask(__name__)
app.secret_key = secrets.token_bytes(32)
app.config.update(
    MAX_CONTENT_LENGTH=128 * 1024,
    SESSION_COOKIE_SAMESITE="Strict",
    TRUSTED_HOSTS=["127.0.0.1", "localhost"],
)
TAGS = {
    "github": "有 GitHub 项目",
    "none": "未提及 GitHub",
    "review": "项目待确认",
    "working": "待分析",
}


@app.context_processor
def context():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return {
        "csrf": session["csrf"],
        "tags": TAGS,
        "categories": store.CATEGORIES,
        "yesterday": store.yesterday(),
    }


@app.before_request
def protect():
    if request.method == "POST" and (
        not session.get("csrf")
        or not secrets.compare_digest(request.form.get("csrf", ""), session["csrf"])
    ):
        abort(403)


@app.errorhandler(Problem)
def problem(exc):
    if request.path.startswith("/test/"):
        return jsonify(message=str(exc)), 400
    flash(str(exc), "error")
    return redirect(
        url_for(
            "home"
            if request.path == "/sync"
            else "settings"
            if request.path == "/settings"
            else "home"
        )
    )


def status():
    with db() as c:
        run = c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        index = c.execute("SELECT value FROM meta WHERE key='last_index'").fetchone()
        unknown = c.execute(
            "SELECT COUNT(*) FROM items WHERE collected IS NULL"
        ).fetchone()[0]
    return {
        "run": dict(run) if run else None,
        "indexed": index[0] if index else None,
        "unknown": unknown,
    }


@app.get("/")
def home():
    day = request.args.get("day") or store.yesterday()
    if day not in ("all", "unknown") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        abort(400)
    category, tag = request.args.get("category", ""), request.args.get("tag", "")
    rows = store.collection_view(day, category, tag)
    return render_template(
        "home.html",
        page="home",
        rows=rows,
        day=day,
        category=category,
        tag=tag,
        **status(),
    )


@app.get("/projects")
def projects():
    cat, opened = request.args.get("category", ""), request.args.get("opened", "")
    with db() as c:
        cats = [
            r[0]
            for r in c.execute(
                "SELECT DISTINCT category FROM projects ORDER BY category"
            )
        ]
    return render_template(
        "projects.html",
        page="projects",
        rows=store.library(cat, opened),
        cat=cat,
        cats=cats,
        opened=opened,
    )


@app.post("/projects/retry")
def retry_projects():
    worker.start(projects_only=True)
    return redirect(url_for("home", day="all", tag="review"))


@app.post("/projects/refresh/<owner>/<repo>")
def refresh_project(owner, repo):
    slug = analysis.safe_slug(owner + "/" + repo)
    with db() as c:
        if (
            not slug
            or not c.execute("SELECT 1 FROM projects WHERE slug=?", (slug,)).fetchone()
        ):
            abort(404)
    try:
        info = github.get("/repos/" + slug, store.settings())
        if not info:
            raise Problem("仓库当前不可访问，保留上次指标")
        with db() as c:
            c.execute(
                "UPDATE projects SET stars=?,forks=?,updated=? WHERE slug=?",
                (
                    info["stargazers_count"],
                    info["forks_count"],
                    store.now().isoformat(timespec="seconds"),
                    slug,
                ),
            )
        flash("已更新仓库指标")
    except Problem as exc:
        flash(str(exc), "error")
    return redirect(url_for("projects"))


@app.post("/open/<owner>/<repo>")
def open_repo(owner, repo):
    slug = analysis.safe_slug(owner + "/" + repo)
    with db() as c:
        if (
            not slug
            or not c.execute(
                "UPDATE projects SET opened=1 WHERE slug=?", (slug,)
            ).rowcount
        ):
            abort(404)
    return redirect("https://github.com/" + slug, 303)


@app.post("/confirm/<int:key>")
def confirm(key):
    slug = analysis.safe_slug(request.form.get("slug"))
    if not slug:
        raise Problem("请输入或选择有效的 GitHub 仓库")
    with db() as c:
        row = c.execute("SELECT * FROM clues WHERE id=?", (key,)).fetchone()
    if not row:
        abort(404)
    info = github.project(slug, store.settings())
    if not info:
        raise Problem("指定仓库无法访问，请核对地址")
    store.save_project(row, info)
    flash("已关联项目 " + info["slug"])
    return redirect(url_for("home", day="all"))


@app.post("/sync")
def sync():
    worker.start()
    flash("已启动同步")
    return redirect(url_for("home", day=request.form.get("day") or store.yesterday()))


@app.get("/status")
def run_status():
    return jsonify(status())


@app.route("/settings", methods=["GET", "POST"])
def settings():
    cfg = store.settings()
    if request.method == "POST":
        updates = {k: request.form.get(k, cfg[k]).strip() for k in store.DEFAULTS}
        for k in store.SECRETS:
            if request.form.get("clear_" + k):
                updates[k] = ""
            elif not updates[k]:
                updates[k] = cfg[k]
        if (
            cfg["api_key"]
            and not request.form.get("api_key")
            and (cfg["provider"], cfg["base_url"])
            != (updates["provider"], updates["base_url"])
            and updates["api_key"]
        ):
            raise Problem("切换模型服务时请填写新服务的密钥，或勾选清除旧密钥")
        if updates["provider"] not in ("openai", "anthropic") or updates[
            "asr_mode"
        ] not in ("cli", "service"):
            raise Problem("服务类型无效")
        if updates["time_field"] not in (
            "",
            store.CURSOR_TIME,
            *store.TIME_FIELDS,
        ) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", updates["daily"]):
            raise Problem("收藏时间字段或定时时间无效")
        base = urlsplit(updates["base_url"])
        if updates["base_url"] and (
            not base.hostname
            or (
                base.scheme != "https"
                and not (
                    base.scheme == "http"
                    and base.hostname in ("localhost", "127.0.0.1", "::1")
                )
            )
        ):
            raise Problem("模型网关需要 HTTPS 或本机 HTTP 地址")
        changed_field = updates["time_field"] != cfg["time_field"]
        if changed_field and not worker.lock.acquire(blocking=False):
            raise Problem("同步正在运行，完成后可修改收藏时间字段")
        try:
            with db() as c:
                c.executemany(
                    "INSERT OR REPLACE INTO settings VALUES(?,?)", updates.items()
                )
                if changed_field:
                    c.execute("UPDATE items SET collected=NULL")
                    c.execute("DELETE FROM meta WHERE key LIKE 'dates_%'")
        finally:
            if changed_field:
                worker.lock.release()
        flash("设置已保存")
        return redirect(url_for("settings"))
    visible = {k: v for k, v in cfg.items() if k not in store.SECRETS}
    return render_template(
        "settings.html",
        page="settings",
        cfg=visible,
        saved={k: bool(cfg[k]) for k in store.SECRETS},
        fields=store.TIME_FIELDS,
    )


@app.post("/test/<kind>")
def test(kind):
    config = store.settings()
    if kind == "ai":
        msg = analysis.vision_probe(config)
    elif kind == "source":
        sample = []
        with closing(source.read_pages(config, single=True)) as pages:
            for batch, _, _ in pages:
                sample.extend(batch)
                if len(sample) >= 3:
                    break
        evidence = []
        for x in sample[:3]:
            parts = [
                f"{'逐条分页时间' if k == store.CURSOR_TIME else k} = {v}"
                for k, v in x["times"].items()
            ]
            evidence.append(
                x["url"] + "　" + ("，".join(parts) or "此作品的收藏时间待确认")
            )
        msg = (
            f"已读取 {len(sample[:3])} 条样本（北京时间）。"
            + "\n"
            + "\n".join(evidence)
        )
    elif kind == "asr":
        with tempfile.TemporaryDirectory(prefix="task-", dir=store.TEMP) as path:
            wav = Path(path) / "test.wav"
            aiff = Path(path) / "test.aiff"
            analysis.command(
                ["say", "-o", str(aiff), "Hello, this is a speech recognition test."]
            )
            analysis.command(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-i",
                    str(aiff),
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    str(wav),
                ]
            )
            text = analysis.transcribe(config, wav)
            if not text.strip():
                raise Problem("测试音频未识别到文字")
        msg = "本地转写结果：" + text[:250]
    elif kind == "github":
        info = github.get("/repos/git/git", config)
        if not info:
            raise Problem("未读到测试仓库")
        msg = "GitHub 已连接 · " + info["full_name"]
    else:
        abort(404)
    return jsonify(message=msg)


def main():
    os.umask(0o077)
    store.setup()
    process_lock = (store.ROOT / "service.lock").open("a")
    try:
        fcntl.flock(process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("工作台已在运行")
    with db() as c:
        c.execute(
            "INSERT OR IGNORE INTO meta VALUES('session_key',?)",
            (secrets.token_hex(32),),
        )
        app.secret_key = c.execute(
            "SELECT value FROM meta WHERE key='session_key'"
        ).fetchone()[0]
    store.recover()
    threading.Thread(target=worker.scheduler, daemon=True).start()
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("DESK_PORT", "8732")),
        threaded=True,
        use_reloader=False,
    )


if __name__ == "__main__":
    main()
