#!/usr/bin/env python3
"""
2026 九合一選舉預測｜Plan B 本機 Python Firestore 同步工具

特色：
- 零第三方套件依賴（僅使用 Python 標準函式庫 + macOS/Linux 內建 openssl），
  免 pip install、相容 Python 3.9 ~ 3.15+。
- 直接使用 Firebase Service Account JSON 透過 RS256 JWT 換取 Google OAuth2 Token，
  呼叫 Firestore REST API 讀寫 `official_results/2026_sim` 或 `official_results/2026`。
- 輸出格式 100% 對齊 `gas/data.md` 規格（含 0 票防呆、縣市長排名、桃園區王妃 12 席門檻判定）。

使用範例：
  # 1. 驗證金鑰與 Firestore 連線（只讀不寫）
  python3 scripts/sync_firestore.py --key /path/to/firebase-adminsdk.json --test-auth

  # 2. 預覽模擬開票 JSON（不寫入 Firestore）
  python3 scripts/sync_firestore.py --sim --dry-run

  # 3. 寫入測試模擬文件 official_results/2026_sim（單次）
  python3 scripts/sync_firestore.py --key /path/to/firebase-adminsdk.json --sim

  # 4. 每 60 秒持續更新（搭配 caffeinate 防止 Mac 休眠）
  caffeinate -i python3 scripts/sync_firestore.py --key /path/to/firebase-adminsdk.json --sim --interval 60
"""

from __future__ import annotations

import argparse
import base64
import html as html_lib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ID = "election2026-97e12"
SIM_DOC_PATH = "official_results/2026_sim"
OFFICIAL_DOC_PATH = "official_results/2026"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FIRESTORE_SCOPE = "https://www.googleapis.com/auth/datastore"

# 與前端 data.js / gas/data.md 完全對齊的候選人對照表
CANDIDATES_META: dict[str, dict[str, Any]] = {
    "taipei": {
        "type": "mayor",
        "candidates": [
            {"id": "tpe-1", "no": 1, "name": "1號 郭璽（台灣麻將最大黨）", "party": "台灣麻將最大黨"},
            {"id": "tpe-2", "no": 2, "name": "2號 林志成（無黨籍）", "party": "無黨籍"},
            {"id": "tpe-3", "no": 3, "name": "3號 沈伯洋（民進黨）", "party": "民主進步黨"},
            {"id": "tpe-4", "no": 4, "name": "4號 蕭文乾（臺灣SoR無法黨）", "party": "臺灣SoR無法黨"},
            {"id": "tpe-5", "no": 5, "name": "5號 蔣萬安（國民黨）", "party": "中國國民黨"},
            {"id": "tpe-6", "no": 6, "name": "6號 唐新民（三勢團結促進聯盟）", "party": "三勢團結促進聯盟"},
        ],
    },
    "new-taipei": {
        "type": "mayor",
        "candidates": [
            {"id": "ntp-1", "no": 1, "name": "1號 蘇巧慧（民進黨）", "party": "民主進步黨"},
            {"id": "ntp-2", "no": 2, "name": "2號 蘇輝湟（無黨籍）", "party": "無黨籍"},
            {"id": "ntp-3", "no": 3, "name": "3號 李四川（國民黨）", "party": "中國國民黨"},
        ],
    },
    "taichung": {
        "type": "mayor",
        "candidates": [
            {"id": "txg-1", "no": 1, "name": "1號 何欣純（民進黨）", "party": "民主進步黨"},
            {"id": "txg-2", "no": 2, "name": "2號 洪麗華（司法正義黨）", "party": "司法正義黨"},
            {"id": "txg-3", "no": 3, "name": "3號 江啟臣（國民黨）", "party": "中國國民黨"},
        ],
    },
    "tainan": {
        "type": "mayor",
        "candidates": [
            {"id": "tnn-1", "no": 1, "name": "1號 蕭燐洪（臺灣SoR無法黨）", "party": "臺灣SoR無法黨"},
            {"id": "tnn-2", "no": 2, "name": "2號 謝龍介（國民黨）", "party": "中國國民黨"},
            {"id": "tnn-3", "no": 3, "name": "3號 陳亭妃（民進黨）", "party": "民主進步黨"},
            {"id": "tnn-4", "no": 4, "name": "4號 葉人文（無黨籍）", "party": "無黨籍"},
        ],
    },
    "kaohsiung": {
        "type": "mayor",
        "candidates": [
            {"id": "khh-1", "no": 1, "name": "1號 張靜（司法改革黨）", "party": "司法改革黨"},
            {"id": "khh-2", "no": 2, "name": "2號 王肇民（無黨籍）", "party": "無黨籍"},
            {"id": "khh-3", "no": 3, "name": "3號 柯志恩（國民黨）", "party": "中國國民黨"},
            {"id": "khh-4", "no": 4, "name": "4號 洪方隆（無黨籍）", "party": "無黨籍"},
            {"id": "khh-5", "no": 5, "name": "5號 賴瑞隆（民進黨）", "party": "民主進步黨"},
        ],
    },
    "hsinchu": {
        "type": "mayor",
        "candidates": [
            {"id": "hsz-1", "no": 1, "name": "1號 高虹安（無黨籍）", "party": "無黨籍"},
            {"id": "hsz-2", "no": 2, "name": "2號 何志勇（無黨籍）", "party": "無黨籍"},
            {"id": "hsz-3", "no": 3, "name": "3號 莊競程（民進黨）", "party": "民主進步黨"},
        ],
    },
    "taoyuan-c1": {
        "type": "yesno",
        "seats": 12,
        "targetCandidateId": "tyc1-12",
        "candidates": [
            {"id": "tyc1-1", "no": 1, "name": "1號 徐千晴（民眾黨）", "party": "台灣民眾黨"},
            {"id": "tyc1-2", "no": 2, "name": "2號 余信憲（民進黨）", "party": "民主進步黨"},
            {"id": "tyc1-3", "no": 3, "name": "3號 張碩芳（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-4", "no": 4, "name": "4號 凌濤（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-5", "no": 5, "name": "5號 陳美梅（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-6", "no": 6, "name": "6號 林政賢（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-7", "no": 7, "name": "7號 黃瓊慧（民進黨）", "party": "民主進步黨"},
            {"id": "tyc1-8", "no": 8, "name": "8號 沈佩玲（小民參政歐巴桑聯盟）", "party": "小民參政歐巴桑聯盟"},
            {"id": "tyc1-9", "no": 9, "name": "9號 于北辰（無黨籍）", "party": "無黨籍"},
            {"id": "tyc1-10", "no": 10, "name": "10號 黃家齊（民進黨）", "party": "民主進步黨"},
            {"id": "tyc1-11", "no": 11, "name": "11號 詹江村（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-12", "no": 12, "name": "12號 王妃天崩開局穿越整頓霸凌者佀廣洋（無黨籍）", "party": "無黨籍"},
            {"id": "tyc1-13", "no": 13, "name": "13號 李凱倫（無黨籍）", "party": "無黨籍"},
            {"id": "tyc1-14", "no": 14, "name": "14號 佀廣洋（無黨籍）", "party": "無黨籍"},
            {"id": "tyc1-15", "no": 15, "name": "15號 李光達（民進黨）", "party": "民主進步黨"},
            {"id": "tyc1-16", "no": 16, "name": "16號 李柏瑟（民進黨）", "party": "民主進步黨"},
            {"id": "tyc1-17", "no": 17, "name": "17號 黃婉如（國民黨）", "party": "中國國民黨"},
            {"id": "tyc1-18", "no": 18, "name": "18號 朱永煇（無黨籍）", "party": "無黨籍"},
            {"id": "tyc1-19", "no": 19, "name": "19號 許孟祥（勞動黨）", "party": "勞動黨"},
        ],
    },
}


def now_iso_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class FirestoreRestClient:
    """使用 Service Account JSON + OpenSSL RS256 簽章存取 Firestore REST API（含 50 分鐘 Token 快取）。"""

    def __init__(self, key_path: str | Path, project_id: str | None = None) -> None:
        key_file = Path(key_path).expanduser().resolve()
        if not key_file.is_file():
            raise FileNotFoundError(f"找不到 Service Account 金鑰檔案：{key_file}")

        with key_file.open("r", encoding="utf-8") as f:
            info = json.load(f)

        self.client_email: str = info["client_email"]
        self.private_key: str = info["private_key"]
        self.project_id: str = project_id or info.get("project_id") or DEFAULT_PROJECT_ID
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    def get_access_token(self) -> str:
        now = time.time()
        if self._access_token and now < self._token_expires_at - 300:
            return self._access_token

        iat = int(now)
        exp = iat + 3600
        header = {"alg": "RS256", "typ": "JWT"}
        claim = {
            "iss": self.client_email,
            "scope": FIRESTORE_SCOPE,
            "aud": TOKEN_URL,
            "iat": iat,
            "exp": exp,
        }
        unsigned = (
            f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
            f"{_b64url(json.dumps(claim, separators=(',', ':')).encode())}"
        )
        signature = self._sign_rs256(unsigned.encode("ascii"))
        assertion = f"{unsigned}.{_b64url(signature)}"

        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            TOKEN_URL,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                token_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"取得 Google OAuth Token 失敗 ({exc.code}): {detail}") from exc

        self._access_token = token_data["access_token"]
        self._token_expires_at = now + int(token_data.get("expires_in", 3600))
        return self._access_token

    def _sign_rs256(self, payload: bytes) -> bytes:
        tmp_key_path = None
        try:
            with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tmp:
                tmp.write(self.private_key)
                tmp_key_path = tmp.name
            os.chmod(tmp_key_path, 0o600)
            proc = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", tmp_key_path],
                input=payload,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0:
                err_msg = proc.stderr.decode("utf-8", errors="replace")
                raise RuntimeError(f"openssl 簽章失敗：{err_msg}")
            return proc.stdout
        finally:
            if tmp_key_path and os.path.exists(tmp_key_path):
                os.unlink(tmp_key_path)

    def _doc_url(self, doc_path: str) -> str:
        clean_path = doc_path.lstrip("/")
        return (
            f"https://firestore.googleapis.com/v1/projects/"
            f"{urllib.parse.quote(self.project_id, safe='')}"
            f"/databases/(default)/documents/{clean_path}"
        )

    def read_document(self, doc_path: str) -> dict[str, Any] | None:
        token = self.get_access_token()
        req = urllib.request.Request(
            self._doc_url(doc_path),
            headers={"Authorization": f"Bearer {token}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                return from_firestore_fields(raw.get("fields", {}))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"讀取 Firestore 失敗 ({exc.code}): {detail}") from exc

    def list_collection(self, collection_path: str) -> list[dict[str, Any]]:
        """列出指定 Firestore 集合中的所有文件（自動分頁）。"""
        token = self.get_access_token()
        results: list[dict[str, Any]] = []
        page_token = ""
        base_url = self._doc_url(collection_path)

        while True:
            params = {"pageSize": "300"}
            if page_token:
                params["pageToken"] = page_token
            url = f"{base_url}?{urllib.parse.urlencode(params)}"
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {token}"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return []
                detail = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"列出集合 {collection_path} 失敗 ({exc.code}): {detail}") from exc

            for doc_obj in raw.get("documents", []):
                parsed = from_firestore_fields(doc_obj.get("fields", {}))
                if "id" not in parsed and "name" in doc_obj:
                    parsed["id"] = doc_obj["name"].rsplit("/", 1)[-1]
                results.append(parsed)

            page_token = raw.get("nextPageToken", "")
            if not page_token:
                break

        return results

    def write_document(self, doc_path: str, data: dict[str, Any]) -> dict[str, Any]:
        token = self.get_access_token()
        body = json.dumps({"fields": to_firestore_fields(data)}).encode("utf-8")
        req = urllib.request.Request(
            self._doc_url(doc_path),
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="PATCH",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"寫入 Firestore 失敗 ({exc.code}): {detail}") from exc


def to_firestore_fields(obj: dict[str, Any]) -> dict[str, Any]:
    return {k: to_firestore_value(v) for k, v in obj.items()}


def to_firestore_value(val: Any) -> dict[str, Any]:
    if val is None:
        return {"nullValue": None}
    if isinstance(val, bool):
        return {"booleanValue": val}
    if isinstance(val, int):
        return {"integerValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    if isinstance(val, str):
        return {"stringValue": val}
    if isinstance(val, list):
        return {"arrayValue": {"values": [to_firestore_value(item) for item in val]}}
    if isinstance(val, dict):
        return {"mapValue": {"fields": to_firestore_fields(val)}}
    return {"stringValue": str(val)}


def from_firestore_fields(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: from_firestore_value(v) for k, v in fields.items()}


def from_firestore_value(val: dict[str, Any]) -> Any:
    if "nullValue" in val:
        return None
    if "booleanValue" in val:
        return bool(val["booleanValue"])
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "arrayValue" in val:
        return [from_firestore_value(item) for item in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return from_firestore_fields(val["mapValue"].get("fields", {}))
    return val


def build_city_result_payload(
    city_id: str,
    input_map: dict[str, int | dict[str, Any]],
    *,
    valid_votes: int | None = None,
) -> dict[str, Any]:
    """
    依 `gas/data.md` 規格產出單一選區資料（支援號次或候選人 id，並含 0 票防呆）：
    - input_map: { "tpe-5": 472360 } 或 { "tpe-5": {"votes": 472360, "share": 48.2, "elected": True} }
    """
    meta = CANDIDATES_META[city_id]
    rows: list[dict[str, Any]] = []
    sum_votes = 0

    for cand in meta["candidates"]:
        raw = input_map.get(cand["id"])
        if raw is None:
            raw = input_map.get(str(cand["no"]))
        if isinstance(raw, dict):
            votes = max(0, int(raw.get("votes", 0) or 0))
            explicit_share = raw.get("share")
            explicit_elected = raw.get("elected")
        else:
            votes = max(0, int(raw or 0))
            explicit_share = None
            explicit_elected = None

        sum_votes += votes
        rows.append(
            {
                "id": cand["id"],
                "no": cand["no"],
                "name": cand["name"],
                "party": cand["party"],
                "votes": votes,
                "_explicit_share": explicit_share,
                "_explicit_elected": explicit_elected,
            }
        )

    total_votes = valid_votes if (valid_votes and valid_votes > 0) else sum_votes
    has_any_share = any(
        isinstance(r["_explicit_share"], (int, float)) and r["_explicit_share"] > 0 for r in rows
    )

    # 0 票防呆：尚未開出任何票時 winnerId 維持 None
    if total_votes <= 0 and not has_any_share:
        empty_cands = [
            {"id": r["id"], "no": r["no"], "name": r["name"], "party": r["party"], "votes": 0, "share": 0.0}
            for r in rows
        ]
        if meta["type"] == "yesno":
            return {
                "seats": meta["seats"],
                "targetCandidateId": meta["targetCandidateId"],
                "totalVotes": 0,
                "winnerId": None,
                "targetRank": None,
                "targetVotes": 0,
                "targetShare": 0.0,
                "candidates": empty_cands,
            }
        return {
            "totalVotes": 0,
            "winnerId": None,
            "winnerShare": None,
            "winnerVotes": 0,
            "candidates": empty_cands,
        }

    decimals = 2 if meta["type"] == "yesno" else 1
    candidates_out: list[dict[str, Any]] = []
    elected_map: dict[str, bool] = {}

    for r in rows:
        if isinstance(r["_explicit_share"], (int, float)):
            share = round(float(r["_explicit_share"]), decimals)
        else:
            share = round((r["votes"] / total_votes) * 100.0, decimals) if total_votes > 0 else 0.0
        if isinstance(r["_explicit_elected"], bool):
            elected_map[r["id"]] = r["_explicit_elected"]
        candidates_out.append(
            {
                "id": r["id"],
                "no": r["no"],
                "name": r["name"],
                "party": r["party"],
                "votes": r["votes"],
                "share": share,
            }
        )

    candidates_out.sort(key=lambda c: (-c["share"], -c["votes"], c["no"]))

    if meta["type"] == "yesno":
        target_id = meta["targetCandidateId"]
        seats = int(meta["seats"])
        target_rank = next((i + 1 for i, c in enumerate(candidates_out) if c["id"] == target_id), None)
        target_cand = next((c for c in candidates_out if c["id"] == target_id), None)
        if target_id in elected_map:
            is_elected = elected_map[target_id]
        else:
            is_elected = bool(target_rank is not None and target_rank <= seats)
        return {
            "seats": seats,
            "targetCandidateId": target_id,
            "totalVotes": total_votes,
            "winnerId": "yes" if is_elected else "no",
            "targetRank": target_rank,
            "targetVotes": target_cand["votes"] if target_cand else 0,
            "targetShare": target_cand["share"] if target_cand else 0.0,
            "candidates": candidates_out,
        }

    top = candidates_out[0]
    payload: dict[str, Any] = {
        "totalVotes": total_votes,
        "winnerId": top["id"],
        "winnerShare": top["share"],
        "winnerVotes": top["votes"],
        "candidates": candidates_out,
    }
    if has_any_share:
        payload["officialWinnerShare"] = True
    return payload


def build_simulated_payload(progress: int) -> dict[str, Any]:
    """產生一組測試模擬開票資料（寫入 official_results/2026_sim 驗證管線用）。"""
    cities: dict[str, Any] = {}
    for city_id, meta in CANDIDATES_META.items():
        vote_map: dict[str, int] = {}
        for idx, cand in enumerate(meta["candidates"]):
            base = 40000 if meta["type"] == "mayor" else 5000
            weight = random.uniform(0.3, 1.5) if idx < 3 else random.uniform(0.05, 0.9)
            vote_map[cand["id"]] = int(base * weight * (progress / 100.0))
        cities[city_id] = build_city_result_payload(city_id, vote_map)

    return {
        "isSimulated": True,
        "source": "python-simulation",
        "countingProgress": progress,
        "updatedAt": now_iso_utc(),
        "cities": cities,
    }


DEFAULT_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

MIN_OFFICIAL_INTERVAL_SEC = 180  # 正式開票抓取最低間隔 3 分鐘，避免高頻請求被擋


def fetch_json_like_browser(url: str, *, referer: str = "") -> Any:
    """以標準瀏覽器 Header 溫和讀取公開 JSON。"""
    headers = dict(DEFAULT_BROWSER_HEADERS)
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_page_with_playwright(
    url: str,
    *,
    headless: bool = True,
    wait_ms: int = 4000,
) -> dict[str, Any]:
    """
    使用真實 Chromium 瀏覽器（Playwright）開啟頁面，等待前端渲染完成，
    同時記錄瀏覽器自動載入的 JSON 回應與頁面文字（不繞過任何 CAPTCHA）。
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "尚未安裝 Playwright。請參考 scripts/README.md 使用 python3.12 建立虛擬環境並安裝 playwright。"
        ) from exc

    captured_json: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            locale="zh-TW",
            timezone_id="Asia/Taipei",
            viewport={"width": 1280, "height": 860},
            user_agent=DEFAULT_BROWSER_HEADERS["User-Agent"],
        )
        page = context.new_page()

        def handle_response(response: Any) -> None:
            try:
                ct = (response.headers.get("content-type") or "").lower()
                if response.status == 200 and ("application/json" in ct or response.url.lower().endswith(".json")):
                    data = response.json()
                    captured_json.append({"url": response.url, "data": data})
            except Exception:
                pass

        page.on("response", handle_response)
        page.goto(url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(wait_ms)

        title = page.title()
        body_text = page.inner_text("body")
        html = page.content()
        browser.close()

    # 若遇到驗證碼或人機驗證頁面，主動停止並交由人工處理（不嘗試繞過）
    lower_html = html.lower()
    if any(marker in lower_html for marker in ("g-recaptcha", "h-captcha", "cf-turnstile", "verify you are human")):
        raise RuntimeError("目標頁面出現人機驗證（CAPTCHA），請改用可見瀏覽器手動檢視或切換至 Plan C 手動開票。")

    return {
        "url": url,
        "title": title,
        "html": html,
        "captured_json": captured_json,
        "text_preview": body_text[:1000],
    }


DEFAULT_CEC_URLS: dict[str, str] = {
    "taipei": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/63000000000000000.html",
    "new-taipei": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/65000000000000000.html",
    "taichung": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/66000000000000000.html",
    "tainan": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/67000000000000000.html",
    "kaohsiung": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/64000000000000000.html",
    "hsinchu": "https://vote.cec.gov.tw/2026-local/zh-TW/TC/10018000000000000.html",
    "taoyuan-c1": "https://vote.cec.gov.tw/2026-local/zh-TW/T1/68000010000000000.html",
}


def fetch_text_like_browser(url: str, *, referer: str = "https://vote.cec.gov.tw/2026-local/zh-TW/indexP.html") -> str:
    """以標準瀏覽器 Header 溫和讀取公開 HTML/文字。"""
    headers = dict(DEFAULT_BROWSER_HEADERS)
    headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_cec_html_table(city_id: str, html_text: str) -> tuple[int, int, dict[str, dict[str, Any]]]:
    """解析中選會 2026 靜態開票 HTML 表格，回傳 (已送投票所數, 總投票所數, input_map)。"""
    meta = CANDIDATES_META[city_id]
    no_to_id = {c["no"]: c["id"] for c in meta["candidates"]}

    sent_stations = 0
    total_stations = 0
    st_match = re.search(r"已送投票所數/總投票所數:\s*([\d,]+)\s*/\s*([\d,]+)", html_text)
    if st_match:
        sent_stations = int(st_match.group(1).replace(",", ""))
        total_stations = int(st_match.group(2).replace(",", ""))

    # 依 <thead> 動態定位欄位索引（開票完成後第 0 欄會多出「註記」）
    mark_idx = -1
    no_idx = 0
    votes_idx = 3
    share_idx = 4
    thead_match = re.search(r"<thead[^>]*>([\s\S]*?)</thead>", html_text, re.IGNORECASE)
    if thead_match:
        ths = re.findall(r"<th[^>]*>[\s\S]*?</th>", thead_match.group(1), re.IGNORECASE)
        headers = [
            re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", th))).strip()
            for th in ths
        ]
        for i, h in enumerate(headers):
            if "註記" in h:
                mark_idx = i
            elif "號次" in h:
                no_idx = i
            elif "得票數" in h:
                votes_idx = i
            elif "得票率" in h:
                share_idx = i

    tbody_match = re.search(r"<tbody[^>]*>([\s\S]*?)</tbody>", html_text, re.IGNORECASE)
    input_map: dict[str, dict[str, Any]] = {}

    if tbody_match:
        tbody = tbody_match.group(1)
        for tr in re.findall(r"<tr[^>]*>[\s\S]*?</tr>", tbody, re.IGNORECASE):
            tds = re.findall(r"<td[^>]*>[\s\S]*?</td>", tr, re.IGNORECASE)
            if len(tds) <= max(no_idx, votes_idx, share_idx):
                continue
            cells = [
                re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", td))).strip()
                for td in tds
            ]
            try:
                no = int(cells[no_idx])
            except ValueError:
                continue
            cand_id = no_to_id.get(no)
            if not cand_id:
                continue

            votes_str = cells[votes_idx].replace(",", "")
            votes = int(votes_str) if votes_str.isdigit() else 0
            share_str = cells[share_idx].replace("%", "").strip()
            try:
                share: float | None = float(share_str)
            except ValueError:
                share = None

            entry: dict[str, Any] = {"votes": votes}
            if share is not None:
                entry["share"] = share
            if mark_idx >= 0:
                entry["elected"] = "◎" in cells[mark_idx]
            input_map[cand_id] = entry

    return sent_stations, total_stations, input_map


def fetch_cec_official_results(
    cec_url: str = "",
    *,
    use_browser: bool = False,
    headless: bool = True,
) -> dict[str, Any]:
    """
    抓取中選會 2026 7 個目標選區的靜態 HTML 表格，轉換為 Firestore 格式。
    """
    cities: dict[str, Any] = {}
    total_sent = 0
    total_stations = 0

    for city_id, url in DEFAULT_CEC_URLS.items():
        if use_browser:
            page_info = fetch_page_with_playwright(url, headless=headless, wait_ms=1000)
            html_text = page_info.get("html", "")
        else:
            html_text = fetch_text_like_browser(url)

        sent, total, input_map = parse_cec_html_table(city_id, html_text)
        total_sent += sent
        total_stations += total
        cities[city_id] = build_city_result_payload(city_id, input_map)

    progress = min(100, round((total_sent / total_stations) * 100)) if total_stations > 0 else 0
    return {
        "isSimulated": False,
        "source": "cec-official",
        "countingProgress": progress,
        "updatedAt": now_iso_utc(),
        "cities": cities,
    }


def resolve_key_path(cli_key: str | None) -> str:
    if cli_key:
        return cli_key
    env_key = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if env_key:
        return env_key
    for candidate in ("key.json", "service-account.json"):
        default_local = Path(__file__).resolve().parent / candidate
        if default_local.is_file():
            return str(default_local)
    raise ValueError(
        "請透過 --key <金鑰路徑> 或環境變數 GOOGLE_APPLICATION_CREDENTIALS 指定 Firebase Service Account JSON。"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="2026 選舉開票結果同步至 Firestore（Plan B）")
    parser.add_argument("--key", help="Firebase Service Account JSON 檔案路徑")
    parser.add_argument("--project-id", default=DEFAULT_PROJECT_ID, help="Firebase Project ID")
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--test-auth", action="store_true", help="僅測試金鑰認證與讀取 Firestore（不寫入）")
    mode_group.add_argument("--inspect-url", help="使用 Playwright 開啟指定網址一次，列出頁面載入的 JSON 端點")
    mode_group.add_argument("--sim", action="store_true", help="寫入測試模擬文件 official_results/2026_sim")
    mode_group.add_argument("--official", action="store_true", help="寫入正式開票文件 official_results/2026")
    parser.add_argument("--cec-url", default="", help="中選會公開開票網址（--official 用）")
    parser.add_argument("--use-browser", action="store_true", help="改用 Playwright 真實瀏覽器讀取網頁與 JSON")
    parser.add_argument("--headed", action="store_true", help="顯示真實瀏覽器視窗（搭配 --use-browser 或 --inspect-url）")
    parser.add_argument("--dry-run", action="store_true", help="僅印出即將寫入的 JSON，不實際寫入 Firestore")
    parser.add_argument(
        "--interval",
        type=int,
        default=0,
        help=f"自動重複執行基準秒數（0 表示只執行一次；正式模式最低 {MIN_OFFICIAL_INTERVAL_SEC} 秒，並自動加上 15~45 秒隨機間隔）",
    )
    return parser.parse_args()


def compute_next_sleep_seconds(base_interval: int, *, is_official: bool) -> float:
    """降低抓取頻率並加入真人隨機間隔（jitter），避免固定節奏請求。"""
    effective = max(base_interval, MIN_OFFICIAL_INTERVAL_SEC) if is_official else base_interval
    jitter = random.uniform(15.0, 45.0) if is_official else random.uniform(3.0, 10.0)
    return effective + jitter


def main() -> int:
    args = parse_args()

    if args.inspect_url:
        info = fetch_page_with_playwright(args.inspect_url, headless=not args.headed)
        print(f"[PAGE] {info['title']} ({info['url']})")
        print(f"[JSON] 共攔截到 {len(info['captured_json'])} 個 JSON 回應：")
        for idx, item in enumerate(info["captured_json"], start=1):
            preview = json.dumps(item["data"], ensure_ascii=False)[:180]
            print(f"  {idx}. {item['url']}\n     preview: {preview}...")
        return 0

    if args.test_auth:
        key_path = resolve_key_path(args.key)
        client = FirestoreRestClient(key_path, project_id=args.project_id)
        token = client.get_access_token()
        print(f"[OK] OAuth2 Token 取得成功（專案：{client.project_id}，Token 前綴：{token[:14]}...）")
        sim_doc = client.read_document(SIM_DOC_PATH)
        off_doc = client.read_document(OFFICIAL_DOC_PATH)
        print(f"[OK] 讀取 {SIM_DOC_PATH}：{'已有資料 (updatedAt=' + str(sim_doc.get('updatedAt')) + ')' if sim_doc else '尚無文件'}")
        print(f"[OK] 讀取 {OFFICIAL_DOC_PATH}：{'已有資料 (updatedAt=' + str(off_doc.get('updatedAt')) + ')' if off_doc else '尚無文件'}")
        return 0

    client: FirestoreRestClient | None = None
    if not args.dry_run:
        key_path = resolve_key_path(args.key)
        client = FirestoreRestClient(key_path, project_id=args.project_id)

    doc_path = OFFICIAL_DOC_PATH if args.official else SIM_DOC_PATH
    sim_progress = 10

    if args.official and 0 < args.interval < MIN_OFFICIAL_INTERVAL_SEC:
        print(
            f"[INFO] 為避免頻繁抓取，正式模式間隔已自動調整為至少 {MIN_OFFICIAL_INTERVAL_SEC} 秒（另加 15~45 秒隨機間隔）。"
        )

    while True:
        try:
            if args.sim:
                payload = build_simulated_payload(sim_progress)
                sim_progress = 10 if sim_progress >= 100 else sim_progress + 10
            else:
                payload = fetch_cec_official_results(
                    args.cec_url,
                    use_browser=args.use_browser,
                    headless=not args.headed,
                )

            if args.dry_run:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                assert client is not None
                client.write_document(doc_path, payload)
                ts = datetime.now().strftime("%H:%M:%S")
                print(
                    f"[{ts}] 已更新 {doc_path} | progress={payload.get('countingProgress')}% | "
                    f"cities={len(payload.get('cities', {}))}"
                )
        except KeyboardInterrupt:
            print("\n已手動停止同步。")
            return 0
        except Exception as exc:
            ts = datetime.now().strftime("%H:%M:%S")
            print(f"[{ts}] [ERROR] {exc}", file=sys.stderr)
            if args.interval <= 0:
                return 1

        if args.interval <= 0:
            return 0
        sleep_sec = compute_next_sleep_seconds(args.interval, is_official=args.official)
        print(f"      下次更新將於 {sleep_sec:.0f} 秒後執行...")
        try:
            time.sleep(sleep_sec)
        except KeyboardInterrupt:
            print("\n已手動停止同步。")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
