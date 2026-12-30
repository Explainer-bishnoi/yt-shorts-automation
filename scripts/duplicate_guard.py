"""Strict anti-duplicate guard and automatic uploaded/upcoming ledger tracker."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CAMPAIGN_PATH = ROOT / "config" / "weekly_campaign.json"
HISTORY_PATH = ROOT / "config" / "comics_history.json"
STORIES_CONFIG = ROOT / "config" / "comics_stories.json"
UPLOAD_LEDGER_PATH = ROOT / "config" / "upload_ledger.json"
UPLOAD_LOG_MD_PATH = ROOT / "config" / "UPLOAD_LOG.md"
BATCH_STORIES_DIR = ROOT / "shorts_batch_20261213" / "stories"


class DuplicateUploadError(RuntimeError):
    """Raised when a candidate Short matches an already-uploaded story, title, script, or YouTube video."""


def normalize_text(text: str) -> str:
    """Lowercase, strip hashtags/punctuation/whitespace for strict duplicate comparison."""
    s = (text or "").lower()
    s = re.sub(r"#\w+", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def compute_script_hash(story_or_meta: dict[str, Any]) -> str:
    """Return a stable SHA-256 fingerprint of a story's narration script."""
    script = story_or_meta.get("script")
    if isinstance(script, dict):
        parts = [
            str(script.get("hook", "")),
            str(script.get("backstory", "")),
            str(script.get("climax", "")),
            str(script.get("loop_cta", "")),
        ]
        joined = " ".join(parts)
    elif isinstance(script, str):
        joined = script
    else:
        # Fallback if a meta dict only stores packaging/description fields
        pkg = story_or_meta.get("packaging") or {}
        joined = " ".join([
            str(story_or_meta.get("story_id") or story_or_meta.get("id") or ""),
            str(story_or_meta.get("issue", "")),
            str(story_or_meta.get("title", "")),
            str(pkg.get("opening_text", "")),
        ])
    norm = normalize_text(joined)
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def _load_all_stories_map() -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    if STORIES_CONFIG.exists():
        for s in _load_json(STORIES_CONFIG, {}).get("stories", []):
            sid = s.get("id")
            if sid and sid not in by_id:
                by_id[sid] = s
    if BATCH_STORIES_DIR.exists():
        for p in sorted(BATCH_STORIES_DIR.glob("*.json")):
            if p.name.endswith("_meta.json"):
                continue
            s = _load_json(p, {})
            sid = s.get("id")
            if sid and sid not in by_id:
                by_id[sid] = s
    return by_id


def _collect_known_uploads() -> dict[str, Any]:
    """Collect every known uploaded story_id, normalized title, and script hash across all ledgers."""
    stories_by_id = _load_all_stories_map()
    story_ids: dict[str, str] = {}
    titles: dict[str, str] = {}
    script_hashes: dict[str, str] = {}
    video_ids: set[str] = set()

    def _register(
        sid: str | None,
        title: str | None,
        shash: str | None,
        source: str,
        vid: str | None = None,
    ) -> None:
        if sid:
            story_ids.setdefault(sid, source)
            st = stories_by_id.get(sid)
            if st:
                if not title:
                    title = st.get("title")
                if not shash:
                    shash = compute_script_hash(st)
        if title:
            nt = normalize_text(title)
            if nt:
                titles.setdefault(nt, source)
        if shash:
            script_hashes.setdefault(shash, source)
        if vid:
            video_ids.add(vid)

    # 1. weekly_campaign.json (runs + duplicate_runs)
    camp = _load_json(CAMPAIGN_PATH, {})
    for r in camp.get("runs", []):
        sid = r.get("story_id")
        ref = r.get("shorts_url") or r.get("video_id") or r.get("job_id") or "weekly_campaign.json"
        _register(sid, r.get("title"), r.get("script_hash"), f"weekly_campaign.runs ({ref})", r.get("video_id"))
    for r in camp.get("duplicate_runs", []):
        sid = r.get("story_id")
        ref = r.get("shorts_url") or r.get("video_id") or r.get("job_id") or "weekly_campaign.json"
        _register(sid, r.get("title"), r.get("script_hash"), f"weekly_campaign.duplicate_runs ({ref})", r.get("video_id"))

    # 2. comics_history.json
    hist = _load_json(HISTORY_PATH, {})
    for sid in hist.get("used_story_ids", []):
        _register(sid, None, None, f"comics_history.used_story_ids ({sid})")
    for t in hist.get("uploaded_titles", []):
        _register(None, t, None, f"comics_history.uploaded_titles ({t})")
    for h in hist.get("uploaded_script_hashes", []):
        _register(None, None, h, f"comics_history.uploaded_script_hashes ({h})")

    # 3. upload_ledger.json
    ledger = _load_json(UPLOAD_LEDGER_PATH, {})
    for item in ledger.get("uploaded", []):
        sid = item.get("story_id")
        ref = item.get("shorts_url") or item.get("video_id") or sid or "upload_ledger.json"
        _register(sid, item.get("title"), item.get("script_hash"), f"upload_ledger.json ({ref})", item.get("video_id"))

    return {
        "story_ids": story_ids,
        "titles": titles,
        "script_hashes": script_hashes,
        "video_ids": video_ids,
    }


def _check_live_youtube_titles(norm_title: str, max_items: int = 50) -> tuple[str | None, str]:
    """If OAuth token includes youtube.readonly, verify title isn't already live on the channel.

    Returns (matched_video_url_or_None, status_note).
    """
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import youtube_upload

        creds = youtube_upload.get_credentials(allow_interactive=False)
        scopes = set(creds.scopes or [])
        if "https://www.googleapis.com/auth/youtube.readonly" not in scopes:
            return None, "skipped (token lacks youtube.readonly scope)"

        from googleapiclient.discovery import build

        youtube_upload._wait_for_dns("www.googleapis.com")
        yt = build("youtube", "v3", credentials=creds)
        ch = yt.channels().list(part="contentDetails", mine=True).execute(num_retries=2)
        items = ch.get("items") or []
        if not items:
            return None, "skipped (no channel found)"
        uploads_pl = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl = yt.playlistItems().list(
            part="snippet",
            playlistId=uploads_pl,
            maxResults=min(50, max(1, max_items)),
        ).execute(num_retries=2)
        for it in pl.get("items") or []:
            sn = it.get("snippet") or {}
            yt_title = sn.get("title") or ""
            vid = (sn.get("resourceId") or {}).get("videoId") or ""
            if normalize_text(yt_title) == norm_title and norm_title:
                return f"https://youtube.com/shorts/{vid}", f"matched live YouTube video '{yt_title}'"
        return None, f"checked {len(pl.get('items') or [])} live channel uploads (no duplicate)"
    except Exception as exc:
        return None, f"skipped ({exc})"


def check_duplicate(
    story_id: str | None = None,
    title: str | None = None,
    script_hash: str | None = None,
    *,
    check_youtube: bool = True,
) -> dict[str, Any]:
    """Check whether a story_id, normalized title, or script_hash was already uploaded."""
    stories_by_id = _load_all_stories_map()
    if story_id and story_id in stories_by_id:
        st = stories_by_id[story_id]
        if not title:
            title = st.get("title")
        if not script_hash:
            script_hash = compute_script_hash(st)

    known = _collect_known_uploads()
    reasons: list[str] = []

    if story_id and story_id in known["story_ids"]:
        reasons.append(f"story_id '{story_id}' already recorded in {known['story_ids'][story_id]}")

    norm_t = normalize_text(title or "")
    if norm_t and norm_t in known["titles"]:
        reasons.append(f"title '{title}' matches already uploaded title in {known['titles'][norm_t]}")

    if script_hash and script_hash in known["script_hashes"]:
        reasons.append(f"script_hash '{script_hash}' matches already uploaded script in {known['script_hashes'][script_hash]}")

    yt_status = "disabled"
    if check_youtube and norm_t:
        yt_match, yt_status = _check_live_youtube_titles(norm_t)
        if yt_match:
            reasons.append(f"live YouTube duplicate: {yt_status} ({yt_match})")

    return {
        "is_duplicate": bool(reasons),
        "story_id": story_id,
        "title": title,
        "normalized_title": norm_t,
        "script_hash": script_hash,
        "reasons": reasons,
        "youtube_check": yt_status,
    }


def assert_not_duplicate(
    story_id: str | None = None,
    title: str | None = None,
    script_hash: str | None = None,
    *,
    check_youtube: bool = True,
) -> dict[str, Any]:
    """Raise DuplicateUploadError if ANY anti-duplicate check triggers."""
    res = check_duplicate(
        story_id=story_id,
        title=title,
        script_hash=script_hash,
        check_youtube=check_youtube,
    )
    if res["is_duplicate"]:
        joined = "; ".join(res["reasons"])
        raise DuplicateUploadError(f"DUPLICATE UPLOAD BLOCKED: {joined}")
    return res


def compute_upcoming_queue(limit: int = 15) -> list[dict[str, Any]]:
    """Rank the next unused Marvel stories in deterministic order using campaign rules."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import weekly_campaign

    cfg = weekly_campaign.load_campaign()
    all_stories = weekly_campaign._load_all_stories()
    stories_by_id = {s["id"]: s for _, s in all_stories}
    known = _collect_known_uploads()
    used_ids = set(known["story_ids"].keys())
    used_titles = set(known["titles"].keys())
    used_hashes = set(known["script_hashes"].keys())

    marvel_only = bool(cfg.get("marvel_only", True))
    pillar_rotation = bool(cfg.get("pillar_rotation", True))
    cooldown_n = int(cfg.get("recent_cooldown_runs", 4) or 4)
    pillar_scores = weekly_campaign._load_insights_scores()

    remaining: list[tuple[str, dict[str, Any]]] = []
    for path, s in all_stories:
        sid = s.get("id", "")
        if not sid or sid in used_ids:
            continue
        if marvel_only and str(s.get("universe", "")).lower() != "marvel":
            continue
        nt = normalize_text(s.get("title", ""))
        sh = compute_script_hash(s)
        if (nt and nt in used_titles) or (sh and sh in used_hashes):
            continue
        remaining.append((path, s))

    sim_runs = list(cfg.get("runs", []))
    queue: list[dict[str, Any]] = []
    while remaining and len(queue) < limit:
        recent_runs = sim_runs[-max(1, cooldown_n):] if sim_runs else []
        ranked = []
        for idx, (path, s) in enumerate(remaining):
            sc, pil, cd_hit = weekly_campaign._score_candidate(
                s, path, recent_runs, stories_by_id, pillar_scores, pillar_rotation
            )
            ranked.append((sc, -idx, path, s, pil, cd_hit))
        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best_score, _, chosen_path, chosen, chosen_pillar, _ = ranked[0]
        queue.append({
            "position": len(queue) + 1,
            "story_id": chosen["id"],
            "title": chosen.get("title"),
            "issue": chosen.get("issue"),
            "pillar": chosen_pillar,
            "universe": chosen.get("universe"),
            "script_hash": compute_script_hash(chosen),
            "selection_score": round(best_score, 2),
        })
        sim_runs.append({
            "story_id": chosen["id"],
            "issue": chosen.get("issue"),
            "pillar": chosen_pillar,
        })
        remaining = [(p, s) for p, s in remaining if s.get("id") != chosen["id"]]

    return queue


def sync_ledger_and_log(upcoming_limit: int = 15) -> dict[str, Any]:
    """Rebuild config/upload_ledger.json and config/UPLOAD_LOG.md from campaign + history."""
    stories_by_id = _load_all_stories_map()
    camp = _load_json(CAMPAIGN_PATH, {})
    hist = _load_json(HISTORY_PATH, {})

    uploaded_entries: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    for r in camp.get("runs", []):
        sid = r.get("story_id", "")
        vid = r.get("video_id") or ""
        st = stories_by_id.get(sid, {})
        key = (sid, vid)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        title = r.get("title") or st.get("title") or sid
        shash = r.get("script_hash") or (compute_script_hash(st) if st else "")
        uploaded_entries.append({
            "story_id": sid,
            "universe": r.get("universe") or st.get("universe"),
            "issue": r.get("issue") or st.get("issue"),
            "pillar": r.get("pillar") or st.get("pillar"),
            "title": title,
            "script_hash": shash,
            "video_id": r.get("video_id"),
            "shorts_url": r.get("shorts_url"),
            "uploaded_at": r.get("uploaded_at"),
            "reconciled": bool(r.get("reconciled", False)),
            "note": r.get("note"),
        })

    # Include any used_story_ids from comics_history.json that aren't in weekly_campaign.runs
    campaign_sids = {e["story_id"] for e in uploaded_entries}
    history_only_ids = [sid for sid in hist.get("used_story_ids", []) if sid not in campaign_sids]

    upcoming = compute_upcoming_queue(limit=upcoming_limit)
    now_iso = datetime.now(timezone.utc).isoformat()

    ledger = {
        "updated_at": now_iso,
        "campaign_id": camp.get("campaign_id"),
        "total_campaign_uploaded": len(uploaded_entries),
        "total_history_used_story_ids": len(hist.get("used_story_ids", [])),
        "upcoming_count": len(upcoming),
        "uploaded": uploaded_entries,
        "upcoming": upcoming,
        "history_only_story_ids_count": len(history_only_ids),
    }
    _atomic_write_text(UPLOAD_LEDGER_PATH, json.dumps(ledger, indent=2) + "\n")

    # Build clean human-readable Markdown log
    lines = [
        "# YouTube Shorts Upload Log & Upcoming Queue",
        "",
        f"_Auto-generated by `scripts/duplicate_guard.py` at `{now_iso}`._",
        "",
        "> **Anti-Duplicate Rule:** Any story ID, normalized title, or script hash listed in "
        "**Previously Uploaded** (or in `config/comics_history.json`) is strictly blocked from re-upload.",
        "",
        f"- **Campaign Uploads Recorded:** {len(uploaded_entries)}",
        f"- **Total Unique Story IDs Blocked (all-time):** {len(hist.get('used_story_ids', []))}",
        f"- **Next Queued Stories Shown:** {len(upcoming)}",
        "",
        "## Upcoming Queue (Next to Upload)",
        "",
        "| # | Story ID | Pillar | Issue | Title | Score |",
        "|---:|---|---|---|---|---:|",
    ]
    for item in upcoming:
        title_cell = (item.get("title") or "").replace("|", "\\|")
        issue_cell = (item.get("issue") or "").replace("|", "\\|")
        lines.append(
            f"| {item['position']} | `{item['story_id']}` | {item.get('pillar') or ''} | "
            f"{issue_cell} | {title_cell} | {item['selection_score']} |"
        )

    lines.extend([
        "",
        "## Previously Uploaded (Campaign Ledger — Newest First)",
        "",
        "| Uploaded At | Story ID | Issue | Pillar | Video / Link | Script Hash |",
        "|---|---|---|---|---|---|",
    ])
    for e in reversed(uploaded_entries):
        ts = (e.get("uploaded_at") or "")[:19].replace("T", " ")
        url = e.get("shorts_url")
        if url:
            link = f"[{e.get('video_id') or 'link'}]({url})"
        elif e.get("reconciled"):
            link = f"reconciled ({e.get('note') or 'already uploaded'})"
        else:
            link = "—"
        issue_cell = (e.get("issue") or "").replace("|", "\\|")
        lines.append(
            f"| {ts} | `{e['story_id']}` | {issue_cell} | {e.get('pillar') or ''} | "
            f"{link} | `{e.get('script_hash') or ''}` |"
        )

    lines.append("")
    _atomic_write_text(UPLOAD_LOG_MD_PATH, "\n".join(lines))
    return ledger


def main() -> None:
    parser = argparse.ArgumentParser(description="Anti-duplicate guard & upload/upcoming tracker")
    parser.add_argument("--check-story", help="Check if a story_id is already uploaded")
    parser.add_argument("--check-meta", help="Check if a *_meta.json is a duplicate before upload")
    parser.add_argument("--no-youtube", action="store_true", help="Skip live YouTube channel check")
    parser.add_argument("--sync", action="store_true", help="Rebuild upload_ledger.json and UPLOAD_LOG.md")
    parser.add_argument("--upcoming", type=int, default=15, help="Number of upcoming stories to include")
    args = parser.parse_args()

    if args.sync:
        ledger = sync_ledger_and_log(upcoming_limit=args.upcoming)
        print(json.dumps({
            "status": "synced",
            "upload_ledger": str(UPLOAD_LEDGER_PATH),
            "upload_log_md": str(UPLOAD_LOG_MD_PATH),
            "total_campaign_uploaded": ledger["total_campaign_uploaded"],
            "upcoming_count": ledger["upcoming_count"],
            "next_story": ledger["upcoming"][0]["story_id"] if ledger["upcoming"] else None,
        }, indent=2))
        return

    if args.check_meta:
        mp = Path(args.check_meta)
        if not mp.is_absolute():
            mp = ROOT / mp
        meta = json.loads(mp.read_text(encoding="utf-8"))
        res = check_duplicate(
            story_id=meta.get("story_id"),
            title=meta.get("title"),
            script_hash=meta.get("script_hash") or compute_script_hash(meta),
            check_youtube=not args.no_youtube,
        )
        print(json.dumps(res, indent=2))
        sys.exit(2 if res["is_duplicate"] else 0)

    if args.check_story:
        res = check_duplicate(
            story_id=args.check_story,
            check_youtube=not args.no_youtube,
        )
        print(json.dumps(res, indent=2))
        sys.exit(2 if res["is_duplicate"] else 0)

    parser.print_help()


if __name__ == "__main__":
    main()
