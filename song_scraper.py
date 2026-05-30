"""
Song resource scraper — searches NetEase Cloud Music (网易云音乐) for song
metadata and high-quality audio URLs.

Usage:
    python song_scraper.py "棱镜 这是我一生中最勇敢的瞬间"
    python song_scraper.py --download "棱镜 这是我一生中最勇敢的瞬间"
    python song_scraper.py --limit 10 --index 2 "keyword"
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# ── NetEase weapi crypto constants ────────────────────────────────────────────

_PRESET_KEY = b"0CoJUm6Qyw8W8jud"
_IV = b"0102030405060708"
_RSA_E = 0x10001
_RSA_N = 0xe0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af71ffcb927ababad69168fe3a30664e5cd09a88e5a8de1219fd4640c20a2a983318b0eaf74c07c29046150828b38bf7754c14688ae7957

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
    "Content-Type": "application/x-www-form-urlencoded",
}


def _weapi_encrypt(data: dict) -> dict:
    """Encrypt request params for the NetEase weapi endpoint."""
    text = json.dumps(data).encode()
    secret = os.urandom(16)

    # Two rounds of AES-128-CBC
    c1 = AES.new(_PRESET_KEY, AES.MODE_CBC, _IV)
    intermediate = base64.b64encode(c1.encrypt(pad(text, 16)))
    c2 = AES.new(secret, AES.MODE_CBC, _IV)
    params = base64.b64encode(c2.encrypt(pad(intermediate, 16))).decode()

    # Raw RSA (no PKCS padding) on reversed secret key bytes
    secret_int = int.from_bytes(bytes(reversed(secret)), "big")
    enc_int = pow(secret_int, _RSA_E, _RSA_N)
    enc_sec_key = format(enc_int, "0256x")

    return {"params": params, "encSecKey": enc_sec_key}


# ── Data model ────────────────────────────────────────────────────────────────

@dataclass
class SongInfo:
    id: int
    name: str
    artists: list[str]
    album: str
    duration_ms: int
    download_url: Optional[str] = None
    quality: Optional[str] = None
    file_size: Optional[int] = None

    @property
    def artist_str(self) -> str:
        return " / ".join(self.artists)

    @property
    def duration_str(self) -> str:
        s = self.duration_ms // 1000
        return f"{s // 60}:{s % 60:02d}"

    def summary(self) -> str:
        lines = [f"{self.name} — {self.artist_str}  [{self.album}]  {self.duration_str}"]
        if self.download_url:
            q = self.quality or "unknown quality"
            sz = f"  {self.file_size / 1024 / 1024:.1f} MB" if self.file_size else ""
            lines.append(f"  品质: {q}{sz}")
            lines.append(f"  链接: {self.download_url}")
        else:
            lines.append("  暂无免费下载链接（可能需要VIP）")
        return "\n".join(lines)


# ── NetEase scraper ───────────────────────────────────────────────────────────

class NeteaseScraper:
    BASE = "https://music.163.com"

    def __init__(self, timeout: int = 20, proxy: Optional[str] = None):
        self._http = httpx.Client(
            headers=HEADERS,
            timeout=timeout,
            follow_redirects=True,
            verify=False,  # avoids corp-proxy cert issues in cloud envs
            proxy=proxy,
        )

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def search(self, keyword: str, limit: int = 10) -> list[SongInfo]:
        payload = _weapi_encrypt({
            "s": keyword,
            "type": 1,
            "limit": limit,
            "offset": 0,
            "total": True,
        })
        try:
            resp = self._http.post(f"{self.BASE}/weapi/search/get", data=payload)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"[搜索失败] {exc}", file=sys.stderr)
            return []

        songs_raw = (data.get("result") or {}).get("songs") or []
        results: list[SongInfo] = []
        for s in songs_raw:
            artists = [a.get("name", "") for a in s.get("artists", [])]
            album = (s.get("album") or {}).get("name", "")
            results.append(SongInfo(
                id=s["id"],
                name=s.get("name", ""),
                artists=artists,
                album=album,
                duration_ms=s.get("duration", 0),
            ))
        return results

    def resolve_url(self, song: SongInfo) -> SongInfo:
        """Try public outer-URL redirect first, then weapi player URL."""
        # 1. Public redirect (works for free songs, no encryption needed)
        outer = f"{self.BASE}/song/media/outer/url?id={song.id}"
        try:
            resp = self._http.head(outer)
            final = str(resp.url)
            if resp.status_code == 200 and ("music.126.net" in final or "musiccdn" in final):
                size = int(resp.headers.get("content-length") or 0) or None
                song.download_url = final
                song.quality = _guess_quality(final)
                song.file_size = size
                return song
        except Exception:
            pass

        # 2. weapi player URL (free songs; VIP songs return url=null)
        for level in ("lossless", "exhigh", "higher", "high", "standard"):
            payload = _weapi_encrypt({
                "ids": [song.id],
                "level": level,
                "encodeType": "flac",
                "csrf_token": "",
            })
            try:
                resp = self._http.post(
                    f"{self.BASE}/weapi/song/enhance/player/url/v1",
                    data=payload,
                )
                resp.raise_for_status()
                items = (resp.json().get("data") or [{}])
                item = items[0] if items else {}
                url = item.get("url")
                if url:
                    song.download_url = url
                    song.quality = level
                    song.file_size = item.get("size")
                    return song
            except Exception:
                continue

        return song


# ── Helpers ───────────────────────────────────────────────────────────────────

def _guess_quality(url: str) -> str:
    u = url.lower()
    if ".flac" in u:
        return "lossless FLAC"
    if "320" in u:
        return "320 kbps MP3"
    if "192" in u:
        return "192 kbps MP3"
    if "128" in u:
        return "128 kbps MP3"
    return "unknown"


def _safe_filename(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", s)


# ── Download ──────────────────────────────────────────────────────────────────

def download_song(song: SongInfo, output_dir: str = ".") -> Optional[Path]:
    if not song.download_url:
        print("没有可用的下载链接", file=sys.stderr)
        return None

    ext = "flac" if "flac" in song.download_url.lower() else "mp3"
    name = _safe_filename(f"{song.artist_str} - {song.name}.{ext}")
    dest = Path(output_dir) / name
    dest.parent.mkdir(parents=True, exist_ok=True)

    print(f"下载中: {name}")
    with httpx.stream(
        "GET", song.download_url,
        headers={"User-Agent": HEADERS["User-Agent"]},
        timeout=120,
        follow_redirects=True,
        verify=False,
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_bytes(65536):
                f.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {done / total * 100:.1f}%  ({done // 1024} / {total // 1024} KB)", end="", flush=True)
        print()
    print(f"已保存: {dest.resolve()}")
    return dest


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="搜索并获取高品质歌曲资源（网易云音乐）")
    parser.add_argument("keyword", help='搜索关键词，例如 "棱镜 这是我一生中最勇敢的瞬间"')
    parser.add_argument("--limit", type=int, default=5, help="最多显示几条结果 (默认5)")
    parser.add_argument("--index", type=int, default=0, help="选择第几条结果 (0开始, 默认0)")
    parser.add_argument("--download", action="store_true", help="下载选定的歌曲")
    parser.add_argument("--output", default=".", help="下载保存目录 (默认当前目录)")
    parser.add_argument("--proxy", default=os.environ.get("HTTP_PROXY"), help="代理地址, 例如 http://127.0.0.1:7890 (也可设置 HTTP_PROXY 环境变量)")
    args = parser.parse_args()

    import warnings
    warnings.filterwarnings("ignore")  # suppress InsecureRequestWarning

    print(f"\n搜索: {args.keyword!r}\n")

    if args.proxy:
        print(f"使用代理: {args.proxy}")

    with NeteaseScraper(proxy=args.proxy) as scraper:
        results = scraper.search(args.keyword, limit=args.limit)

        if not results:
            print("未找到结果")
            sys.exit(1)

        print(f"找到 {len(results)} 条结果:\n")
        for i, s in enumerate(results):
            marker = "▶" if i == args.index else " "
            print(f"  {marker} [{i}] {s.name} — {s.artist_str}  ({s.album})  {s.duration_str}")

        print()
        target = results[min(args.index, len(results) - 1)]
        print(f"解析资源: {target.name} — {target.artist_str} ...")
        scraper.resolve_url(target)

        print()
        print(target.summary())
        print()

        if args.download:
            if target.download_url:
                download_song(target, output_dir=args.output)
            else:
                print("该歌曲无免费下载链接，请开通VIP或通过官方渠道获取。")
                sys.exit(1)


if __name__ == "__main__":
    main()
