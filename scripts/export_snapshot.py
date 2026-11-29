#!/usr/bin/env python3
"""
2026 九合一選舉預測｜結算結果靜態 HTML 快照匯出工具（方式 B）

用途：
  從 Firebase Firestore 讀取指定賽局的開票結果與所有玩家預測，
  計算最終分數與排名後，產出一份「完全離線、零外部依賴」的單檔 .html 快照。
  可直接雙擊打開、分享給朋友，或放進 repo 的 `snapshots/` 推上 GitHub Pages 永久保存！

使用範例：
  # 1. 列出目前 Firestore 裡所有賽局與 ID
  python3 scripts/export_snapshot.py --list-games

  # 2. 匯出指定賽局成獨立 HTML 快照（預設存至 snapshots/<game_id>.html）
  python3 scripts/export_snapshot.py --game-id <賽局ID>

  # 3. 自訂輸出檔名
  python3 scripts/export_snapshot.py --game-id <賽局ID> --out snapshots/2026-official.html
"""

from __future__ import annotations

import argparse
import html
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# 匯入同目錄的 sync_firestore.py
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sync_firestore import (  # noqa: E402
    CANDIDATES_META,
    DEFAULT_PROJECT_ID,
    OFFICIAL_DOC_PATH,
    SIM_DOC_PATH,
    FirestoreRestClient,
    resolve_key_path,
)

CITY_LABELS: dict[str, str] = {
    "taipei": "台北市市長",
    "new-taipei": "新北市市長",
    "taichung": "台中市市長",
    "tainan": "台南市市長",
    "kaohsiung": "高雄市市長",
    "hsinchu": "新竹市市長",
    "taoyuan-c1": "特別題：桃園市議員第1選區（王妃）",
}

MAX_TOTAL_SCORE = 660  # 6 縣市長 × 100 + 桃園區特別題 60
TAIPEI_TZ = timezone(timedelta(hours=8))


def format_taipei_time(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone(TAIPEI_TZ).strftime("%Y/%m/%d %H:%M")
    except ValueError:
        return str(iso_str)


def resolve_game_results(
    client: FirestoreRestClient, game: dict[str, Any]
) -> dict[str, Any]:
    """依賽局設定決定最終使用的開票結果資料。"""
    settled_res = game.get("settledResults")
    if isinstance(settled_res, dict) and settled_res.get("cities"):
        return settled_res

    manual_res = game.get("testResults")
    if isinstance(manual_res, dict) and manual_res.get("cities"):
        return manual_res

    source = game.get("resultSource")
    if not source:
        if game.get("type") == "official":
            source = "official_db"
        elif game.get("useLiveSim"):
            source = "sim_db"
        else:
            source = "manual"

    if source == "official_db":
        return client.read_document(OFFICIAL_DOC_PATH) or {"cities": {}}
    if source == "sim_db":
        return client.read_document(SIM_DOC_PATH) or {"cities": {}}
    return {"cities": {}}


def calculate_city_score(
    city_id: str,
    pred_city: dict[str, Any] | None,
    actual_city: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not pred_city or not actual_city or not actual_city.get("winnerId"):
        return None

    meta = CANDIDATES_META[city_id]
    actual_winner = actual_city.get("winnerId")
    pred_winner = pred_city.get("winnerId")
    winner_hit = pred_winner == actual_winner

    if meta["type"] == "yesno":
        pts = 60.0 if winner_hit else 0.0
        return {
            "winnerHit": winner_hit,
            "winnerPoints": pts,
            "accuracyPoints": 0.0,
            "errorSum": 0.0,
            "totalPoints": pts,
        }

    pred_share = float(pred_city.get("winnerShare") or 0.0)
    actual_share = float(actual_city.get("winnerShare") or 0.0)
    diff = round(abs(pred_share - actual_share), 1)

    if not winner_hit:
        return {
            "winnerHit": False,
            "winnerPoints": 0.0,
            "accuracyPoints": 0.0,
            "errorSum": 0.0,
            "totalPoints": 0.0,
            "predShare": pred_share,
            "actualShare": actual_share,
            "diff": diff,
        }

    winner_pts = 40.0
    acc_pts = round(max(0.0, 60.0 - diff * 4.0), 1)
    total_pts = round(winner_pts + acc_pts, 1)
    return {
        "winnerHit": True,
        "winnerPoints": winner_pts,
        "accuracyPoints": acc_pts,
        "errorSum": diff,
        "totalPoints": total_pts,
        "predShare": pred_share,
        "actualShare": actual_share,
        "diff": diff,
    }


def calculate_player_summary(
    pred: dict[str, Any], actual_results: dict[str, Any]
) -> dict[str, Any]:
    total_score = 0.0
    total_error = 0.0
    winner_hits = 0
    scored_cities = 0
    breakdown: dict[str, dict[str, Any]] = {}

    pred_cities = pred.get("cities") or {}
    actual_cities = actual_results.get("cities") or {}

    for city_id in CANDIDATES_META:
        res = calculate_city_score(city_id, pred_cities.get(city_id), actual_cities.get(city_id))
        if res is not None:
            scored_cities += 1
            total_score += res["totalPoints"]
            total_error += res["errorSum"]
            if res["winnerHit"]:
                winner_hits += 1
            breakdown[city_id] = res

    return {
        "scoredCities": scored_cities,
        "totalScore": round(total_score, 1),
        "totalError": round(total_error, 1),
        "winnerHits": winner_hits,
        "breakdown": breakdown,
    }


def get_candidate_name(city_id: str, cand_id: str | None) -> str:
    if not cand_id:
        return "未選擇"
    if CANDIDATES_META[city_id]["type"] == "yesno":
        return "會當選" if cand_id == "yes" else "不會當選"
    for c in CANDIDATES_META[city_id]["candidates"]:
        if c["id"] == cand_id:
            return c["name"]
    return str(cand_id)


def render_snapshot_html(
    game: dict[str, Any],
    predictions: list[dict[str, Any]],
    actual_results: dict[str, Any],
) -> str:
    e = html.escape
    game_title = e(str(game.get("title") or game.get("id") or "2026 選舉預測"))
    game_type_label = "正式賽局" if game.get("type") == "official" else "測試賽局"
    exported_at = datetime.now(TAIPEI_TZ).strftime("%Y/%m/%d %H:%M")
    results_updated = format_taipei_time(actual_results.get("updatedAt"))
    progress = actual_results.get("countingProgress")
    progress_str = f"｜開票進度 {progress}%" if isinstance(progress, (int, float)) else ""

    # 1. 計算與排序排行榜
    ranked = [
        {"pred": p, "summary": calculate_player_summary(p, actual_results)}
        for p in predictions
    ]
    ranked.sort(
        key=lambda item: (
            -item["summary"]["totalScore"],
            -item["summary"]["winnerHits"],
            item["summary"]["totalError"],
            str(item["pred"].get("nickname") or ""),
        )
    )

    # 計算並列名次
    ranks: list[int] = []
    for idx, item in enumerate(ranked):
        if idx == 0:
            ranks.append(1)
        else:
            prev = ranked[idx - 1]["summary"]
            curr = item["summary"]
            if (
                prev["totalScore"] == curr["totalScore"]
                and prev["winnerHits"] == curr["winnerHits"]
                and prev["totalError"] == curr["totalError"]
            ):
                ranks.append(ranks[-1])
            else:
                ranks.append(idx + 1)

    # 2. 產生「最終開票結果」卡片 HTML
    actual_cities = actual_results.get("cities") or {}
    result_cards_html: list[str] = []
    for city_id, meta in CANDIDATES_META.items():
        city_label = e(CITY_LABELS[city_id])
        city_res = actual_cities.get(city_id) or {}
        winner_id = city_res.get("winnerId")
        cands = city_res.get("candidates") or []

        if not winner_id:
            result_cards_html.append(
                f"""
                <div class="result-card">
                  <div class="result-city">{city_label}</div>
                  <div class="muted">尚未開票</div>
                </div>
                """
            )
            continue

        if meta["type"] == "yesno":
            headline = "會當選" if winner_id == "yes" else "不會當選"
            rank_num = city_res.get("targetRank")
            t_votes = city_res.get("targetVotes")
            t_share = city_res.get("targetShare")
            sub = (
                f"12號王妃：第 {rank_num} 名｜{t_share}%（{int(t_votes):,} 票）"
                if rank_num is not None and t_votes is not None
                else ""
            )
        else:
            headline = e(get_candidate_name(city_id, winner_id))
            w_share = city_res.get("winnerShare")
            w_votes = city_res.get("winnerVotes")
            sub = f"得票率 {w_share}%（{int(w_votes):,} 票）" if w_votes else f"得票率 {w_share}%"

        # 展開全部候選人清單
        detail_rows: list[str] = []
        seats = int(meta.get("seats") or 1)
        for idx_c, c in enumerate(cands, start=1):
            is_target = meta["type"] == "yesno" and c.get("id") == meta.get("targetCandidateId")
            row_cls = "cand-row is-target" if is_target else "cand-row"
            mark = "◎ " if c.get("elected") else ""
            detail_rows.append(
                f'<div class="{row_cls}">'
                f'<span>#{idx_c} {e(mark + str(c.get("name", "")))}</span>'
                f'<strong>{c.get("share", 0)}%（{int(c.get("votes", 0)):,} 票）</strong>'
                f"</div>"
            )
            if meta["type"] == "yesno" and idx_c == seats and len(cands) > seats:
                detail_rows.append('<div class="cutoff-line">── 以上前 12 名當選門檻 ──</div>')

        details_block = (
            f"""
            <details class="cand-details">
              <summary>查看全部候選人得票（{len(cands)} 人）</summary>
              <div class="cand-list">{''.join(detail_rows)}</div>
            </details>
            """
            if detail_rows
            else ""
        )

        result_cards_html.append(
            f"""
            <div class="result-card is-opened">
              <div class="result-city">{city_label}</div>
              <div class="result-winner">{headline}</div>
              <div class="result-sub">{e(sub)}</div>
              {details_block}
            </div>
            """
        )

    # 3. 產生「最終排行榜＋每位玩家可展開明細」HTML
    player_rows_html: list[str] = []
    for item, rank in zip(ranked, ranks):
        pred = item["pred"]
        summary = item["summary"]
        nick = e(str(pred.get("nickname") or "匿名玩家"))
        score = summary["totalScore"]
        bar_pct = max(0.0, min(100.0, (score / MAX_TOTAL_SCORE) * 100.0))
        medal = "🥇 " if rank == 1 else "🥈 " if rank == 2 else "🥉 " if rank == 3 else ""

        # 每位玩家 7 區逐項明細
        pred_cities = pred.get("cities") or {}
        breakdown_items: list[str] = []
        for city_id, meta in CANDIDATES_META.items():
            c_label = e(CITY_LABELS[city_id])
            p_city = pred_cities.get(city_id) or {}
            a_city = actual_cities.get(city_id) or {}
            res = summary["breakdown"].get(city_id)

            p_name = e(get_candidate_name(city_id, p_city.get("winnerId")))
            if meta["type"] == "yesno":
                p_text = p_name
                a_text = e(get_candidate_name(city_id, a_city.get("winnerId"))) if a_city.get("winnerId") else "尚未開票"
            else:
                p_text = f"{p_name}（{p_city.get('winnerShare', 0)}%）"
                a_text = (
                    f"{e(get_candidate_name(city_id, a_city.get('winnerId')))}（{a_city.get('winnerShare', 0)}%）"
                    if a_city.get("winnerId")
                    else "尚未開票"
                )

            if res:
                if res["winnerHit"]:
                    badge_cls = "tag-hit"
                    badge_txt = (
                        f"預測成功｜+{res['totalPoints']} 分"
                        if meta["type"] == "yesno"
                        else f"命中｜誤差 {res['errorSum']}%｜+{res['totalPoints']} 分"
                    )
                else:
                    badge_cls = "tag-miss"
                    badge_txt = "未中｜0 分"
            else:
                badge_cls = "tag-pending"
                badge_txt = "尚未開票"

            breakdown_items.append(
                f"""
                <div class="detail-item">
                  <div class="detail-top">
                    <strong>{c_label}</strong>
                    <span class="tag {badge_cls}">{e(badge_txt)}</span>
                  </div>
                  <div class="detail-line">玩家預測：{p_text}</div>
                  <div class="detail-line">實際結果：{a_text}</div>
                </div>
                """
            )

        player_rows_html.append(
            f"""
            <details class="player-row">
              <summary class="player-summary">
                <div class="player-head">
                  <span class="player-rank">#{rank}</span>
                  <span class="player-name">{medal}{nick}</span>
                  <span class="player-score">{score} 分</span>
                </div>
                <div class="bar-track" aria-hidden="true">
                  <div class="bar-fill" style="width:{bar_pct:.1f}%"></div>
                </div>
                <div class="player-meta">
                  <span>命中 {summary['winnerHits']}/{summary['scoredCities']} 題｜命中誤差 ±{summary['totalError']}%</span>
                  <span class="expand-hint">點擊展開明細 ▾</span>
                </div>
              </summary>
              <div class="player-details-grid">
                {''.join(breakdown_items)}
              </div>
            </details>
            """
        )

    if not player_rows_html:
        player_rows_html.append('<div class="empty-box">本賽局沒有任何玩家預測紀錄。</div>')

    return f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{game_title}｜2026 九合一選舉預測結算快照</title>
  <style>
    :root {{
      --yellow: #ffe26a;
      --yellow-soft: #fff9e3;
      --navy: #243b5a;
      --gold: #e5b800;
      --bg: #fdfcf7;
      --surface: #ffffff;
      --muted-bg: #f8f7f1;
      --border: #e8e2ce;
      --text: #1f2937;
      --text-muted: #5a6578;
      --hit: #166534;
      --hit-bg: #dcfce7;
      --miss: #991b1b;
      --miss-bg: #fee2e2;
      --radius: 14px;
    }}
    *, *::before, *::after {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC", "PingFang TC", sans-serif;
      line-height: 1.5;
      color: var(--text);
      background: var(--bg);
    }}
    .container {{
      width: min(960px, 100% - 1.5rem);
      margin-inline: auto;
    }}
    header {{
      background: linear-gradient(135deg, #fff5be 0%, #ffe67a 100%);
      color: var(--navy);
      padding-block: 1.25rem;
      border-block-end: 2px solid #ecd56e;
    }}
    .eyebrow {{
      margin: 0 0 0.2rem;
      font-size: 0.72rem;
      letter-spacing: 0.1em;
      font-weight: 800;
      opacity: 0.8;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(1.3rem, 4.5vw, 1.8rem);
      font-weight: 900;
    }}
    .meta-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      margin-block-start: 0.6rem;
    }}
    .pill {{
      display: inline-flex;
      align-items: center;
      padding: 0.22rem 0.65rem;
      border-radius: 999px;
      font-size: 0.82rem;
      font-weight: 800;
      background: rgba(255,255,255,0.85);
      color: var(--navy);
      border: 1px solid #e2ce6b;
    }}
    main {{ padding-block: 1.5rem 3rem; }}
    section {{ margin-block-end: 1.75rem; }}
    h2 {{
      margin: 0 0 0.75rem;
      font-size: 1.18rem;
      color: var(--navy);
    }}
    .results-grid {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 0.75rem;
    }}
    @media (min-width: 600px) {{
      .results-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    @media (min-width: 880px) {{
      .results-grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
    }}
    .result-card {{
      background: var(--surface);
      border: 1.5px solid var(--border);
      border-radius: var(--radius);
      padding: 0.85rem 0.95rem;
    }}
    .result-card.is-opened {{
      background: var(--yellow-soft);
      border-color: var(--yellow);
    }}
    .result-city {{ font-size: 0.85rem; font-weight: 800; color: var(--navy); }}
    .result-winner {{ font-size: 0.98rem; font-weight: 900; margin-block: 0.2rem; }}
    .result-sub {{ font-size: 0.85rem; color: var(--text-muted); font-weight: 700; font-variant-numeric: tabular-nums; }}
    .cand-details {{ margin-block-start: 0.5rem; font-size: 0.84rem; }}
    .cand-details summary {{ cursor: pointer; font-weight: 700; color: var(--navy); }}
    .cand-list {{
      margin-block-start: 0.45rem;
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
      background: #fff;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.5rem 0.65rem;
    }}
    .cand-row {{
      display: flex;
      justify-content: space-between;
      gap: 0.5rem;
      font-variant-numeric: tabular-nums;
    }}
    .cand-row.is-target {{
      background: var(--yellow-soft);
      padding: 0.15rem 0.3rem;
      border-radius: 6px;
      font-weight: 800;
    }}
    .cutoff-line {{
      text-align: center;
      font-size: 0.78rem;
      font-weight: 800;
      color: var(--miss);
      padding-block: 0.2rem;
    }}
    .leaderboard-list {{
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }}
    .player-row {{
      background: var(--surface);
      border: 1.5px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      box-shadow: 0 2px 8px rgb(36 59 90 / 0.05);
    }}
    .player-summary {{
      list-style: none;
      cursor: pointer;
      padding: 0.9rem 1rem;
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
    }}
    .player-summary::-webkit-details-marker {{ display: none; }}
    .player-head {{
      display: flex;
      align-items: baseline;
      gap: 0.6rem;
    }}
    .player-rank {{
      font-weight: 900;
      color: var(--navy);
      min-width: 2.2rem;
      font-variant-numeric: tabular-nums;
    }}
    .player-name {{
      font-weight: 800;
      font-size: 1.02rem;
      flex: 1 1 auto;
    }}
    .player-score {{
      font-weight: 900;
      font-size: 1.08rem;
      color: var(--navy);
      font-variant-numeric: tabular-nums;
    }}
    .bar-track {{
      height: 10px;
      background: var(--muted-bg);
      border: 1px solid var(--border);
      border-radius: 999px;
      overflow: hidden;
    }}
    .bar-fill {{
      height: 100%;
      background: linear-gradient(90deg, var(--gold) 0%, var(--yellow) 100%);
    }}
    .player-meta {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 0.4rem;
      font-size: 0.85rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}
    .expand-hint {{ font-weight: 700; color: var(--navy); }}
    .player-details-grid {{
      border-block-start: 1px solid var(--border);
      background: var(--muted-bg);
      padding: 0.85rem 1rem;
      display: grid;
      grid-template-columns: 1fr;
      gap: 0.6rem;
    }}
    @media (min-width: 680px) {{
      .player-details-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    .detail-item {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.65rem 0.8rem;
    }}
    .detail-top {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.35rem;
      margin-block-end: 0.35rem;
      color: var(--navy);
      font-size: 0.9rem;
    }}
    .detail-line {{ font-size: 0.86rem; color: var(--text); }}
    .tag {{
      font-size: 0.78rem;
      font-weight: 800;
      padding: 0.12rem 0.5rem;
      border-radius: 999px;
    }}
    .tag-hit {{ background: var(--hit-bg); color: var(--hit); }}
    .tag-miss {{ background: var(--miss-bg); color: var(--miss); }}
    .tag-pending {{ background: #e5e7eb; color: #4b5563; }}
    .empty-box {{
      padding: 1.5rem;
      text-align: center;
      color: var(--text-muted);
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: var(--radius);
    }}
    footer {{
      text-align: center;
      padding: 1.25rem;
      font-size: 0.82rem;
      color: var(--text-muted);
      border-block-start: 1px solid var(--border);
    }}
  </style>
</head>
<body>
  <header>
    <div class="container">
      <p class="eyebrow">2026 TAIWAN LOCAL ELECTIONS · STATIC SNAPSHOT</p>
      <h1>{game_title}</h1>
      <div class="meta-pills">
        <span class="pill">{e(game_type_label)}</span>
        <span class="pill">共 {len(predictions)} 位玩家參與</span>
        <span class="pill">開票更新：{e(results_updated)}{e(progress_str)}</span>
        <span class="pill">快照匯出：{e(exported_at)}</span>
      </div>
    </div>
  </header>

  <main class="container">
    <section aria-labelledby="results-h">
      <h2 id="results-h">最終開票結果</h2>
      <div class="results-grid">
        {''.join(result_cards_html)}
      </div>
    </section>

    <section aria-labelledby="rank-h">
      <h2 id="rank-h">最終分數排行（點擊玩家可展開 7 區明細）</h2>
      <div class="leaderboard-list">
        {''.join(player_rows_html)}
      </div>
    </section>
  </main>

  <footer>
    2026 九合一選舉預測｜離線結算快照（不連線資料庫，永久保存）
  </footer>
</body>
</html>
"""


def resolve_unique_output_path(
    game_id: str,
    out_arg: str | None,
    *,
    overwrite: bool = False,
) -> Path:
    """
    產生不會重複覆寫的輸出路徑：
    - 未指定 --out：預設為 snapshots/<YYYYMMDD_HHMMSS>_<game_id>.html
    - 若目標檔名已存在且未加 --overwrite：自動加上 _2、_3... 流水號
    """
    if out_arg:
        base = Path(out_arg)
    else:
        ts = datetime.now(TAIPEI_TZ).strftime("%Y%m%d_%H%M%S")
        safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in game_id)
        base = SCRIPT_DIR.parent / "snapshots" / f"{ts}_{safe_id}.html"

    if overwrite or not base.exists():
        return base

    stem = base.stem
    suffix = base.suffix or ".html"
    parent = base.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="匯出 2026 選舉預測賽局結算快照 (.html)")
    parser.add_argument("--key", help="Firebase Service Account JSON 路徑（預設自動找 scripts/key.json）")
    parser.add_argument("--project-id", default=DEFAULT_PROJECT_ID, help="Firebase Project ID")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list-games", action="store_true", help="列出 Firestore 中所有賽局與 ID")
    group.add_argument("--game-id", help="要匯出成 HTML 快照的賽局 ID")
    parser.add_argument("--out", help="輸出 HTML 檔案路徑（預設為 snapshots/<時間戳>_<game_id>.html）")
    parser.add_argument("--overwrite", action="store_true", help="若目標檔案已存在則直接覆寫（預設改採自動加流水號 _2、_3）")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    key_path = resolve_key_path(args.key)
    client = FirestoreRestClient(key_path, project_id=args.project_id)

    if args.list_games:
        games = client.list_collection("games")
        games.sort(key=lambda g: str(g.get("createdAt") or ""), reverse=True)
        if not games:
            print("Firestore 目前沒有任何賽局。")
            return 0
        print(f"共找到 {len(games)} 場賽局：")
        for g in games:
            status = "已結算" if g.get("settled") else "進行中"
            gtype = "正式" if g.get("type") == "official" else "測試"
            print(f"  - ID: {g.get('id')} | [{gtype}/{status}] {g.get('title')}")
        return 0

    game = client.read_document(f"games/{args.game_id}")
    if not game:
        print(f"[ERROR] 找不到賽局 ID：{args.game_id}", file=sys.stderr)
        return 1
    game.setdefault("id", args.game_id)

    predictions = client.list_collection(f"games/{args.game_id}/predictions")
    actual_results = resolve_game_results(client, game)
    html_output = render_snapshot_html(game, predictions, actual_results)

    out_path = resolve_unique_output_path(args.game_id, args.out, overwrite=args.overwrite)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_output, encoding="utf-8")
    print(f"[OK] 已匯出結算快照：{out_path}（共 {len(predictions)} 位玩家）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
