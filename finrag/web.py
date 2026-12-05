from io import BytesIO
import json
from secrets import compare_digest, token_urlsafe
import pymupdf
import requests
from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_file, url_for
from .chat import chat
from .dividends import is_dividend_notice
from .library import query_library, records
from .news import news_digest
from .news_stream import NewsStream
from .provider import resolve_provider, save_deepseek_key
from .notebook import list_runs, load_run, save_run
from .search import MODEL, MODES
from .store import connection, documents, ingest

app=Flask(__name__)
app.config["PLATFORM_NAME"] = "杀猪台"
app.config["MAX_CONTENT_LENGTH"]=64*1024*1024
app.json.ensure_ascii=False
NEWS_STREAM = NewsStream()
DEEPSEEK_FORM_TOKEN = token_urlsafe(32)


MODE_LABELS = {"bm25":"关键词检索", "vector":"语义检索", "hybrid":"混合检索", "rerank":"混合检索与重排"}
STATUS_LABELS = {"calculated":"年度同比", "disclosed":"原表文字披露", "evidence":"原文证据", "answered":"模型草稿",
                 "quarter_disclosed":"季度原表数据", "quarter_unavailable":"季度原表未披露",
                 "dividend_disclosed":"分红实施公告",
                 "management_evidence":"公司披露原文",
                 "chat_answered":"通用对话",
                 "insufficient":"证据不足", "invalid_model_output":"模型输出格式异常"}
app.jinja_env.globals.update(mode_labels=MODE_LABELS, status_labels=STATUS_LABELS)


def view(screen="ask", **state):
    if screen == "ask":
        try:
            provider = resolve_provider()
            state["home_deepseek"] = provider.kind == "deepseek" and bool(provider.api_key)
        except ValueError:
            state["home_deepseek"] = False
    docs = sorted(documents(), key=lambda d: (d.get("published") or "", d["title"]), reverse=True)
    samples = {}
    for d in docs:
        if d.get("company") and d.get("year"):
            samples.setdefault(d.get("type"), d)
            if is_dividend_notice(d):
                samples.setdefault("分红实施公告", d)
    return render_template("index.html", docs=docs, modes=MODES, screen=screen, samples=samples,
                           companies=len({d["company"] for d in docs if d.get("company")}),
                           dense=(MODEL/"model_quantized.onnx").exists(), **state)


@app.get("/")
def home():
    return view()


@app.get("/library")
def library_view():
    return view("library")


@app.get("/news")
def news_view():
    return view("news", live=NEWS_STREAM.snapshot(limit=30))


@app.get("/api/news/live")
def news_live():
    cursor = request.args.get("after")
    try:
        if cursor is not None and (len(cursor) > 18 or not cursor.isascii() or not cursor.isdecimal()):
            raise ValueError
        limit = int(request.args.get("limit", "30"))
        if not 1 <= limit <= 100:
            raise ValueError
        result = NEWS_STREAM.snapshot(after=int(cursor) if cursor is not None else None, limit=limit)
    except ValueError:
        return jsonify(error="新闻游标或每页条数无效。"), 400
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/news/search", methods=["GET", "POST"])
@app.post("/news")
def news_search():
    if request.method == "GET":
        return view("news_search", news=None, topic="", hours=72, generate=False)
    topic = request.form.get("topic", "").strip()
    generate = request.form.get("generate") == "on"
    try:
        hours = int(request.form.get("hours", "72"))
        news = news_digest(topic, hours, generate=generate)
    except ValueError as exc:
        return view("news_search", news=None, topic=topic[:120], hours=72, generate=generate, error=str(exc)), 400
    return view("news_search", news=news, topic=topic, hours=hours, generate=generate)


@app.route("/settings/deepseek", methods=["GET", "POST"])
def deepseek_settings():
    if request.host.split(":", 1)[0] not in {"127.0.0.1", "localhost"}:
        abort(403)
    message = None
    error = None
    status = 200
    if request.method == "POST":
        token = request.form.get("csrf", "")
        if not token.isascii() or not compare_digest(token, DEEPSEEK_FORM_TOKEN):
            abort(403)
        key = request.form.get("key", "").strip()
        if not key.startswith("sk-") or len(key) > 256 or any(c.isspace() for c in key):
            error, status = "请填写 DeepSeek 平台签发的 API 密钥。", 400
        else:
            try:
                check = requests.get("https://api.deepseek.com/models", headers={"Authorization": "Bearer " + key},
                                     timeout=(5, 10), allow_redirects=False)
                if check.status_code == 200 and isinstance(check.json().get("data"), list):
                    save_deepseek_key(key)
                    message = "DeepSeek 密钥已验证并保存在本机。"
                elif check.status_code in {401, 403}:
                    error, status = "DeepSeek 未接受该密钥。请核对 API 平台中的密钥状态。", 400
                else:
                    error, status = "DeepSeek 暂未返回可验证的模型列表。", 502
            except (requests.RequestException, ValueError, AttributeError, OSError):
                error, status = "暂未能验证或保存密钥。", 502
    try:
        provider = resolve_provider()
    except ValueError:
        provider = None
    response = app.make_response((view("deepseek", provider_ready=provider and provider.kind == "deepseek" and bool(provider.api_key),
                                       provider_model=provider.model if provider else None, csrf=DEEPSEEK_FORM_TOKEN,
                                       message=message, error=error), status))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/import")
def import_view():
    return view("import")


@app.get("/history")
def history():
    return view("history", runs=list_runs())


def find_run(key):
    run = load_run(key)
    if run is None:
        abort(404)
    return run


@app.get("/research/<key>")
def research(key):
    run = find_run(key)
    return view("result", run=run, result=run["result"])


@app.get("/research/<key>/export")
def export_research(key):
    run = find_run(key)
    note = render_template("research.txt", run=run, r=run["result"])
    return Response(note, mimetype="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="research-{key}.txt"'})


@app.post("/upload")
def upload():
    files = [f for f in request.files.getlist("file") if f.filename]
    manual = {k:request.form[k].strip() for k in ("company","year","type","published","title")
              if request.form.get(k,"").strip()}
    messages, errors = [], []
    if not files:
        errors.append("请选择 PDF 文件")
    elif len(files) > 1 and manual:
        errors.append("手工补充信息仅适用于单份文档")
    else:
        for file in files:
            try:
                doc = ingest(file.read(), manual, filename=file.filename)
                messages.append(f"已入库 · {doc['title']} · {doc['pages']} 页")
            except (ValueError, RuntimeError, pymupdf.FileDataError) as exc:
                errors.append(f"{file.filename} · {exc}")
    status = 400 if errors and not messages else 200
    if request.accept_mimetypes.best == "application/json":
        return jsonify(messages=messages, errors=errors), status
    return view("import", message="；".join(messages + errors)), status


@app.post("/ask")
def question():
    q=request.form.get("question","").strip()
    doc=request.form.get("doc") or None
    mode=request.form.get("mode","bm25")
    answer_mode = request.form.get("answer_mode")
    chat_mode = answer_mode == "chat"
    generate = (request.form.get("generate") == "on" if answer_mode is None else answer_mode == "model")
    try:
        if not q or len(q)>2000:
            raise ValueError("问题限 1 至 2000 字")
        if chat_mode:
            result = chat(q)
            run = save_run(q, result, None, "chat", True, [])
        else:
            result = query_library(q, mode, generate, [doc] if doc else None)
            run = save_run(q, result, doc, mode, generate, documents())
        return redirect(url_for("research", key=run["id"]), code=303)
    except (ValueError,requests.RequestException) as e:
        return view(error=str(e), q=q, selected=doc, selected_mode=mode,
                    generate=generate, chat_mode=chat_mode), 400


@app.get("/pdf/<doc>")
def pdf(doc):
    with connection() as db:
        row=db.execute("SELECT pdf FROM documents WHERE id=?",(doc,)).fetchone()
    if row is None:
        abort(404)
    return send_file(BytesIO(row[0]),mimetype="application/pdf",download_name=doc+".pdf")


@app.get("/series/<doc>")
def annual_series(doc):
    from .extract import LABELS
    from .series import panel
    report = next((d for d in documents() if d["id"] == doc), None)
    if report is None:
        abort(404)
    if report["type"] == "季报":
        rows = [r for r in records(doc) if r["evidence_type"] == "table"
                and r["period"] and "月" in r["period"]]
        return view("metrics", report=report, quarter_report=report, quarter_rows=rows, selected=doc)
    return view("metrics", report=report, series=panel(doc,set(LABELS.values())),series_doc=doc)


@app.get("/extract/<doc>/<kind>")
def extract(doc,kind):
    if kind not in ("financial","narrative","rows") or doc not in {d["id"] for d in documents()}:
        abort(404)
    return Response(json.dumps(list(records(doc,kind)),ensure_ascii=False,indent=2),
                    mimetype="application/json",headers={"Content-Disposition":f'attachment; filename="{doc}-{kind}.json"'})

