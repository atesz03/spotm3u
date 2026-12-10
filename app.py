import io
import os
import re
import zipfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from packaging.version import Version
from pydantic import BaseModel
from spotify_scraper import SpotifyClient

app = FastAPI(title="SpotM3U")
STATIC_DIR = Path(__file__).parent / "static"
SAVE_DIR = Path(os.environ.get("M3U_OUTPUT_DIR", "/m3u_output"))


class UrlBatchRequest(BaseModel):
    urls: list[str]


class ZipExportRequest(BaseModel):
    ids: list[str]
    limit: int = 50  # 0 = all tracks


class SaveSingleRequest(BaseModel):
    id: str
    limit: int = 50  # 0 = all tracks


def _to_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        try:
            return obj.to_dict()
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        return dict(vars(obj))
    return {}


def _sanitize_filename(name: str, ascii_only: bool = False) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\r\n]+', "", name or "").strip(". ")
    if ascii_only:
        cleaned = cleaned.encode("ascii", "ignore").decode("ascii").strip(". ")
    return cleaned or "spotify_playlist"


def _extract_playlist_id(value: str) -> str:
    val = (value or "").strip()
    m = re.search(r"(?:playlist[/:])([A-Za-z0-9]{22})", val)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{22}", val):
        return val
    return val


def _clean_playlist_url(value: str) -> str:
    pid = _extract_playlist_id(value)
    if re.fullmatch(r"[A-Za-z0-9]{22}", pid):
        return f"https://open.spotify.com/playlist/{pid}"
    return (value or "").strip()


def _extract_image(data: dict[str, Any]) -> str:
    for key in ("cover_url", "image_url", "image"):
        val = data.get(key)
        if isinstance(val, str) and val:
            return val
    images = data.get("images") or []
    if isinstance(images, list) and images:
        first = images[0]
        if isinstance(first, str):
            return first
        return _to_dict(first).get("url") or ""
    return ""


def _extract_owner(data: dict[str, Any]) -> str:
    owner = data.get("owner")
    if isinstance(owner, str):
        return owner
    if owner is not None:
        od = _to_dict(owner)
        return od.get("display_name") or od.get("name") or od.get("id") or ""
    return data.get("owner_name") or ""


def _unwrap_list(val: Any) -> list[Any]:
    if isinstance(val, dict):
        items = val.get("items")
        if isinstance(items, (list, tuple)):
            return list(items)
        return []
    if isinstance(val, (list, tuple)):
        return list(val)
    if val is not None and not callable(val):
        nested = getattr(val, "items", None)
        if isinstance(nested, (list, tuple)):
            return list(nested)
    return []


def _get_raw_tracks(playlist: Any) -> list[Any]:
    d = _to_dict(playlist)
    for attr in ("tracks", "items"):
        val = getattr(playlist, attr, None)
        if val is None or callable(val):
            val = d.get(attr)
        unwrapped = _unwrap_list(val)
        if unwrapped:
            return unwrapped
    return []


def _normalize_playlist_summary(
    raw: Any, fallback_url: str = "", truncated: bool = False
) -> dict[str, Any]:
    d = _to_dict(raw)
    pid = d.get("id") or _extract_playlist_id(d.get("uri") or d.get("url") or fallback_url)
    url = _clean_playlist_url(pid or d.get("url") or fallback_url)

    tracks_field = d.get("tracks")
    total = d.get("total_tracks") or d.get("track_count")
    if not total and isinstance(tracks_field, dict):
        total = tracks_field.get("total")
    if not total and not truncated:
        raw_tracks = _get_raw_tracks(raw)
        if raw_tracks:
            total = len(raw_tracks)

    return {
        "id": pid,
        "name": d.get("name") or "Untitled Playlist",
        "owner": _extract_owner(d) or "Spotify User",
        "image": _extract_image(d),
        "url": url,
        "track_count": total,
    }


def _extract_track(raw_item: Any) -> dict[str, Any] | None:
    d = _to_dict(raw_item)
    nested = d.get("track") if "track" in d else getattr(raw_item, "track", None)
    if nested is not None and not d.get("name") and not d.get("title"):
        d = _to_dict(nested)

    title = (d.get("name") or d.get("title") or "").strip()
    if not title:
        return None

    artists = d.get("artists") or []
    artist = ""
    if isinstance(artists, (list, tuple)) and artists:
        first = artists[0]
        if isinstance(first, str):
            artist = first.strip()
        else:
            artist = (_to_dict(first).get("name") or "").strip()
    elif isinstance(d.get("artist"), str):
        artist = d["artist"].strip()
    elif isinstance(d.get("artist"), dict):
        artist = (d["artist"].get("name") or "").strip()

    duration_ms = d.get("duration_ms") or 0
    duration_sec = int(duration_ms // 1000) if duration_ms else -1
    return {
        "artist": artist,
        "title": title,
        "duration_sec": duration_sec,
    }


def _build_m3u(tracks: list[dict[str, Any]]) -> str:
    lines = ["#EXTM3U"]
    for t in tracks:
        display = f"{t['artist']} - {t['title']}" if t["artist"] else t["title"]
        safe_entry = _sanitize_filename(display)
        lines.append(f"#EXTINF:{t['duration_sec']},{display}")
        lines.append(f"{safe_entry}.mp3")
    return "\n".join(lines) + "\n"


def _fetch_playlist_tracks(playlist_ref: str, limit: int) -> tuple[str, list[dict[str, Any]]]:
    clean_url = _clean_playlist_url(playlist_ref)
    max_tracks = None if limit <= 0 else limit

    with SpotifyClient() as client:
        pl = client.get_playlist(clean_url, max_tracks=max_tracks)
        raw_tracks = _get_raw_tracks(pl)

        if not raw_tracks and (max_tracks is None or max_tracks > 100):
            pl = client.get_playlist(clean_url, max_tracks=100)
            raw_tracks = _get_raw_tracks(pl)

    d = _to_dict(pl)
    name = getattr(pl, "name", None) or d.get("name") or "Spotify Playlist"

    parsed: list[dict[str, Any]] = []
    for item in raw_tracks:
        track = _extract_track(item)
        if track:
            parsed.append(track)
        if max_tracks is not None and len(parsed) >= max_tracks:
            break
    return name, parsed


def _write_m3u_to_nas(
    name: str, tracks: list[dict[str, Any]], filename: str | None = None
) -> str:
    if not SAVE_DIR.exists():
        raise HTTPException(
            status_code=500,
            detail=f"NAS output folder ({SAVE_DIR}) is not mounted in the container.",
        )

    fname = filename or f"{_sanitize_filename(name)}.m3u"
    out_path = (SAVE_DIR / fname).resolve()
    if out_path.parent != SAVE_DIR.resolve():
        raise HTTPException(status_code=400, detail="Invalid filename.")

    try:
        out_path.write_text(_build_m3u(tracks), encoding="utf-8", newline="\n")
        try:
            os.chmod(out_path, 0o666)
        except OSError:
            pass
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to write to NAS: {exc}")

    return fname


def _installed_scraper_version() -> str:
    try:
        return version("spotifyscraper")
    except PackageNotFoundError:
        return "unknown"


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/version")
def get_version() -> dict[str, str]:
    return {"installed": _installed_scraper_version()}


@app.get("/api/check-update")
def check_update() -> dict[str, Any]:
    installed = _installed_scraper_version()
    try:
        r = httpx.get("https://pypi.org/pypi/spotifyscraper/json", timeout=10.0)
        r.raise_for_status()
        latest = r.json()["info"]["version"]
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"PyPI check failed: {exc}")

    update_available = False
    if installed != "unknown":
        try:
            update_available = Version(latest) > Version(installed)
        except Exception:
            update_available = latest != installed

    return {
        "installed": installed,
        "latest": latest,
        "update_available": update_available,
        "pypi_url": "https://pypi.org/project/spotifyscraper/",
    }


@app.get("/api/search")
def search_playlists(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
) -> dict[str, Any]:
    try:
        with SpotifyClient() as client:
            results = client.search(q.strip(), types=("playlist",), limit=limit)
        raw_field = getattr(results, "playlists", None)
        if raw_field is None or callable(raw_field):
            raw_field = _to_dict(results).get("playlists")
        raw_list = _unwrap_list(raw_field)
        items = [_normalize_playlist_summary(p) for p in raw_list[:limit]]
        return {"items": items}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Spotify search failed: {exc}")


@app.post("/api/resolve-urls")
def resolve_urls(payload: UrlBatchRequest) -> dict[str, Any]:
    cleaned = [u.strip() for u in payload.urls if u.strip() and not u.strip().startswith("#")]
    if not cleaned:
        raise HTTPException(status_code=400, detail="No playlist URLs provided.")

    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    with SpotifyClient() as client:
        for raw_url in cleaned:
            clean_url = _clean_playlist_url(raw_url)
            try:
                pl = client.get_playlist(clean_url, max_tracks=1)
                items.append(_normalize_playlist_summary(pl, fallback_url=clean_url, truncated=True))
            except Exception as exc:
                errors.append({"url": raw_url, "error": str(exc)})
    return {"items": items, "errors": errors}


@app.get("/api/preview")
def preview_playlist(
    id: str = Query(..., min_length=1),
    limit: int = Query(50, ge=0, le=500),
) -> dict[str, Any]:
    try:
        name, tracks = _fetch_playlist_tracks(id, limit)
        return {"name": name, "count": len(tracks), "tracks": tracks}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load tracks: {exc}")


@app.get("/api/export")
def export_m3u(
    id: str = Query(..., min_length=1),
    limit: int = Query(50, ge=0, le=5000),
) -> Response:
    try:
        name, tracks = _fetch_playlist_tracks(id, limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Export failed: {exc}")

    if not tracks:
        raise HTTPException(status_code=404, detail="No tracks found in this playlist.")

    content = _build_m3u(tracks)
    utf8_name = f"{_sanitize_filename(name)}.m3u"
    ascii_name = f"{_sanitize_filename(name, ascii_only=True)}.m3u"
    disposition = f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(utf8_name)}'

    return Response(
        content=content.encode("utf-8"),
        media_type="audio/x-mpegurl; charset=utf-8",
        headers={"Content-Disposition": disposition},
    )


@app.post("/api/save-to-nas")
def save_to_nas(payload: SaveSingleRequest) -> dict[str, Any]:
    try:
        name, tracks = _fetch_playlist_tracks(payload.id, payload.limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Fetch failed: {exc}")

    if not tracks:
        raise HTTPException(status_code=404, detail="No tracks found in this playlist.")

    fname = _write_m3u_to_nas(name, tracks)
    return {"saved": True, "filename": fname, "tracks": len(tracks)}


@app.post("/api/save-batch-to-nas")
def save_batch_to_nas(payload: ZipExportRequest) -> dict[str, Any]:
    if not payload.ids:
        raise HTTPException(status_code=400, detail="No playlists selected.")

    saved: list[dict[str, Any]] = []
    failed: list[str] = []
    seen_names: set[str] = set()

    for pid in payload.ids:
        try:
            name, tracks = _fetch_playlist_tracks(pid, payload.limit)
            if not tracks:
                failed.append(pid)
                continue
            base = _sanitize_filename(name)
            fname = f"{base}.m3u"
            counter = 2
            while fname.lower() in seen_names:
                fname = f"{base} ({counter}).m3u"
                counter += 1
            seen_names.add(fname.lower())
            written = _write_m3u_to_nas(name, tracks, filename=fname)
            saved.append({"filename": written, "tracks": len(tracks)})
        except HTTPException:
            raise
        except Exception:
            failed.append(pid)

    return {"saved": saved, "failed": failed}


@app.post("/api/export-zip")
def export_zip(payload: ZipExportRequest) -> Response:
    if not payload.ids:
        raise HTTPException(status_code=400, detail="No playlists selected.")

    buf = io.BytesIO()
    seen_names: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for pid in payload.ids:
            try:
                name, tracks = _fetch_playlist_tracks(pid, payload.limit)
                if not tracks:
                    continue
                base = _sanitize_filename(name)
                fname = f"{base}.m3u"
                counter = 2
                while fname.lower() in seen_names:
                    fname = f"{base} ({counter}).m3u"
                    counter += 1
                seen_names.add(fname.lower())
                zf.writestr(fname, _build_m3u(tracks).encode("utf-8"))
            except Exception:
                continue

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="spotify_playlists_m3u.zip"'},
    )