import uuid
import shutil
import logging
import asyncio
import urllib.request
import yt_dlp
from pathlib import Path
from urllib.parse import urlparse
from telegram.ext import Application
from core.config import COOKIES_FILE, LOCAL_API_URL, PROGRESS_UPDATE_SECONDS, EXECUTOR
from utils.helpers import cookie_file_is_usable, alert_admins_live, make_progress_bar, format_size
from locales.language import _t

logger = logging.getLogger("PlayZoneEnterpriseBot")


def _is_youtube_bot_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(k in msg for k in ["sign in to confirm", "not a bot", "login_required", "cookies"])


def get_ydl_options(
    job_dir: Path | None = None,
    progress_data: dict | None = None,
    mode: str = "video",
    resolution: str = "720",
    use_cookies: bool = True,
):
    has_cookies = use_cookies and cookie_file_is_usable(COOKIES_FILE)
    youtube_clients = (
        ["tv", "web_safari", "web", "mweb"]
        if has_cookies
        else ["android_vr", "tv_embedded", "ios", "android"]
    )

    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "playlist_items": "1",
        "retries": 15, "fragment_retries": 15, "socket_timeout": 45, "cachedir": False,
        "concurrent_fragment_downloads": 10, "no_check_certificate": True,
        "extractor_args": {
            "youtube": {
                "player_client": youtube_clients
            }
        },
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
    }

    if mode == "audio":
        opts["format"] = "bestaudio/best"
    else:
        max_fs = "50M" if not LOCAL_API_URL else "2000M"

        # الاعتماد كلياً على ترميز H.264 (avc1) المدعوم من تيليجرام وآيفون لتجنب مشكلة تشغيل الصوت دون الصورة
        if resolution == "best":
            opts["format"] = (
                f"bestvideo[vcodec^=avc1][filesize<?{max_fs}]+bestaudio[acodec^=mp4a]/"
                f"best[ext=mp4][filesize<?{max_fs}]/"
                f"best"
            )
        else:
            opts["format"] = (
                f"bestvideo[vcodec^=avc1][height<={resolution}][filesize<?{max_fs}]+bestaudio[acodec^=mp4a]/"
                f"best[ext=mp4][height<={resolution}][filesize<?{max_fs}]/"
                f"best"
            )

        opts["merge_output_format"] = "mp4"
        opts["postprocessor_args"] = {"ffmpeg": ["-c:a", "aac", "-b:a", "320k"]}

    if has_cookies:
        opts["cookiefile"] = str(COOKIES_FILE)
    if job_dir:
        opts["outtmpl"] = str(job_dir / "playzone_stream.%(ext)s")
    if progress_data is not None:
        opts["progress_hooks"] = [download_hook(progress_data)]
    return opts


def extract_metadata(url: str):
    use_cookies = cookie_file_is_usable(COOKIES_FILE)
    opts = get_ydl_options(mode="video", use_cookies=use_cookies)
    opts["skip_download"] = True
    opts["extract_flat"] = False
    opts.pop("format", None)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception as e:
        if use_cookies and _is_youtube_bot_error(e):
            logger.warning("فشل جلب المعاينة بالكوكيز، جاري المحاولة بالعميل البديل بدون كوكيز...")
            fallback_opts = get_ydl_options(mode="video", use_cookies=False)
            fallback_opts["skip_download"] = True
            fallback_opts["extract_flat"] = False
            fallback_opts.pop("format", None)
            with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                return ydl.extract_info(url, download=False)
        raise


def search_youtube(query: str, limit: int = 30):
    has_cookies = cookie_file_is_usable(COOKIES_FILE)
    opts = {
        "quiet": True,
        "extract_flat": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "extractor_args": {
            "youtube": {
                "player_client": ["web", "mweb", "tv"] if has_cookies else ["android_vr", "ios", "android"]
            }
        }
    }
    if has_cookies:
        opts["cookiefile"] = str(COOKIES_FILE)
    combined_entries = []
    seen_ids = set()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            res = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
            entries = res.get('entries', []) if res else []
        for entry in entries:
            if entry and entry.get('id') and entry['id'] not in seen_ids:
                combined_entries.append(entry)
                seen_ids.add(entry['id'])
    except Exception as e:
        logger.warning(f"Engine ytsearch failed: {e}")
    return {"entries": combined_entries}


def download_hook(progress_data: dict):
    def hook(d):
        lang = progress_data.get("lang", "ar")
        if d.get("status") == "downloading":
            downloaded = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            speed = d.get("speed") or 0
            if total:
                percent = downloaded / total * 100
                progress_data["text"] = _t("msg_dl_progress", lang, bar=make_progress_bar(percent), percent=f"{percent:.1f}", downloaded=format_size(downloaded, lang), total=format_size(total, lang), speed=format_size(speed, lang))
            else:
                progress_data["text"] = _t("msg_dl_progress_no_total", lang, downloaded=format_size(downloaded, lang))
        elif d.get("status") == "finished":
            progress_data["text"] = _t("msg_dl_finished", lang)
    return hook


async def run_progress_updates(message, progress_data: dict, stop_event: asyncio.Event):
    from handlers.admin import edit_message_smart
    last_text = ""
    while not stop_event.is_set():
        text = progress_data.get("text", "")
        if text and text != last_text:
            try:
                await edit_message_smart(message, text, reply_markup=None)
                last_text = text
            except Exception:
                pass
        await asyncio.sleep(PROGRESS_UPDATE_SECONDS)


def execute_download(url: str, mode: str, job_dir: Path, progress_data: dict, resolution: str = "720"):
    use_cookies = cookie_file_is_usable(COOKIES_FILE)
    opts = get_ydl_options(job_dir, progress_data, mode, resolution, use_cookies=use_cookies)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)
    except Exception as e:
        if use_cookies and _is_youtube_bot_error(e):
            logger.warning("فشل التحميل بالكوكيز، جاري إعادة المحاولة بالعميل البديل بدون كوكيز...")
            fallback_opts = get_ydl_options(job_dir, progress_data, mode, resolution, use_cookies=False)
            with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                return ydl.extract_info(url, download=True)
        raise


def download_thumbnail_safely(thumb_url: str, output_path: Path) -> Path | None:
    from utils.helpers import is_public_host
    try:
        if not thumb_url or not is_public_host(urlparse(thumb_url).hostname or ""):
            return None
        req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as response:
            data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            return None
        output_path.write_bytes(data)
        return output_path if output_path.exists() else None
    except Exception:
        return None


async def youtube_health_monitor(app: Application):
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            if not cookie_file_is_usable(COOKIES_FILE):
                await alert_admins_live(app.bot, "⚠️ <b>تنبيه من السيرفر:</b>\nملف `cookies.txt` غير صالح أو انتهت صلاحيته. يرجى تجديده عبر الأمر /setcookie لمنع توقف التحميل.")
                continue
            opts = {
                "quiet": True,
                "extract_flat": True,
                "cookiefile": str(COOKIES_FILE),
                "extractor_args": {
                    "youtube": {
                        "player_client": ["tv", "web_safari", "web", "mweb"]
                    }
                }
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info("https://www.youtube.com/watch?v=BaW_jenozKc", download=False)
        except Exception as e:
            if "Sign in" in str(e) or "cookie" in str(e).lower():
                await alert_admins_live(app.bot, "⚠️ <b>تنبيه من السيرفر:</b>\nيوتيوب يطلب تسجيل الدخول. ملف الكوكيز الحالي محظور.")