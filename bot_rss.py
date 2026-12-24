import json
import os
import re
from io import BytesIO
from urllib.parse import urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

# ================= KONFIGURASI AMAN =================
TOKEN = os.getenv("TELEGRAM_TOKEN")
TMDB_KEY = os.getenv("TMDB_KEY")

raw_groq_keys = (
    os.getenv("GROQ_KEYS")
    or os.getenv("GROQ_API_KEYS")
    or os.getenv("GROQ_API_KEY")
    or ""
).strip()
GROQ_API_KEYS: list[str] = [k.strip() for k in raw_groq_keys.split(",") if k.strip()]

RSS_NOW_PLAYING = "https://politepol.com/fd/KQAvZFImsXrT.xml"
URL_UPCOMING = "https://m.21cineplex.com/gui.coming_soon.php?order=2"
DB_FILE = "last_link.txt"

# --- PENGATURAN KHUSUS TIAP GRUP ---
GRUP_CONFIG = {
    "-1003839747899": {
        "footer": "@SheJua",
        "buttons": [
            [{"text": "🎬 Cek Disini", "url": "https://t.me/+w6XDg0Ap0yhlY2I9"}],
            [{"text": "📞 Hub. Admin", "url": "https://t.me/ksrfsj_bot"}],
        ],
    },
    "-1002981455085": {
        "footer": "@nontonbarengFM",
        "buttons": [
            [{"text": "🎬 Cek Disini", "url": "https://t.me/+EAx1zAJZL9IzZDdl"}],
        ],
    },
}

HTTP_HEADERS = {"User-Agent": "Mozilla/5.0"}
_groq_idx = 0


def _escape_md(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"([_*`\[])", r"\\\1", text)


def translate_to_indonesian(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""

    global _groq_idx
    if GROQ_API_KEYS:
        for _ in range(len(GROQ_API_KEYS)):
            key = GROQ_API_KEYS[_groq_idx % len(GROQ_API_KEYS)]
            _groq_idx += 1
            try:
                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "llama-3.1-8b-instant",
                        "temperature": 0.2,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Terjemahkan sinopsis film berikut ke Bahasa Indonesia "
                                    "yang natural, singkat, dan akurat. Output hanya teks terjemahan saja."
                                ),
                            },
                            {"role": "user", "content": text},
                        ],
                    },
                    timeout=20,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    out = (
                        data.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                        .strip()
                    )
                    if out:
                        return out
            except Exception as e:
                print(f"⚠️ Groq translate gagal: {e}")

    # Fallback gratis tanpa key tambahan (MyMemory)
    try:
        resp = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": text[:500], "langpair": "en|id"},
            timeout=15,
        )
        if resp.status_code == 200:
            translated = (
                resp.json()
                .get("responseData", {})
                .get("translatedText", "")
                .strip()
            )
            if translated and translated.upper() != "MYMEMORY WARNING":
                return translated
    except Exception as e:
        print(f"⚠️ Fallback translate gagal: {e}")

    return text


def get_tmdb_data(title: str):
    if not TMDB_KEY:
        return None

    try:
        clean_title = (
            title.split(" (")[0]
            .split(" - ")[0]
            .replace("PRE-SALE", "")
            .strip()
        )
        search_res = requests.get(
            "https://api.themoviedb.org/3/search/movie",
            params={
                "api_key": TMDB_KEY,
                "query": clean_title,
                "language": "id-ID",
            },
            timeout=15,
        )
        search_res.raise_for_status()
        results = search_res.json().get("results") or []
        if not results:
            return None

        movie_id = results[0]["id"]

        detail_id = requests.get(
            f"https://api.themoviedb.org/3/movie/{movie_id}",
            params={
                "api_key": TMDB_KEY,
                "language": "id-ID",
                "append_to_response": "videos",
            },
            timeout=15,
        ).json()

        overview = (detail_id.get("overview") or "").strip()
        if not overview:
            detail_en = requests.get(
                f"https://api.themoviedb.org/3/movie/{movie_id}",
                params={
                    "api_key": TMDB_KEY,
                    "language": "en-US",
                    "append_to_response": "videos",
                },
                timeout=15,
            ).json()
            en_overview = (detail_en.get("overview") or "").strip()
            overview = translate_to_indonesian(en_overview) if en_overview else ""
            if not (detail_id.get("videos") or {}).get("results"):
                detail_id["videos"] = detail_en.get("videos", {})

        genres = ", ".join(g["name"] for g in detail_id.get("genres") or []) or "Movie"
        videos = (detail_id.get("videos") or {}).get("results") or []
        trailer = next(
            (
                f"https://www.youtube.com/watch?v={v['key']}"
                for v in videos
                if v.get("type") == "Trailer"
                and v.get("site") == "YouTube"
                and v.get("key")
            ),
            "",
        )

        return {
            "found": True,
            "rating": f"{float(detail_id.get('vote_average') or 0):.1f}",
            "genre": genres,
            "synopsis": overview,
            "trailer": trailer,
        }
    except Exception as e:
        print(f"⚠️ TMDb error untuk '{title}': {e}")
        return None


def build_caption(
    header: str, title: str, tmdb: dict | None, trailer_url: str = ""
) -> str:
    lines = [
        f"🔥 *{_escape_md(header)}*",
        "",
        f"🎬 *{_escape_md(title.upper())}*",
    ]
    if tmdb and tmdb.get("found"):
        lines.append(f"⭐️ *Rating:* {tmdb['rating']}/10")
        lines.append(f"🎭 *Genre:* {_escape_md(tmdb['genre'])}")
        if tmdb.get("synopsis"):
            snippet = tmdb["synopsis"][:350].rstrip()
            if len(tmdb["synopsis"]) > 350:
                snippet += "..."
            lines.append("")
            lines.append("📖 *Sinopsis:*")
            lines.append(f"_{_escape_md(snippet)}_")
        final_trailer = tmdb.get("trailer") or trailer_url
        if final_trailer:
            lines.append("")
            lines.append(f"📺 *Trailer:* [Klik Disini]({final_trailer})")
    elif trailer_url:
        lines.append("")
        lines.append(f"📺 *Trailer:* [Klik Disini]({trailer_url})")

    return "\n".join(lines)


def send_telegram(template_caption: str, image_url: str):
    if not TOKEN:
        print("❌ Error: TELEGRAM_TOKEN tidak ditemukan di Environment!")
        return {"ok": False}

    status_ok = False
    photo_data = None
    if image_url:
        try:
            img_res = requests.get(image_url, headers=HTTP_HEADERS, timeout=30)
            if img_res.status_code == 200:
                photo_data = img_res.content
        except Exception as e:
            print(f"⚠️ Gagal unduh poster: {e}")

    for chat_id, config in GRUP_CONFIG.items():
        footer_safe = _escape_md(config["footer"])
        caption = f"{template_caption}\n\n➖➖➖➖➖➖➖➖➖➖\n📢 {footer_safe}"
        keyboard = json.dumps({"inline_keyboard": config["buttons"]})

        try:
            if photo_data:
                photo = BytesIO(photo_data)
                photo.name = "poster.jpg"
                res = requests.post(
                    f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
                    files={"photo": photo},
                    data={
                        "chat_id": chat_id,
                        "caption": caption,
                        "parse_mode": "Markdown",
                        "reply_markup": keyboard,
                    },
                    timeout=30,
                ).json()
            else:
                res = requests.post(
                    f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                    data={
                        "chat_id": chat_id,
                        "text": caption,
                        "parse_mode": "Markdown",
                        "reply_markup": keyboard,
                    },
                    timeout=30,
                ).json()

            if res.get("ok"):
                status_ok = True
            else:
                print(f"⚠️ Telegram gagal ke {chat_id}: {res.get('description')}")
        except Exception as e:
            print(f"⚠️ Request Telegram error ke {chat_id}: {e}")

    return {"ok": status_ok}


def run():
    print("🚀 Memulai pengecekan film baru...")
    if not GROQ_API_KEYS:
        print("ℹ️ GROQ_KEYS kosong; terjemahan akan fallback ke MyMemory / teks asli.")

    history = []
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            history = [line.strip() for line in f.read().splitlines() if line.strip()]

    history_set = set(history)
    new_entries = []

    # --- NOW PLAYING ---
    try:
        feed = feedparser.parse(RSS_NOW_PLAYING)
        for entry in feed.entries[:5][::-1]:
            link = (getattr(entry, "link", "") or "").strip()
            title = (getattr(entry, "title", "") or "").strip()
            if not link or not title or link in history_set:
                continue

            tmdb = get_tmdb_data(title)
            cap = build_caption("NOW PLAYING UPDATE", title, tmdb)

            img = ""
            enclosures = getattr(entry, "enclosures", None) or []
            if enclosures:
                img = (
                    enclosures[0].get("url", "")
                    if isinstance(enclosures[0], dict)
                    else getattr(enclosures[0], "url", "")
                )

            if send_telegram(cap, img).get("ok"):
                history.append(link)
                history_set.add(link)
                new_entries.append(link)
    except Exception as e:
        print(f"⚠️ Error RSS Now Playing: {e}")

    # --- UPCOMING ---
    try:
        res = requests.get(URL_UPCOMING, headers=HTTP_HEADERS, timeout=20)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")
        for item in soup.find_all("div", class_="grid_movie"):
            title_tag = item.find("div", class_="title")
            link_tag = item.find("a", href=True)
            if not (title_tag and link_tag):
                continue

            title = title_tag.get_text(strip=True)
            link = urljoin("https://m.21cineplex.com/", link_tag["href"].strip())
            if not title or link in history_set:
                continue

            tmdb = get_tmdb_data(title)
            cap = build_caption("UPCOMING UPDATE", title, tmdb)

            img_tag = item.find("img")
            img_url = ""
            if img_tag:
                raw_img = (
                    img_tag.get("src") or img_tag.get("data-src") or ""
                ).strip()
                if raw_img:
                    img_url = urljoin("https://m.21cineplex.com/", raw_img)

            if send_telegram(cap, img_url).get("ok"):
                history.append(link)
                history_set.add(link)
                new_entries.append(link)
    except Exception as e:
        print(f"⚠️ Error Upcoming 21cineplex: {e}")

    if new_entries:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(history) + "\n")
        print(f"✅ Selesai! Berhasil update {len(new_entries)} film baru.")
    else:
        print("ℹ️ Tidak ada film baru saat ini.")


if __name__ == "__main__":
    run()
