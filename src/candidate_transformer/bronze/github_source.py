"""Bronze ingester: GitHub public profile via REST API.

We deliberately use the *public* REST endpoints (``/users/{login}``
and ``/users/{login}/repos``) so the pipeline runs without OAuth when
only public data is needed. Anonymous requests are rate-limited to
60/hour by GitHub; if we hit that, we degrade gracefully (return what
we have, mark the rest as unavailable).

Each GitHub URL yields one ``BronzeRecord`` with the union of user
profile + a flat list of repo languages.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

import requests

from . import BronzeRecord, Ingester

log = logging.getLogger(__name__)

GITHUB_USER_API = "https://api.github.com/users/{login}"
GITHUB_REPOS_API = "https://api.github.com/users/{login}/repos?per_page=100&sort=updated"

# Match github.com/<login> with optional trailing slash / extra path.
_GH_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/(?P<login>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}[A-Za-z0-9])?)/?(?:[#?].*)?$",
    re.IGNORECASE,
)


def parse_github_login(url: str) -> str | None:
    """Extract a GitHub login from a profile URL. Returns ``None`` if
    the URL is not a recognizable GitHub profile."""
    if not url:
        return None
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    # Only accept github.com (any subdomain).
    host = (parsed.hostname or "").lower()
    if host not in {"github.com", "www.github.com"}:
        return None
    path = parsed.path.strip("/")
    if not path:
        return None
    login = path.split("/")[0]
    if not login or login.lower() in {"orgs", "organizations", "search",
                                       "explore", "about", "pricing",
                                       "features", "security", "team",
                                       "enterprise", "topics", "trending",
                                       "collections", "events", "sponsors",
                                       "customer-stories", "readme", "press",
                                       "contact", "resources"}:
        return None
    return login


class GitHubIngester(Ingester):
    source_name = "github_api"

    def __init__(
        self,
        urls: list[str] | str | Path,
        token: str | None = None,
        timeout: float = 10.0,
        max_repos: int = 50,
    ):
        if isinstance(urls, (str, Path)):
            # Treat as a file path containing one URL per line.
            url_path = Path(urls)
            if url_path.exists():
                self.urls = [
                    line.strip()
                    for line in url_path.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
            else:
                # Single URL string.
                self.urls = [str(urls)]
        else:
            self.urls = list(urls)

        self.token = token
        self.timeout = timeout
        self.max_repos = max_repos

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/vnd.github+json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _ingest(self) -> Iterable[BronzeRecord]:
        for url in self.urls:
            login = parse_github_login(url)
            if not login:
                log.warning("could not parse GitHub login from %r — skipping", url)
                continue

            try:
                yield self._fetch_one(login, original_url=url)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else "?"
                if status == 404:
                    log.warning("GitHub user %s not found (404) — skipping", login)
                elif status == 403:
                    # Rate limit. Stop trying further URLs — they'll all fail.
                    log.error(
                        "GitHub API rate-limited (403) on %s — stopping GitHub source. "
                        "Set GITHUB_TOKEN to raise the limit.",
                        login,
                    )
                    return
                else:
                    log.warning(
                        "GitHub API HTTP %s for %s — skipping: %s",
                        status, login, exc,
                    )
            except requests.RequestException as exc:
                log.warning("GitHub fetch failed for %s — skipping: %s", login, exc)
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "unexpected error fetching GitHub user %s — skipping: %s",
                    login, exc,
                )

    def _fetch_one(self, login: str, original_url: str) -> BronzeRecord:
        warnings: list[str] = []
        headers = self._headers()

        user_resp = requests.get(
            GITHUB_USER_API.format(login=login),
            headers=headers,
            timeout=self.timeout,
        )
        user_resp.raise_for_status()
        user = user_resp.json()

        # Best-effort repos fetch — a failure here should not kill the record.
        repos: list[dict] = []
        try:
            repos_resp = requests.get(
                GITHUB_REPOS_API.format(login=login),
                headers=headers,
                timeout=self.timeout,
            )
            repos_resp.raise_for_status()
            repos = repos_resp.json() or []
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"repos fetch failed: {exc}")

        # Aggregate languages across the most-recently-updated N repos.
        languages: list[str] = []
        for repo in repos[: self.max_repos]:
            lang = repo.get("language")
            if lang and lang not in languages:
                languages.append(lang)

        # Sleep a tiny bit to be a polite API citizen.
        time.sleep(0.05)

        return BronzeRecord(
            source=self.source_name,
            source_id=f"github:{login}",
            raw={
                "login": login,
                "original_url": original_url,
                "name": user.get("name"),
                "bio": user.get("bio"),
                "company": user.get("company"),
                "location": user.get("location"),
                "blog": user.get("blog") or None,
                "html_url": user.get("html_url"),
                "followers": user.get("followers", 0),
                "public_repos": user.get("public_repos", 0),
                "languages": languages,
                "repos_sample": [
                    {
                        "name": r.get("name"),
                        "description": r.get("description"),
                        "language": r.get("language"),
                        "stars": r.get("stargazers_count", 0),
                    }
                    for r in repos[: self.max_repos]
                ],
            },
            warnings=warnings,
        )
