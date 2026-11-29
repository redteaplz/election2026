# Plan B：本機 Python Firestore 同步腳本

此工具為開票當天的備援方案（跑在本機 Mac 台灣住宅 IP，不受 GAS 國外 IP 限制）：
- **基本連線／模擬／JSON 讀取**：零第三方套件依賴（僅使用 Python 標準函式庫 + 系統 `openssl`）。
- **Playwright 真實瀏覽器備援（選配）**：支援 `--use-browser` 與 `--inspect-url`，以真實 Chromium 開啟頁面並攔截 JSON。
- **低頻防擋機制**：正式模式（`--official`）強制至少 **180 秒（3 分鐘）** 間隔，並自動加上 **15～45 秒隨機抖動**，模擬真人低頻瀏覽。

## 事前準備

1. 將從 Firebase Console 下載的 Service Account 私鑰放至 `scripts/key.json`（`.gitignore` 已自動忽略 `scripts/*.json`）。
2. **（選配）若要啟用 Playwright 真實瀏覽器備援**，建議用本機 `python3.12` 建立獨立虛擬環境（已加入 `.gitignore`）：
```bash
/opt/homebrew/bin/python3.12 -m venv .venv
source .venv/bin/activate
pip install playwright
playwright install chromium
```

## 常用指令

### 1. 驗證金鑰與 Firestore 連線（只讀不寫）
```bash
python3 scripts/sync_firestore.py --key scripts/key.json --test-auth
```

### 2. 開票當天快速探測中選會網頁背後的 JSON 端點（Playwright）
```bash
.venv/bin/python scripts/sync_firestore.py --inspect-url "https://info.cec.gov.tw/vote2026"
```

### 3. 測試寫入模擬通道（`official_results/2026_sim`）
```bash
python3 scripts/sync_firestore.py --key scripts/key.json --sim
```

### 4. 選舉當天正式低頻同步（`official_results/2026`，每 3～4 分鐘更新一次）
```bash
caffeinate -i .venv/bin/python scripts/sync_firestore.py \
  --key scripts/key.json \
  --official \
  --use-browser \
  --cec-url "中選會開票網址" \
  --interval 180
```
