#!/usr/bin/env python3
"""Generate the recipe show's RSS feed — one 'season' per recipe, one 'episode' per section
(Overview, Ingredients, Prep Process, ...), so a podcast app groups a recipe's sections
together and lets the listener jump straight to e.g. Ingredients.

Each recipe folder under --recipes-dir may contain multiple finalized mp3s (one per section
that passed QA); track/title/album tags (already embedded by production_server.py) are read
back via ffprobe rather than re-deriving them from filenames, so this stays decoupled from the
exact naming scheme used to write them.
"""

import argparse
import json
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

SERIES_AUTHOR = "Perryn"
SERIES_LANGUAGE = "en-us"


def rfc822(dt: datetime) -> str:
    return dt.strftime("%a, %d %b %Y %H:%M:%S %z")


def ffprobe_tags(mp3_path: Path):
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format_tags=title,album,comment",
         "-of", "json", str(mp3_path)],
        capture_output=True, text=True, timeout=30,
    )
    tags = json.loads(r.stdout).get("format", {}).get("tags", {}) if r.stdout else {}
    return {k.lower(): v for k, v in tags.items()}


def build_recipe_feed(recipes_dir: Path, base_url: str, feed_url: str, out_path: Path,
                       series_title: str, series_description: str,
                       category: str = "Food", guid_prefix: str = "kitchen-ch0"):
    """Write the feed; return [(local file, file name)] to upload under base_url."""
    uploads = []
    season_map = {}
    season_map_path = recipes_dir / "season_map.json"
    if season_map_path.exists():
        season_map = json.loads(season_map_path.read_text())

    items = []
    cover_url = ""
    mtn = timezone(timedelta(hours=-6))

    for rd in sorted(recipes_dir.iterdir()):
        if not rd.is_dir():
            continue
        slug = rd.name
        season = season_map.get(slug)
        if season is None:
            continue
        cover_files = list(rd.glob("*cover*.png"))
        rd_cover_url = f"{base_url}/{cover_files[0].name}" if cover_files else ""
        if rd_cover_url:
            cover_url = rd_cover_url
            uploads.append((cover_files[0], cover_files[0].name))

        for mp3_path in sorted(rd.glob("*_final.mp3")):
            tags = ffprobe_tags(mp3_path)
            title = tags.get("title", mp3_path.stem)
            recipe_name = tags.get("album", slug)
            description = tags.get("comment", title)
            try:
                import soundfile as sf
                info = sf.info(str(mp3_path))
                duration_s = int(info.frames / info.samplerate)
            except Exception:
                duration_s = 0
            h, rem = divmod(duration_s, 3600)
            m, s = divmod(rem, 60)
            duration_str = f"{h:02d}:{m:02d}:{s:02d}"

            # Episode number within the season == order the section mp3s sort in (matches
            # the NN_ prefix production_server.py writes into the filename).
            episode_num = sorted(rd.glob("*_final.mp3")).index(mp3_path) + 1
            uploads.append((mp3_path, mp3_path.name))
            pub_date = datetime.fromtimestamp(mp3_path.stat().st_mtime, tz=mtn)
            guid = f"{guid_prefix}-s{season}e{episode_num}-{slug}"

            items.append(f"""
    <item>
      <title>{escape(title)}</title>
      <description>{escape(description)}</description>
      <itunes:summary>{escape(description)}</itunes:summary>
      <pubDate>{rfc822(pub_date)}</pubDate>
      <guid isPermaLink="false">{guid}</guid>
      <enclosure url="{escape(base_url + '/' + mp3_path.name)}" length="{mp3_path.stat().st_size}" type="audio/mpeg"/>
      <itunes:image href="{escape(rd_cover_url)}"/>
      <itunes:duration>{duration_str}</itunes:duration>
      <itunes:season>{season}</itunes:season>
      <itunes:episode>{episode_num}</itunes:episode>
      <itunes:episodeType>full</itunes:episodeType>
      <itunes:explicit>false</itunes:explicit>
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
    <itunes:explicit>false</itunes:explicit>
    <itunes:image href="{escape(cover_url)}"/>
    <itunes:category text="{escape(category)}"/>
    <itunes:type>episodic</itunes:type>
    <generator>castapod podcast agent</generator>
    {''.join(items)}
  </channel>
</rss>
"""
    out_path.write_text(feed, encoding="utf-8")
    print(f"Wrote {out_path} ({len(items)} item(s) across {len(season_map)} recipe(s))")
    return uploads


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipes-dir", required=True, type=Path)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--feed-url", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--series-title", required=True)
    parser.add_argument("--series-description", required=True)
    parser.add_argument("--category", default="Food")
    parser.add_argument("--guid-prefix", default="kitchen-ch0")
    args = parser.parse_args()
    build_recipe_feed(args.recipes_dir, args.base_url, args.feed_url, args.out,
                       args.series_title, args.series_description,
                       args.category, args.guid_prefix)
