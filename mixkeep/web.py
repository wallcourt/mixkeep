"""Local web UI, started by running `mixkeep` with no arguments."""

from __future__ import annotations

import io
import socket
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from . import converter, sources, youtube

OUT_ROOT = Path.home() / "Music" / "Mixkeep"  # replaced by serve()

app = Flask(__name__)
jobs: dict[str, converter.Job] = {}
jobs_lock = threading.Lock()


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/jobs")
def create_job():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    try:
        target = sources.parse_url(url)
    except sources.SourceError as e:
        return jsonify(error=str(e)), 400
    bitrate = str(data.get("bitrate") or "192")
    if bitrate not in {"128", "192", "256", "320"}:
        bitrate = "192"

    with jobs_lock:
        # Two runs of the same playlist at once would fight over its files.
        for other in jobs.values():
            if other.state in ("starting", "running") and sources.parse_url(other.url) == target:
                return jsonify(id=other.id, already_running=True), 200
        job = converter.Job(url=url, out_root=OUT_ROOT, bitrate=bitrate,
                            delete_removed=bool(data.get("delete_removed")))
        jobs[job.id] = job
    threading.Thread(target=converter.run, args=(job,), daemon=True).start()
    return jsonify(id=job.id), 201


@app.get("/api/library")
def get_library():
    items = converter.library(OUT_ROOT)
    running = {sources.parse_url(j.url): j.id for j in jobs.values() if j.state in ("starting", "running")}
    for item in items:
        try:
            item["running_job"] = running.get(sources.parse_url(item["url"]))
        except sources.SourceError:
            item["running_job"] = None
    return jsonify(items=items)


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = jobs.get(job_id) or abort(404)
    return jsonify(job.to_dict())


def _job_track(job_id: str, index: int):
    job = jobs.get(job_id) or abort(404)
    if job.state != "finished":
        abort(409, "Wait for the job to finish before reviewing tracks.")
    if index not in job.source:
        abort(404)
    return job


@app.post("/api/jobs/<job_id>/tracks/<int:index>/search")
def search_track(job_id: str, index: int):
    job = _job_track(job_id, index)
    query = ((request.get_json(silent=True) or {}).get("query") or "")[:200]
    try:
        return jsonify(candidates=converter.search_track(job, index, query))
    except Exception as e:  # noqa: BLE001
        return jsonify(error=f"Search failed: {e}"), 502


@app.post("/api/jobs/<job_id>/tracks/<int:index>/replace")
def replace_track(job_id: str, index: int):
    job = _job_track(job_id, index)
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    try:
        youtube.parse_youtube_url(url)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    if not converter.claim_track(job, index):
        return jsonify(error="This track is already being updated."), 409
    threading.Thread(target=converter.replace_track, args=(job, index, url), daemon=True).start()
    return ("", 202)


@app.post("/api/jobs/<job_id>/tracks/<int:index>/confirm")
def confirm_track(job_id: str, index: int):
    job = _job_track(job_id, index)
    try:
        converter.confirm_track(job, index)
    except RuntimeError as e:
        return jsonify(error=str(e)), 409
    return ("", 204)


@app.get("/api/jobs/<job_id>/zip")
def job_zip(job_id: str):
    job = jobs.get(job_id) or abort(404)
    if job.state != "finished" or not job.folder:
        abort(409)
    buf = io.BytesIO()
    # MP3s are already compressed; STORED keeps zipping fast.
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for f in sorted(job.folder.iterdir()):
            if f.suffix in {".mp3", ".m3u8"}:
                zf.write(f, f"{job.folder.name}/{f.name}")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"{job.folder.name}.zip")


@app.post("/api/jobs/<job_id>/reveal")
def reveal(job_id: str):
    """Open the output folder in Finder / Explorer (the server runs on the user's machine)."""
    job = jobs.get(job_id) or abort(404)
    if job.folder and job.folder.exists():
        cmd = {"darwin": ["open"], "win32": ["explorer"]}.get(sys.platform, ["xdg-open"])
        subprocess.Popen([*cmd, str(job.folder)])
    return ("", 204)


def _free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port between {preferred} and {preferred + 19}.")


def serve(out_root: Path, port: int = 5050, open_browser: bool = True) -> None:
    """Run the web UI on this machine only (127.0.0.1) until Ctrl+C."""
    global OUT_ROOT
    OUT_ROOT = out_root.expanduser().resolve()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    port = _free_port(port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Mixkeep is running at {url}\nSaving music to {OUT_ROOT}\nPress Ctrl+C to stop.")
    if open_browser:
        import webbrowser
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    app.run(host="127.0.0.1", port=port, threaded=True)
