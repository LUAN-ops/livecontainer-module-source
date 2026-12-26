#!/usr/bin/env python3
"""Generate/update the LiveContainer module source.

Same pattern as the curated IPA source, but for LiveContainer modules
(tweaks: .dylib / .deb plugins imported on LiveContainer's Modules page
instead of installable apps). Every run:

  - checks each already-added module for a newer GitHub release;
  - discovers at most ONE new high-star module per category per day,
    verifying the release asset (.dylib preferred, else .deb) is
    reachable before adding it. Unverified candidates are recorded in
    data/registry.json and skipped -- never added to fill a quota.

Outputs:
  - source.json  (name/subtitle/description + modules[]; the same list
    is mirrored under tweaks[] for tools that read that key, and apps[]
    stays empty because modules are not installable apps)
  - README.md    (human-readable catalog grouped by category, with
    direct download links; download the file, then import it on
    LiveContainer's Modules page and sign it there)

Standard library only. GITHUB_TOKEN env raises API rate limits.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SOURCE_PATH = os.path.join(ROOT, "source.json")
REGISTRY_PATH = os.path.join(ROOT, "data", "registry.json")
README_PATH = os.path.join(ROOT, "README.md")

SOURCE_NAME = "精选 LiveContainer 模块源"
SOURCE_IDENTIFIER = "com.luan-ops.livecontainer-modules"
SOURCE_SUBTITLE = "每天精选各分类一个高星 LiveContainer 模块"
SOURCE_DESCRIPTION = (
    "每天精选各分类一个高星 LiveContainer 模块（dylib 插件），自动校验后分类收录。"
    "覆盖界面美化、功能增强、去广告、媒体下载、社交增强、系统工具等分类；"
    "只收录 GitHub 上星星较多、近期仍在维护、且在 Releases 提供现成 dylib/deb 的开源项目。"
    "每个模块加入前都会核实下载地址可达，校验不通过的不收录、不凑数。"
    "已收录模块每天自动检查新版。下载模块文件后，在 LiveContainer「模块」页导入并签名即可使用。"
    "本源不托管、不转存模块文件，下载直连各项目官方发布地址；注入插件有风险，导入前请自行确认来源可信。"
)

MAX_NEW_PER_CATEGORY = 1
MAX_CANDIDATES_PER_CATEGORY = 15
MIN_STARS = 50
MAX_MODULE_BYTES = 200 * 1024 * 1024
MAX_PUSH_AGE_DAYS = 730

SEED_REPOS = [
    "HHYWYH/LC-Source-Browser",
]

# (category key, chinese label, [search queries])
CATEGORY_QUERIES = [
    ("ui", "界面美化", ["livecontainer tweak theme stars:>50", "ios tweak ui dylib stars:>100"]),
    ("feature", "功能增强", ["livecontainer module stars:>50", "livecontainer tweak stars:>50"]),
    ("adblock", "去广告", ["ios tweak adblock dylib stars:>50", "livecontainer adblock stars:>20"]),
    ("media", "媒体下载", ["ios tweak download dylib stars:>50", "livecontainer media tweak stars:>20"]),
    ("social", "社交增强", ["ios tweak social dylib stars:>50", "livecontainer social tweak stars:>20"]),
    ("utility", "系统工具", ["topic:livecontainer stars:>50", "ios tweak utility dylib stars:>100"]),
]

USER_AGENT = "livecontainer-module-source/1.0 (+https://github.com/LUAN-ops/livecontainer-module-source)"
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def http_request(url, method="GET", headers=None, timeout=30):
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, method=method, headers=hdrs)
    return urllib.request.urlopen(req, timeout=timeout)


def github_api(path):
    headers = {"Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    with http_request(f"https://api.github.com{path}", headers=headers) as resp:
        return json.loads(resp.read().decode("utf-8"))


def head_ok(url):
    try:
        with http_request(url, method="HEAD") as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def latest_module_asset(repo_full_name):
    """Return (release, asset) for newest release shipping .dylib/.deb."""
    try:
        release = github_api(f"/repos/{repo_full_name}/releases/latest")
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise
        return None, None
    assets = [
        a
        for a in release.get("assets", [])
        if a.get("name", "").lower().endswith((".dylib", ".deb"))
        and a.get("browser_download_url")
    ]
    if not assets:
        return release, None
    # Prefer .dylib (LiveContainer imports it directly), then shortest name.
    assets.sort(key=lambda a: (not a["name"].lower().endswith(".dylib"), len(a["name"])))
    return release, assets[0]


def version_of(release, asset):
    tag = (release.get("tag_name") or "").lstrip("vV")
    m = re.search(r"(\d+(?:\.\d+)+)", asset.get("name", ""))
    return tag or (m.group(1) if m else "1.0")


def build_module(repo, release, asset, category, label):
    owner = repo["owner"]["login"]
    stars = repo.get("stargazers_count", 0)
    return {
        "name": repo["name"],
        "bundleIdentifier": f"github.{repo['full_name'].lower().replace('/', '.')}",
        "developerName": owner,
        "subtitle": f"{label} · GitHub 开源 ★{stars}",
        "localizedDescription": (
            f"{(repo.get('description') or '').strip()}\n\n"
            f"开源项目：https://github.com/{repo['full_name']}（★{stars}）。"
            "下载模块文件后，在 LiveContainer「模块」页导入并签名即可使用。"
            "本源只收录链接、不转存文件，导入前请自行确认来源可信。"
        ).strip(),
        "iconURL": f"https://github.com/{owner}.png?size=256",
        "category": category,
        "categoryLabel": label,
        "repo": repo["full_name"],
        "stars": stars,
        "version": version_of(release, asset),
        "date": release.get("published_at") or release.get("created_at"),
        "downloadURL": asset["browser_download_url"],
        "size": asset.get("size"),
        "fileType": "dylib" if asset["name"].lower().endswith(".dylib") else "deb",
    }


def update_existing(source, registry):
    by_repo = {m.get("repo"): m for m in source["modules"]}
    for repo_name in list(registry.get("modules", {})):
        module = by_repo.get(repo_name)
        if module is None:
            continue
        try:
            release, asset = latest_module_asset(repo_name)
        except urllib.error.HTTPError as exc:
            print(f"warning: update check {repo_name} HTTP {exc.code}", file=sys.stderr)
            continue
        if not asset or asset["browser_download_url"] == module.get("downloadURL"):
            continue
        if not head_ok(asset["browser_download_url"]):
            print(f"warning: {repo_name} new asset unreachable, skipped")
            continue
        module["version"] = version_of(release, asset)
        module["date"] = release.get("published_at") or release.get("created_at")
        module["downloadURL"] = asset["browser_download_url"]
        module["size"] = asset.get("size")
        module["fileType"] = "dylib" if asset["name"].lower().endswith(".dylib") else "deb"
        print(f"updated {module['name']} ({repo_name}) to {module['version']}")


def seen_repos(registry):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    seen = {
        name
        for name, rec in registry.get("rejected", {}).items()
        if rec.get("date", "") >= cutoff
    }
    seen |= set(registry.get("modules", {}))
    return seen


def category_candidates(registry, category, queries):
    seen = seen_repos(registry)
    if category == "utility":
        for full_name in SEED_REPOS:
            if full_name in seen:
                continue
            try:
                yield github_api(f"/repos/{full_name}")
            except urllib.error.HTTPError as exc:
                print(f"warning: seed {full_name} HTTP {exc.code}", file=sys.stderr)
    yielded = set()
    for query in queries:
        q = urllib.parse.quote(query)
        try:
            result = github_api(
                f"/search/repositories?q={q}&sort=stars&order=desc&per_page=30"
            )
        except urllib.error.HTTPError as exc:
            print(f"warning: search '{query}' HTTP {exc.code}", file=sys.stderr)
            continue
        for repo in result.get("items", []):
            full_name = repo.get("full_name")
            if not full_name or full_name in seen or full_name in yielded:
                continue
            yielded.add(full_name)
            yield repo


def repo_passes_basic_checks(repo):
    if repo.get("archived") or repo.get("fork"):
        return "archived or fork"
    if repo.get("stargazers_count", 0) < MIN_STARS and repo.get("full_name") not in SEED_REPOS:
        return "below star threshold"
    try:
        pushed_dt = datetime.strptime(repo.get("pushed_at") or "", "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return "unknown push date"
    if datetime.now(timezone.utc) - pushed_dt > timedelta(days=MAX_PUSH_AGE_DAYS):
        return "not pushed recently"
    return None


def discover_new_modules(source, registry):
    """Add at most one verified new module per category."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    total_added = 0
    for category, label, queries in CATEGORY_QUERIES:
        added = checked = 0
        for repo in category_candidates(registry, category, queries):
            if added >= MAX_NEW_PER_CATEGORY or checked >= MAX_CANDIDATES_PER_CATEGORY:
                break
            full_name = repo["full_name"]
            if full_name in registry.get("modules", {}):
                continue
            if full_name in registry.get("rejected", {}) and full_name not in SEED_REPOS:
                continue
            checked += 1
            reason = repo_passes_basic_checks(repo)
            release = asset = None
            if reason is None:
                try:
                    release, asset = latest_module_asset(full_name)
                except urllib.error.HTTPError as exc:
                    print(f"warning: rate-limited at {full_name} (HTTP {exc.code})", file=sys.stderr)
                    return total_added
                if not asset:
                    reason = "no .dylib/.deb asset in latest release"
                elif not asset.get("size") or asset["size"] > MAX_MODULE_BYTES:
                    reason = "asset size missing or too large"
                elif not head_ok(asset["browser_download_url"]):
                    reason = "asset download unreachable"
            if reason is not None:
                registry.setdefault("rejected", {})[full_name] = {"reason": reason, "date": today}
                print(f"skip [{label}] {full_name}: {reason}")
                continue
            module = build_module(repo, release, asset, category, label)
            source["modules"].append(module)
            registry.setdefault("modules", {})[full_name] = {"category": category, "added": today}
            added += 1
            total_added += 1
            print(f"added [{label}] {module['name']} ({full_name}, ★{module['stars']}) {module['version']}")
        print(f"category {label}: checked {checked}, added {added}")
    print(f"discovery total added: {total_added}")
    return total_added


def write_readme(source):
    lines = [
        f"# {SOURCE_NAME}",
        "",
        SOURCE_DESCRIPTION,
        "",
        "## 使用方法",
        "",
        "1. 在下表点模块的「下载」链接，下载 `.dylib`（或 `.deb`）文件到手机。",
        "2. 打开 LiveContainer →「模块」页 → 导入该文件（全局或指定应用）。",
        "3. 点签名（Sign）完成签名后重启目标应用生效。",
        "",
        "机器可读清单：[`source.json`](source.json)（`modules` 数组）。",
        "每天北京时间 11:17 左右由 GitHub Actions 自动更新（可能延迟数小时）。",
        "",
    ]
    labels = {key: label for key, label, _ in CATEGORY_QUERIES}
    for category, label, _queries in CATEGORY_QUERIES:
        mods = [m for m in source["modules"] if m.get("category") == category]
        lines.append(f"## {label}")
        lines.append("")
        if not mods:
            lines.append("（暂无，等待自动收录）")
            lines.append("")
            continue
        lines.append("| 模块 | 版本 | 星星 | 类型 | 下载 | 项目 |")
        lines.append("|---|---|---|---|---|---|")
        for m in sorted(mods, key=lambda x: -x.get("stars", 0)):
            lines.append(
                f"| {m['name']} | {m['version']} | ★{m.get('stars', 0)} | {m.get('fileType', '')} "
                f"| [下载]({m['downloadURL']}) | [GitHub](https://github.com/{m['repo']}) |"
            )
        lines.append("")
    with open(README_PATH, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def main():
    source = load_json(SOURCE_PATH, {"modules": []})
    source["name"] = SOURCE_NAME
    source["identifier"] = SOURCE_IDENTIFIER
    source["subtitle"] = SOURCE_SUBTITLE
    source["description"] = SOURCE_DESCRIPTION
    source.setdefault("modules", [])
    registry = load_json(REGISTRY_PATH, {"modules": {}, "rejected": {}})

    try:
        update_existing(source, registry)
        discover_new_modules(source, registry)
    except urllib.error.HTTPError as exc:
        print(f"warning: GitHub API HTTP {exc.code}, discovery skipped", file=sys.stderr)

    order = {key: i for i, (key, _l, _q) in enumerate(CATEGORY_QUERIES)}
    source["modules"].sort(key=lambda m: (order.get(m.get("category"), 99), -m.get("stars", 0)))
    source["tweaks"] = source["modules"]
    source["apps"] = []
    save_json(SOURCE_PATH, source)
    save_json(REGISTRY_PATH, registry)
    write_readme(source)
    print(f"wrote {SOURCE_PATH} ({len(source['modules'])} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
