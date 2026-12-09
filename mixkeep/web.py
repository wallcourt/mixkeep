"""Local web UI, started by running `mixkeep` with no arguments."""

from __future__ import annotations

import io
import json
import socket
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from . import converter, sources, tracklist, updater, youtube

OUT_ROOT = Path.home() / "Music" / "Mixkeep"  # replaced by serve() / start_in_thread()
DESKTOP = False  # True inside the desktop app: no browser downloads, folder picker available
_on_output_change = None  # desktop app callback to remember a newly chosen folder

app = Flask(__name__)
jobs: dict[str, converter.Job] = {}
jobs_lock = threading.Lock()


@app.get("/")
def index():
    return render_template("index.html")


def _prefs_path() -> Path:
    return updater.data_dir() / "prefs.json"


def _load_prefs() -> dict:
    try:
        return json.loads(_prefs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_prefs(prefs: dict) -> None:
    """Remember the bitrate and versions choices for next time. Best effort."""
    try:
        if prefs != _load_prefs():
            _prefs_path().parent.mkdir(parents=True, exist_ok=True)
            _prefs_path().write_text(json.dumps(prefs), encoding="utf-8")
    except OSError:
        pass


@app.get("/api/config")
def get_config():
    return jsonify(desktop=DESKTOP, output_dir=str(OUT_ROOT), prefs=_load_prefs())


@app.post("/api/output-dir")
def set_output_dir():
    """Change where music is saved (desktop app; the terminal version uses -o)."""
    global OUT_ROOT
    raw = ((request.get_json(silent=True) or {}).get("path") or "").strip()
    if not raw:
        return jsonify(error="Choose a folder."), 400
    folder = Path(raw).expanduser()
    if any(j.state in ("starting", "running") for j in jobs.values()):
        return jsonify(error="Wait for the current conversion to finish first."), 409
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return jsonify(error=f"Can't use that folder: {e.strerror or e}"), 400
    OUT_ROOT = folder.resolve()
    if _on_output_change:
        _on_output_change(OUT_ROOT)
    return jsonify(output_dir=str(OUT_ROOT))


@app.post("/api/reveal-output")
def reveal_output():
    _open_folder(OUT_ROOT)
    return ("", 204)


@app.post("/api/jobs")
def create_job():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    pasted = data.get("songs")
    try:
        if pasted is not None:  # song links pasted for a playlist over Spotify's 100-song limit
            pasted = str(pasted)[:2_000_000]
            tracklist.parse_text(pasted)  # report "no songs found" now, not after the job starts
            url = tracklist.make_url(data.get("name") or "")
        target = sources.parse_url(url)
    except sources.SourceError as e:
        return jsonify(error=str(e)), 400
    bitrate = str(data.get("bitrate") or "192")
    if bitrate not in {"128", "192", "256", "320"}:
        bitrate = "192"
    versions = str(data.get("versions") or "match")
    if versions not in youtube.VERSIONS:
        versions = "match"
    _save_prefs({"bitrate": bitrate, "versions": versions})

    with jobs_lock:
        # Two runs of the same playlist at once would fight over its files.
        for other in jobs.values():
            if other.state in ("starting", "running") and sources.parse_url(other.url) == target:
                return jsonify(id=other.id, already_running=True), 200
        job = converter.Job(url=url, out_root=OUT_ROOT, bitrate=bitrate, versions=versions, pasted=pasted,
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
    if job.folder:
        _open_folder(job.folder)
    return ("", 204)


def _open_folder(folder: Path) -> None:
    if folder.exists():
        cmd = {"darwin": ["open"], "win32": ["explorer"]}.get(sys.platform, ["xdg-open"])
        subprocess.Popen([*cmd, str(folder)])


def _free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port between {preferred} and {preferred + 19}.")


def _make_server(port: int):
    """A threaded server on 127.0.0.1 only.

    Python's HTTP server normally does a reverse DNS lookup of its address when it
    starts (socket.getfqdn), which can hang for ~30 s on some Macs. A local-only server
    has no use for it, so it's skipped.
    """
    import socketserver

    from werkzeug.serving import ThreadedWSGIServer

    class LocalServer(ThreadedWSGIServer):
        def server_bind(self):
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = "localhost", self.server_address[1]

    return LocalServer("127.0.0.1", _free_port(port), app)


def start_in_thread(out_root: Path, port: int = 5050, on_output_change=None):
    """Start the server in a background thread (desktop app). Returns (url, server)."""
    global OUT_ROOT, DESKTOP, _on_output_change
    OUT_ROOT = out_root.expanduser().resolve()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    DESKTOP, _on_output_change = True, on_output_change
    server = _make_server(port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/", server


def serve(out_root: Path, port: int = 5050, open_browser: bool = True) -> None:
    """Run the web UI on this machine only (127.0.0.1) until Ctrl+C."""
    global OUT_ROOT
    OUT_ROOT = out_root.expanduser().resolve()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    server = _make_server(port)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Mixkeep is running at {url}\nSaving music to {OUT_ROOT}\nPress Ctrl+C to stop.")
    if open_browser:
        import webbrowser
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
