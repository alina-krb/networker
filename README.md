# LinkedIn Networker

Simple 4-step workflow for your use case.

## Environment Setup

```bash
source .venv311/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install playwright
python3 -m playwright install chromium
python3 -m pip install streamlit
```

## Workflow

### 1) Understand current state

```bash
python3 src/post_pipeline.py --status
```

This shows:
- last scraping date
- last scraped post URN
- first/oldest scraped post date
- number of reaction/comment rows

### 2) Scrape your posts (posts + impressions + reactions + comments + people)

```bash
python3 src/post_pipeline.py \
  --mode new \
  --activity-url "https://www.linkedin.com/in/alina-krasnobrizha-ph-d-854a08b9/recent-activity/all/" \
  --max-posts 30
```

Outputs:
- `output/Post_Engagement.csv`
- `output/Post_Comments.csv`
- `output/Post_Metrics.csv`

Note: reposts/reshares are skipped by default.

### 3) Build engaged-people DB + enrich with LinkedIn archive + in-network flag

```bash
python3 build_engaged_people.py
```

What this does:
- merges people from reactions + comments
- uses `Data/Connections.csv` to add archive fields (company, position, connected_on)
- sets `in_network` flag (`1` / `0`)
- sets `matched_by` (`url` or `name_unique` when applicable)

Output:
- `output/engaged_people.csv`

### 4) Enrich engaged profiles from LinkedIn (separate controlled step)

```bash
python3 src/enrich_engaged_profiles.py \
  --input output/engaged_people.csv \
  --output output/engaged_people.browser.csv \
  --max-profiles 100
```

This step is separated on purpose so you can control scraping volume/time.
It auto-saves a checkpoint to `output/engaged_people.browser.csv` every 20 attempted profiles.

### 5) Audience profiler module (who reads me)

```bash
python3 src/who_reads_me.py
```

Outputs:
- `output/who_reads_me.csv` (row-level classified audience table)
- `output/who_reads_me.md` (population breakdown summary)

### 6) Crowd profile module (engagement depth + ICP hints)

```bash
python3 src/crowd_profile.py
```

Outputs:
- `output/crowd_profile.csv`
- `output/crowd_profile.md`

### 7) Tribe module (superfan + regular deep dive)

```bash
python3 src/tribe.py
```

Outputs:
- `output/tribe.csv`
- `output/tribe.md`

### 8) Content resonance module (what works)

```bash
python3 src/content_resonance.py
```

Outputs:
- `output/content_resonance.csv`
- `output/content_resonance.md`

### 9) Event attendees from Luma (+ social links + in-network match)

Recommended first-time setup for Luma:

```bash
python3 src/save_luma_storage_state.py
```

This opens a browser so you can sign in to Luma and saves:
- `.secrets/luma_storage_state.json`

Then run attendee extraction:

```bash
python3 src/event_attendees.py \
  --event-url "https://luma.com/piauxncj?tk=8flwgW" \
  --output output/event_attendees.csv
```

What this does:
- opens the Luma event page and collects attendee rows
- extracts social links per attendee (LinkedIn/X/GitHub/websites when present)
- matches attendees against `Data/Connections.csv` (`in_network=1` when matched by LinkedIn URL or unique name)
- auto-uses `.secrets/luma_storage_state.json` when present

Output:
- `output/event_attendees.csv`

Useful flags:
- `--scroll-rounds 180`
- `--max-profile-scrapes 400`
- `--debug-dump-dir output/luma_debug`
- `--storage-state .secrets/luma_storage_state.json`

If you see much fewer rows than event guest count:
- your session can likely only access public/featured attendees
- ensure you are logged in and storage state is valid
- use manual console flow in step 10 as fallback

### 10) Manual browser-console flow (use external JS scraper)

This runs the scraper logic from:
- `https://github.com/devsameershah/luma-attendees-scraper/blob/main/luma%20attendee%20scraper.js`

It opens Chrome, you manually click attendees list popup, then the script is injected and waits for CSV download.

```bash
python3 src/run_luma_console_scraper.py \
  --event-url "https://luma.com/piauxncj?tk=8flwgW" \
  --output output/luma_attendees_with_socials.csv
```

Optional:
- `--storage-state .secrets/luma_storage_state.json` (logged-in session)
- `--download-timeout-sec 1800`
- `--keep-open`

## Files Used In Current Workflow

- `output/Post_Engagement.csv`
- `output/Post_Comments.csv`
- `output/Post_Metrics.csv`
- `output/engaged_people.csv`
- `output/engaged_people.browser.csv` (after step 4)
- `output/event_attendees.csv` (after step 9)
- `output/luma_attendees_with_socials.csv` (after step 10)
- `output/state/post_pipeline_state.json`
- `Data/Connections.csv`

Removed as legacy (not used in this workflow):
- `output/engaged_contacts.csv`
- `output/engagement_segments.csv`
- `output/network_content_summary.md`
- `output/outside_network_engagers.csv`

## Optional Shortcuts

Pre-filled post scrape script:
```bash
./src/run_alina_post_pipeline.sh 30
```

## Streamlit UI

```bash
streamlit run streamlit_app.py
```

UI tabs:
- `Status`: current scrape state + row counts
- `Run`: run each step without terminal commands
- `Analytics`: visual dashboards for `who_reads_me`, `crowd_profile`, `tribe`
- `Outputs`: preview generated CSV and markdown reports
