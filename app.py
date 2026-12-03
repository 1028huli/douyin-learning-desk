import fcntl
import os
import re
import secrets
import tempfile
import threading
from contextlib import closing
from datetime import date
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
douyin_login_lock = threading.Lock()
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
    if request.path == "/settings/douyin/connect" or request.path.startswith("/test/") or (
        request.path == "/settings" and "group" in request.form
    ):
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


def filter_date(value):
    if value:
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
        abort(400)
    return ""


@app.get("/")
def home():
    start = filter_date(request.args.get("start", ""))
    end = filter_date(request.args.get("end", ""))
    time_filter = request.args.get("time", "")
    legacy_day = request.args.get("day", "")
    if not (start or end or time_filter) and legacy_day and legacy_day != "all":
        if legacy_day == "unknown":
            time_filter = "unknown"
        else:
            start = end = filter_date(legacy_day)
    if time_filter == "unknown":
        start = end = ""
    elif start and end and start > end:
        start, end = end, start
    filters = dict(start=start, end=end, time=time_filter,
                   category=request.args.get("category", ""),
                   tag=request.args.get("tag", ""),
                   q=request.args.get("q", "").strip()[:200])
    size = 20
    result = store.collection_page(
        start=start, end=end, unknown=time_filter == "unknown",
        category=filters["category"], tag=filters["tag"], keyword=filters["q"],
        page=request.args.get("p", default=1, type=int), size=size,
    )
    return render_template(
        "home.html", page="home", filters=filters, result=result, size=size,
        today=store.now().date().isoformat(),
        filter_args={key: value for key, value in filters.items() if value},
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
    params = {key: request.args[key] for key in ("start", "end", "time", "category", "tag", "q", "p")
              if request.args.get(key)}
    if request.form.get("day") and not params:
        params["day"] = request.form["day"]
    return redirect(url_for("home", **params))


@app.get("/status")
def run_status():
    return jsonify(status())


def validate_model_base(value):
    try:
        base = urlsplit(value)
        valid = (
            base.hostname
            and not base.username and not base.password
            and not base.query and not base.fragment
            and (base.scheme == "https"
                 or (base.scheme == "http" and base.hostname in ("localhost", "127.0.0.1", "::1")))
        )
    except ValueError:
        valid = False
    if value and not valid:
        raise Problem("模型网关需要 HTTPS 或本机 HTTP 地址")


SETTING_GROUPS = {
    "source": ("cookie",),
    "model": ("provider", "model", "api_key", "base_url"),
    "asr": ("asr_mode", "asr_model", "asr_url", "asr_service_model"),
    "github": ("github_token",),
}


def save_settings(keys, form):
    changed_field = False
    try:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            cfg = store.settings(c)
            updates = {key: form.get(key, cfg[key]).strip() for key in keys}
            for key in store.SECRETS:
                if key in updates:
                    if form.get("clear_" + key):
                        updates[key] = ""
                    elif not updates[key]:
                        updates[key] = cfg[key]
            merged = {**cfg, **updates}
            if (
                merged["provider"] != "codex_cli"
                and cfg["api_key"]
                and not form.get("api_key", "").strip()
                and (cfg["provider"], cfg["base_url"])
                != (merged["provider"], merged["base_url"])
                and merged["api_key"]
            ):
                raise Problem("切换模型服务时请填写新服务的密钥，或勾选清除旧密钥")
            if merged["provider"] not in ("openai", "anthropic", "codex_cli") or merged[
                "asr_mode"
            ] not in ("cli", "service"):
                raise Problem("服务类型无效")
            if merged["time_field"] not in (
                "",
                store.CURSOR_TIME,
                *store.TIME_FIELDS,
            ) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", merged["daily"]):
                raise Problem("收藏时间字段或定时时间无效")
            validate_model_base(merged["base_url"])
            if merged["time_field"] != cfg["time_field"]:
                if not worker.lock.acquire(blocking=False):
                    raise Problem("同步正在运行，完成后可修改收藏时间字段")
                changed_field = True
            c.executemany(
                "INSERT OR REPLACE INTO settings VALUES(?,?)", updates.items()
            )
            if changed_field:
                c.execute("UPDATE items SET collected=NULL")
                c.execute("DELETE FROM meta WHERE key LIKE 'dates_%'")
            return {key: bool(merged[key]) for key in store.SECRETS if key in updates}
    finally:
        if changed_field:
            worker.lock.release()


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        if "group" in request.form:
            keys = SETTING_GROUPS.get(request.form["group"])
            if keys is None:
                raise Problem("无效的设置分组")
            return jsonify(message="设置已保存", saved=save_settings(keys, request.form))
        save_settings(store.DEFAULTS, request.form)
        flash("设置已保存")
        return redirect(url_for("settings"))
    cfg = store.settings()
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
    if kind == "models":
        provider = request.form.get("provider", config["provider"]).strip()
        base_url = request.form.get("base_url", config["base_url"]).strip()
        if provider == "codex_cli":
            models = analysis.list_codex_models()
            return jsonify(models=models, message=(
                f"读取到 {len(models)} 个支持图片的 Codex 模型"
                if models else "未返回支持图片的模型，可留空使用默认模型"
            ))
        if provider not in ("openai", "anthropic"):
            raise Problem("请选择 API 服务商")
        validate_model_base(base_url)
        api_key = request.form.get("api_key", "").strip()
        if not api_key and not request.form.get("clear_api_key"):
            if (provider, base_url) == (config["provider"], config["base_url"]):
                api_key = config["api_key"]
            elif config["api_key"]:
                raise Problem("服务商或接口地址已修改，请填写该接口的 API Key")
        models = analysis.list_models(
            {"provider": provider, "base_url": base_url, "api_key": api_key}
        )
        return jsonify(models=models, message=(
            f"读取到 {len(models)} 个模型，请选择支持图片输入的模型"
            if models else "接口没有返回模型，可手动填写模型 ID"
        ))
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


@app.post("/settings/douyin/connect")
def connect_douyin():
    if not douyin_login_lock.acquire(blocking=False):
        raise Problem("已有抖音登录窗口，请在该窗口完成验证")
    try:
        config = store.settings()
        cookie = source.connect_douyin()
        with closing(source.read_pages({**config, "cookie": cookie})) as pages:
            next(pages)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if store.settings(c)["cookie"] != config["cookie"]:
                raise Problem("登录期间抖音 Cookie 已修改，请重新连接")
            c.execute("INSERT OR REPLACE INTO settings VALUES('cookie', ?)", (cookie,))
        return jsonify(message="抖音已连接，收藏读取成功")
    finally:
        douyin_login_lock.release()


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
