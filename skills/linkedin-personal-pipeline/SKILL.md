---
name: linkedin-personal-pipeline
description: Use this skill when running the local LinkedIn workflow for Alina Krasnobrizha. It sets the default LinkedIn handle and activity URL, then runs post scraping and network enrichment commands in the correct order.
---

# LinkedIn Personal Pipeline

Use this skill for personal LinkedIn runs in this repo.

## Fixed Profile Defaults

- LinkedIn handle: `alina-krasnobrizha-ph-d-854a08b9`
- Activity URL: `https://www.linkedin.com/in/alina-krasnobrizha-ph-d-854a08b9/recent-activity/all/`
- Default storage state: `.secrets/linkedin_storage_state.json`

## Standard Run Order

1. Ensure environment is active and dependencies exist.
2. Run post scraping pipeline first.
3. Run network enrichment pipeline second.
4. Check status files.

## Commands

Activate env:

```bash
source .venv311/bin/activate
```

Initialize login session (if storage state is missing/expired):

```bash
python3 src/scrape_my_post_engagement.py --backend playwright --init-login
```

Post pipeline (recent/new posts):

```bash
python3 src/post_pipeline.py \
  --mode new \
  --activity-url "https://www.linkedin.com/in/alina-krasnobrizha-ph-d-854a08b9/recent-activity/all/" \
  --max-posts 30
```

Post pipeline (older posts from link file):

```bash
python3 src/post_pipeline.py \
  --mode old \
  --post-links-file Data/my_post_links.csv \
  --old-posts-count 50
```

Network enrichment:

```bash
python3 src/network_enrichment_pipeline.py --max-profiles 120
```

Status checks:

```bash
python3 src/post_pipeline.py --status
python3 src/network_enrichment_pipeline.py --status
```

## Notes

- For `--mode new` and `--mode all`, `--activity-url` is required when no post-links file is passed.
- Post pipeline only scrapes post data and writes:
  - `output/Post_Engagement.csv`
  - `output/Post_Comments.csv`
  - `output/Post_Metrics.csv`
- Network enrichment writes:
  - `enriched_connections.csv`
  - `enriched_connections.browser.csv`
  - `linkedin_insights_report.md`
