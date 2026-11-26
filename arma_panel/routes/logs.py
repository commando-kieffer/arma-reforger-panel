"""Server console logs: the live tail and the past sessions."""

import os

from flask import Blueprint, abort, jsonify, request, send_file

from ..capabilities import READ_LOGS
from ..security import requires
from ..services import logs

bp = Blueprint("logs", __name__, url_prefix="/api/servers/<server:server>/logs")

MAX_TAIL_LINES = 1000


@bp.get("")
@requires(READ_LOGS)
def live_tail(server):
    try:
        n = min(max(int(request.args.get("lines", 100)), 1), MAX_TAIL_LINES)
    except ValueError:
        n = 100
    path = logs.get_latest_log(server)
    if not path:
        return jsonify({"lines": [], "path": None})
    try:
        return jsonify({"lines": logs.tail(path, n), "path": path})
    except Exception as e:
        return jsonify({"lines": [], "error": str(e)})


@bp.get("/sessions")
@requires(READ_LOGS)
def sessions(server):
    return jsonify({"sessions": logs.list_sessions(server), "log_dir": server.log_dir})


@bp.get("/sessions/<name>/download")
@requires(READ_LOGS)
def download_session(server, name):
    archive = logs.zip_session(server, name)
    if archive is None:
        abort(404)
    size = archive.seek(0, os.SEEK_END)
    archive.seek(0)
    response = send_file(archive, mimetype="application/zip", as_attachment=True,
                         download_name=f"{name}.zip", conditional=False, etag=False)
    # send_file only knows the size of paths and BytesIO objects.
    response.content_length = size
    return response
