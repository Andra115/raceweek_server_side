# Raceweek F1 Server-Side Pipeline

Zero-server static JSON data pipeline running on **GitHub Actions + GitHub Pages** for the Raceweek F1 Android app & widgets.

Instead of the Android app hammering rate-limited public F1 APIs directly, this pipeline merges **6 upstream F1 data sources** in a priority waterfall and publishes 4 lightweight, ETag-cacheable JSON files under `/v1/`.

## Live Endpoints

Base URL: `https://andra115.github.io/raceweek_server_side`

| Endpoint | Purpose |
| :--- | :--- |
| `v1/current.json` | Active/next race weekend schedule (UTC), session statuses, Top-3 & full classifications, `nextRefreshHintSeconds` |
| `v1/standings.json` | Driver & Constructor Championship standings with team colors, numbers, and headshot URLs |
| `v1/season.json` | Full season calendar, circuit info, and completed race podiums |
| `v1/meta.json` | Pipeline diagnostics, `dataHash`, upstream source health & warnings |

## Multi-Source Fallback Waterfall

| Category | Priority Order |
| :--- | :--- |
| **Season Schedule** | Jolpica-F1 → `sportstimes/f1` → F1 LiveTiming Static (`Index.json`) → `f1api.dev` → Cached `season.json` |
| **FP1 / FP2 / FP3 / SQ Results** | OpenF1 (`/v1/session_result`) → F1 LiveTiming Static (`TimingData.json` / `TopThree.json`) → `f1api.dev` → ESPN Scoreboard |
| **Quali / Sprint / Race Results** | **Official:** Jolpica-F1 → `f1api.dev`<br>**Fast Provisional (~15–30m):** OpenF1 → F1 LiveTiming Static → ESPN Scoreboard |
| **WDC & WCC Standings** | Jolpica-F1 ↔ ESPN / `f1api.dev` / OpenF1 beta *(picks freshest round/points, preferring Jolpica on ties)* |
| **Driver Metadata (Colors/Headshots)** | OpenF1 (`/v1/drivers`) → F1 LiveTiming (`DriverList.json`) → Jolpica → Static baseline |

**Safety Guarantees:**
- **Monotonic merge:** Results only upgrade (`upcoming` → `live` → `pending` → `provisional` → `official`) and never wipe valid cached results during transient outages.
- **Automatic round rollover:** Results are scoped to `(season, round)` and roll over 18 hours after the Grand Prix finishes so Sunday results stay visible through Monday morning, then cleanly reset for the next round.

---

## Local Development

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m pipeline.builder --output _site --no-prev
```

---

## One-Time Setup Steps on GitHub

### 1. Push this repo & enable GitHub Pages (via GitHub Actions)
1. Push the `main` branch to `https://github.com/Andra115/raceweek_server_side`.
2. On GitHub, open **Settings → Pages**.
3. Under **Build and deployment → Source**, choose **GitHub Actions**.
4. Open the **Actions** tab and verify **Update F1 Data & Deploy Pages** runs and deploys cleanly.
5. Visit `https://andra115.github.io/raceweek_server_side/` to confirm your live endpoints!

---

## Optional: Fast, Drift-Free Race Weekend Updates with `cron-job.org`

GitHub Actions' built-in `schedule:` cron can occasionally drift by 5–20 minutes under load. To trigger exact, fast updates on race weekends (Fri–Sun), you can wire up a free `cron-job.org` account (use any secondary/alias email you prefer):

### Step A: Create a Fine-Grained GitHub Token (least privilege)
1. Go to **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. **Token name:** `raceweek-cron-trigger`
3. **Repository access:** Select **Only select repositories** → pick **`Andra115/raceweek_server_side`**.
4. **Permissions → Repository permissions → Actions:** set to **Read and write** *(leave every other permission as No access)*.
5. Click **Generate token** and copy the `github_pat_...` string.

### Step B: Create the Cron Job on `cron-job.org`
1. Sign up / log in at [cron-job.org](https://cron-job.org) (with whichever email you prefer).
2. Click **Create Cronjob**:
   - **Title:** `Raceweek F1 Weekend Refresh`
   - **URL:**
     ```text
     https://api.github.com/repos/Andra115/raceweek_server_side/actions/workflows/update-f1-data.yml/dispatches
     ```
   - **Execution schedule:** Custom → **Every 10 minutes** on **Friday, Saturday, Sunday** (all hours, UTC).
3. Open the **Advanced** tab:
   - **Request method:** `POST`
   - **Headers** (add these 3):
     - `Accept`: `application/vnd.github+json`
     - `Authorization`: `Bearer YOUR_GITHUB_PAT_HERE`
     - `X-GitHub-Api-Version`: `2022-11-28`
   - **Request body:**
     ```json
     {"ref":"main","inputs":{"force_deploy":"false"}}
     ```
     *(Setting `"force_deploy":"false"` ensures GitHub Pages only redeploys when `dataHash` actually changed!)*
4. Save and click **Test run** — you should receive HTTP `204 No Content` and immediately see a new run appear in your repo's **Actions** tab.
