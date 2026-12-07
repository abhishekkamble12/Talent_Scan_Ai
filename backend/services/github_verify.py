import logging
import re
from dataclasses import dataclass
from typing import List, Optional

import httpx

from backend.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class GitHubProfile:
    username: str
    repo_count: int
    top_languages: List[str]
    last_commit_date: str
    stars_total: int
    profile_url: str


async def extract_github_username(url: str) -> Optional[str]:
    """Extract a GitHub username from a URL or resume text snippet."""
    m = re.search(r"github\.com/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


async def verify_github_profile(github_url: str) -> Optional[GitHubProfile]:
    """Fetch public repository metadata for a candidate's GitHub profile."""
    username = await extract_github_username(github_url)
    if not username:
        return None

    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_pat:
        headers["Authorization"] = f"token {settings.github_pat}"

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"https://api.github.com/users/{username}/repos",
                params={"sort": "updated", "per_page": 20, "type": "owner"},
                headers=headers,
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            repos = resp.json()

        if not isinstance(repos, list):
            return None

        lang_counts: dict = {}
        last_commit = ""
        stars = 0
        for repo in repos:
            lang = repo.get("language")
            if lang:
                lang_counts[lang] = lang_counts.get(lang, 0) + 1
            stars += int(repo.get("stargazers_count", 0) or 0)
            pushed = repo.get("pushed_at") or ""
            if pushed > last_commit:
                last_commit = pushed

        top_langs = sorted(lang_counts, key=lambda k: lang_counts[k], reverse=True)[:4]
        if len(repos) == 0:
            return None
        return GitHubProfile(
            username=username,
            repo_count=len(repos),
            top_languages=top_langs,
            last_commit_date=last_commit[:10],
            stars_total=stars,
            profile_url=f"https://github.com/{username}",
        )
    except Exception as exc:
        logger.warning(f"[GitHub] Verify failed for {username}: {exc}")
        return None
