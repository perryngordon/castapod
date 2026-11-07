#!/usr/bin/env python3
"""Generate a podcast RSS feed (with Podcasting 2.0 chapters) from episode folders.

Each episode folder under --episodes-dir (ep01, ep02, ...) must contain:
  metadata.md   (parsed loosely for Title/Description/Published)
  a *_final.mp3 (the final tagged episode audio)
  a *cover*.png
  chapters.json (optional; list of {"title": ..., "start_seconds": ...})

Files are published flat under --base-url (one folder per show, e.g.
https://podcast.thefile.place/hidden-skeleton/episode3_final.mp3). Names are unique per
show: episode{n}_final.mp3, episode{n}_cover.png, podcast_chapters_ep{nn}.json.

Publish dates: a "**Published:**" line in metadata.md (ISO 8601) if present, otherwise the
final mp3's modification time, which is then written back to metadata.md. Dates must never
shift when the feed is regenerated — apps key caching off guid+pubDate, and a moving date
shows up as duplicate or vanished episodes.
"""

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

SERIES_TITLE = "The Hidden Skeleton"
SERIES_DESCRIPTION = (
    "Explores the hidden structure of language and how modern AI models learn, "
    "reconstruct, and reason with that structure. Calm, curious, deeply explanatory."
)
SERIES_AUTHOR = "Perryn"
SERIES_LANGUAGE = "en-us"


def parse_metadata(md_path: Path):
    text = md_path.read_text(encoding="utf-8")

    def field(name):
        m = re.search(rf"\*\*{name}:\*\*\s*(.+)", text)
        return m.group(1).strip() if m else ""

    return {
        "title": field("Title"),
        "genre": field("Genre"),
        "description": field("Description"),
        "published": field("Published"),
    }


def rfc822(dt: datetime) -> str:
    return dt.strftime("%a, %d %b %Y %H:%M:%S %z")


def episode_number(ep_dir: Path) -> int:
    m = re.fullmatch(r"ep(\d+)", ep_dir.name)
    return int(m.group(1)) if m else 0


def publish_date(meta: dict, meta_path: Path, mp3_path: Path) -> datetime:
    if meta["published"]:
        try:
            return datetime.fromisoformat(meta["published"])
        except ValueError:
            pass
    dt = datetime.fromtimestamp(mp3_path.stat().st_mtime, tz=timezone.utc).replace(microsecond=0)
    with meta_path.open("a", encoding="utf-8") as f:
        f.write(f"\n**Published:** {dt.isoformat()}\n")
    return dt


def duration_of(mp3_path: Path) -> str:
    try:
        import soundfile as sf
        info = sf.info(str(mp3_path))
        duration_s = int(info.frames / info.samplerate)
    except Exception:
        duration_s = 0
    h, rem = divmod(duration_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def build_feed(episodes_dir: Path, base_url: str, feed_url: str, out_path: Path,
               series_title=SERIES_TITLE, series_description=SERIES_DESCRIPTION,
               category="Education", guid_prefix="hidden-skeleton"):
    """Write the feed; return [(local file, file name)] to upload under base_url."""
    episode_dirs = sorted(
        (p for p in episodes_dir.iterdir() if p.is_dir() and episode_number(p) > 0),
        key=episode_number,
    )
    items_xml, uploads = [], []
    series_cover_url = ""

    for ep_dir in episode_dirs:
        n = episode_number(ep_dir)
        meta_path = ep_dir / "metadata.md"
        chapters_path = ep_dir / "chapters.json"
        mp3_files = sorted(ep_dir.glob("*_final.mp3"))
        cover_files = sorted(ep_dir.glob("*cover*.png"))
        if not (meta_path.exists() and mp3_files and cover_files):
            continue

        meta = parse_metadata(meta_path)
        mp3_path, cover_path = mp3_files[0], cover_files[0]
        # ep01 of the original show predates the numbered cover name ("cover.png"); publish it
        # under a numbered name so it can't collide with another episode's cover.
        cover_name = cover_path.name if cover_path.name != "cover.png" else f"episode{n}_cover.png"
        chapters = json.loads(chapters_path.read_text()) if chapters_path.exists() else []

        mp3_url = f"{base_url}/{mp3_path.name}"
        cover_url = f"{base_url}/{cover_name}"
        uploads += [(mp3_path, mp3_path.name), (cover_path, cover_name)]
        series_cover_url = series_cover_url or cover_url  # first episode's art = series art
        pub_date = publish_date(meta, meta_path, mp3_path)
        guid = f"{guid_prefix}-ep{n:02d}"

        chapters_tag = ""
        if chapters:
            pc_name = f"podcast_chapters_ep{n:02d}.json"
            pc_path = ep_dir / pc_name
            pc_path.write_text(json.dumps({
                "version": "1.2.0",
                "chapters": [{"startTime": c["start_seconds"], "title": c["title"]} for c in chapters],
            }, indent=2))
            uploads.append((pc_path, pc_name))
            chapters_tag = (f'<podcast:chapters url="{escape(f"{base_url}/{pc_name}")}" '
                            f'type="application/json+chapters"/>')

        items_xml.append(f"""
    <item>
      <title>{escape(meta['title'])}</title>
      <description>{escape(meta['description'])}</description>
      <itunes:summary>{escape(meta['description'])}</itunes:summary>
      <pubDate>{rfc822(pub_date)}</pubDate>
      <guid isPermaLink="false">{guid}</guid>
      <enclosure url="{escape(mp3_url)}" length="{mp3_path.stat().st_size}" type="audio/mpeg"/>
      <itunes:image href="{escape(cover_url)}"/>
      <itunes:duration>{duration_of(mp3_path)}</itunes:duration>
      <itunes:episode>{n}</itunes:episode>
      <itunes:explicit>false</itunes:explicit>
      {chapters_tag}
    </item>""")

    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{escape(series_title)}</title>
    <description>{escape(series_description)}</description>
    <link>{escape(feed_url)}</link>
    <atom:link href="{escape(feed_url)}" rel="self" type="application/rss+xml"/>
    <language>{SERIES_LANGUAGE}</language>
    <itunes:author>{escape(SERIES_AUTHOR)}</itunes:author>
    <itunes:owner><itunes:name>{escape(SERIES_AUTHOR)}</itunes:name></itunes:owner>
    <itunes:explicit>false</itunes:explicit>
    <itunes:image href="{escape(series_cover_url)}"/>
    <itunes:category text="{escape(category)}"/>
    <generator>castapod podcast agent</generator>
    {''.join(reversed(items_xml))}
  </channel>
</rss>
"""
    out_path.write_text(feed, encoding="utf-8")
    print(f"Wrote {out_path} ({len(items_xml)} episode(s))")
    return uploads


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes-dir", required=True, type=Path)
    parser.add_argument("--base-url", required=True, help="Public URL prefix files are uploaded under")
    parser.add_argument("--feed-url", required=True, help="Public URL the feed itself will be served from")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--series-title", default=SERIES_TITLE)
    parser.add_argument("--series-description", default=SERIES_DESCRIPTION)
    parser.add_argument("--category", default="Education")
    parser.add_argument("--guid-prefix", default="hidden-skeleton")
    args = parser.parse_args()
    for local, name in build_feed(args.episodes_dir, args.base_url, args.feed_url, args.out,
                                  series_title=args.series_title,
                                  series_description=args.series_description,
                                  category=args.category, guid_prefix=args.guid_prefix):
        print(f"upload {local} -> {name}")
