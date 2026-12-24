import json
import os
import re
from io import BytesIO
from urllib.parse import urljoin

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

URL_NOW_PLAYING = "https://m.21cineplex.com/id/movies"
URL_UPCOMING = "https://m.21cineplex.com/id/movies?tabs=upcoming"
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

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Mobile) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}
_groq_idx = 0


def _escape_md(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"([_*`\[])", r"\\\1", text)


def normalize_movie_key(url: str, title: str = "") -> str:
    m = re.search(r"(?:movie_id=|/movies/)([A-Za-z0-9]+)", url or "")
    if m:
        return f"21c:{m.group(1).upper()}"
    return (url or title).strip().lower()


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


def _extract_movies_from_json(obj, found: list[dict], seen: set[str]):
    if isinstance(obj, dict):
        title = (
            obj.get("title")
            or obj.get("movie_name")
            or obj.get("name")
            or obj.get("film_title")
            or ""
        )
        movie_id = (
            obj.get("movie_id")
            or obj.get("id")
            or obj.get("code")
            or obj.get("slug")
            or ""
        )
        poster = (
            obj.get("poster_path")
            or obj.get("poster")
            or obj.get("image")
            or obj.get("thumbnail")
            or ""
        )
        if (
            isinstance(title, str)
            and title.strip()
            and isinstance(movie_id, str)
            and re.fullmatch(r"[A-Za-z0-9]{4,12}", movie_id.strip())
            and isinstance(poster, str)
            and ("http" in poster or poster.startswith("/"))
        ):
            link = f"https://m.21cineplex.com/id/movies/{movie_id.strip()}"
            img_url = urljoin("https://m.21cineplex.com/", poster.strip())
            key = normalize_movie_key(link, title)
            if key not in seen:
                seen.add(key)
                found.append(
                    {
                        "title": title.strip(),
                        "link": link,
                        "key": key,
                        "image": img_url,
                    }
                )
        for v in obj.values():
            _extract_movies_from_json(v, found, seen)
    elif isinstance(obj, list):
        for item in obj:
            _extract_movies_from_json(item, found, seen)


def scrape_21cineplex(url: str) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()

    res = requests.get(url, headers=HTTP_HEADERS, timeout=25)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    # 1. Coba baca data JSON dari __NEXT_DATA__ (paling akurat untuk UI baru)
    next_data = soup.find("script", id="__NEXT_DATA__")
    if next_data and next_data.string:
        try:
            data = json.loads(next_data.string)
            _extract_movies_from_json(data, found, seen)
        except Exception as e:
            print(f"⚠️ Gagal parse __NEXT_DATA__ di {url}: {e}")

    # 2. Fallback: parse langsung kartu <a href="/id/movies/...">
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if "/movies/" not in href or "tabs=" in href:
            continue

        link = urljoin("https://m.21cineplex.com/", href)
        key = normalize_movie_key(link)
        if key in seen:
            continue

        img_tag = a.find("img")
        img_url = ""
        title = ""
        if img_tag:
            raw_img = (
                img_tag.get("src")
                or img_tag.get("data-src")
                or img_tag.get("data-lazy-src")
                or ""
            ).strip()
            if raw_img and not raw_img.startswith("data:"):
                img_url = urljoin("https://m.21cineplex.com/", raw_img)
            title = (img_tag.get("alt") or "").strip()

        if not title:
            # Ambil teks judul yang bukan durasi/rating/badge
            for txt in a.stripped_strings:
                if txt.lower() in {"advance ticket sales", "2d", "imax", "premiere"}:
                    continue
                if re.match(r"^\d+h\s*\d*m?$|^\d+m$|^tayang\s*:", txt.lower()):
                    continue
                title = txt
                break

        if title:
            seen.add(key)
            found.append(
                {
                    "title": title.strip(),
                    "link": link,
                    "key": key,
                    "image": img_url,
                }
            )

    return found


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

        poster_path = (detail_id.get("poster_path") or "").strip()
        poster_url = f"https://image.tmdb.org/t/p/w780{poster_path}" if poster_path else ""

        return {
            "found": True,
            "rating": f"{float(detail_id.get('vote_average') or 0):.1f}",
            "genre": genres,
            "synopsis": overview,
            "trailer": trailer,
            "poster": poster_url,
        }
    except Exception as e:
        print(f"⚠️ TMDb error untuk '{title}': {e}")
        return None


def build_caption(header: str, title: str, tmdb: dict | None, movie_url: str = "") -> str:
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
        if tmdb.get("trailer"):
            lines.append("")
            lines.append(f"📺 *Trailer:* [Klik Disini]({tmdb['trailer']})")
    if movie_url:
        lines.append(f"🎟 *Info 21:* [Lihat Jadwal]({movie_url})")

    return "\n".join(lines)


def send_telegram(template_caption: str, image_url: str, fallback_image_url: str = ""):
    if not TOKEN:
        print("❌ Error: TELEGRAM_TOKEN tidak ditemukan di Environment!")
        return {"ok": False}

    status_ok = False
    photo_data = None
    for candidate_url in (image_url, fallback_image_url):
        if not candidate_url:
            continue
        try:
            img_res = requests.get(candidate_url, headers=HTTP_HEADERS, timeout=30)
            if img_res.status_code == 200 and img_res.content:
                photo_data = img_res.content
                break
        except Exception as e:
            print(f"⚠️ Gagal unduh poster ({candidate_url}): {e}")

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
    print("🚀 Memulai pengecekan film baru dari m.21cineplex.com...")
    if not GROQ_API_KEYS:
        print("ℹ️ GROQ_KEYS kosong; terjemahan akan fallback ke MyMemory / teks asli.")

    history_lines = []
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            history_lines = [line.strip() for line in f.read().splitlines() if line.strip()]

    # Simpan riwayat dalam format ter-normalisasi agar URL lama & baru tidak bentrok
    history_keys = {normalize_movie_key(line) for line in history_lines}
    new_entries = []

    sources = [
        ("NOW PLAYING UPDATE", URL_NOW_PLAYING),
        ("UPCOMING UPDATE", URL_UPCOMING),
    ]

    for header, source_url in sources:
        try:
            movies = scrape_21cineplex(source_url)
            print(f"🔎 {header}: ditemukan {len(movies)} film di halaman.")
        except Exception as e:
            print(f"⚠️ Gagal mengambil {source_url}: {e}")
            continue

        for movie in movies:
            if movie["key"] in history_keys:
                continue

            tmdb = get_tmdb_data(movie["title"])
            cap = build_caption(header, movie["title"], tmdb, movie["link"])
            fallback_poster = tmdb.get("poster", "") if tmdb else ""

            if send_telegram(cap, movie["image"], fallback_poster).get("ok"):
                history_lines.append(movie["link"])
                history_keys.add(movie["key"])
                new_entries.append(movie["link"])
                print(f"✅ Terkirim: {movie['title']} ({movie['link']})")

    if new_entries:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(history_lines) + "\n")
        print(f"✅ Selesai! Berhasil update {len(new_entries)} film baru.")
    else:
        print("ℹ️ Tidak ada film baru saat ini.")


if __name__ == "__main__":
    run()
