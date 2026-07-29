# AI 自動剪輯軟體

自動把大量影片素材依音樂節拍剪成一支蒙太奇風格成品影片的桌面工具（Windows）。匯入素材＋一首背景音樂，程式自動偵測節拍、依畫質/穩定度挑選最佳片段、套用電影感調色，輸出成品——不需要專業剪輯技巧。

依據 [`AI自動剪輯軟體_PRD.docx`](AI自動剪輯軟體_PRD.docx) 的 MVP 規格開發，範圍經過多輪確認後刻意精簡（詳見下方「相對於 PRD 的取捨」）。

## 功能

- **音樂卡點偵測**：分析背景音樂的節拍位置，決定剪輯時間軸
- **智慧選片**：對每段素材做清晰度／曝光／穩定度評分，每個卡點自動挑選當下最適合的素材片段（滑動窗口找最佳入點，避開模糊/晃動/過曝的畫面）
- **候選檢視與手動換片**：每個卡點都能「換下一個候選」，不是黑盒子一鍵出片
- **轉場效果**：依音樂節拍的重拍強度自動分級，強拍套用閃光/縮放衝擊轉場，其餘維持硬切
- **調色**：內建電影感暖色調 LUT（teal-orange），可調整調色強度、顆粒感、暗角，候選畫面即時反映調色後效果
- **字幕**：手動輸入文字＋時間軸，輸出時燒錄進影片
- **輸出**：1080p60 H.264，完成後可在 App 內直接預覽

## 技術架構

```
app/       Electron + React 前端（UI 顯示，檔案全程本機讀寫）
backend/   Python 運算後端（librosa 節拍偵測、OpenCV 評分/光流、FFmpeg 剪輯組裝）
```

前端與後端之間透過子程序 + JSON-line 事件協定溝通（`backend/service.py`），不透過網路層傳輸影片資料。

## 開發環境設置

### 後端（Python）

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install numpy librosa opencv-python soundfile pyinstaller
```

需要系統上有 **FFmpeg**（開發模式下讀取系統 PATH；打包後的版本會內建）：

```powershell
winget install --id Gyan.FFmpeg -e
```

### 前端（Electron + React）

```bash
cd app
npm install
```

## 開發模式執行

```bash
cd app
npm run dev
```

會同時啟動 Vite dev server 與 Electron 視窗。

## 純後端指令列（不經 UI，用來驗證剪輯邏輯本身）

```bash
cd backend
.venv/Scripts/python.exe cli.py --clips "素材資料夾/*.mp4" --music "音樂.mp3" --out "output.mp4"
```

## 打包成可分發的執行檔

```bash
# 1. 打包 Python 後端（產生 backend/dist/auto_cut_service/）
cd backend
.venv/Scripts/pyinstaller.exe --name auto_cut_service --onedir --noconfirm --console service.py

# 2. 把 FFmpeg 執行檔放進 app/resources/ffmpeg/（ffmpeg.exe + ffprobe.exe）
#    這两个檔案因為超過 100MB，不會進 git，需要自己放一份

# 3. 打包 Electron 應用程式
cd app
npm run package
```

產出在 `app/release/`，是一個免安裝的 portable .exe，可直接複製到其他 Windows 電腦執行（不需要對方安裝 Python 或 FFmpeg）。

> 第一次執行 `npm run package` 在對方電腦上沒有已知憑證時，Windows SmartScreen 可能會顯示「未知發行者」警告，這是正常現象（未做正式簽署），選「其他資訊 → 仍要執行」即可。

## 相對於 PRD 的取捨（V1 範圍）

開發前與需求方逐項確認過範圍，以下功能刻意排除在 V1 之外，優先驗證「音樂卡點 + 智慧選片」這條最核心的自動化主線：

| 功能 | 狀態 |
|---|---|
| 旁白敘事段落 | 未做，全部視為蒙太奇用途 |
| 鏡頭分類（遠景/近景/特寫） | 未做，選片只靠清晰度/曝光/穩定度評分 |
| 人臉偵測 | 未做（唯一用途原本是鏡頭分類，一併省略） |
| 完整時間軸編輯器（拖曳、入出點微調） | 未做，只有候選片段替換 |
| 專案存檔/自動存檔 | 未做，每次都是一次性工作階段 |
| 直式畫面比例（9:16） | 未做，固定 16:9 |
| macOS 版本 | 未做，第一階段只做 Windows |

字幕、可調式調色強度/顆粒/暗角、輸出後內建預覽、依卡點強度分級的轉場效果，則是在 V1 驗證過程中依實際使用回饋額外加入的功能。

## 已知風險 / 尚待驗證

- 尚未拿真實運動相機/手機素材做過完整測試（目前用合成測試影片驗證邏輯正確性）
- 節拍偵測（`librosa.beat_track`）在節奏不明顯的音樂上會提示但不阻擋流程，實際挑選邏輯的權重（清晰度優先 vs 動作優先）需要用真實素材再調整
- LUT 目前是依 PRD 附錄文字描述用程式生成的暫代版本，非正式調色師調過的檔案
