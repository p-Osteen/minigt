# MINI GT 1:64 Scale Catalog CLI Panel & Dashboard

A professional-grade, concurrent Python-based cataloging system designed to crawl, maintain, deduplicate, and host a comprehensive catalog of MINI GT 1:64 scale product releases. The system compiles data from multiple sources (Official website, MyMiniGT, and Fandom Wiki) into a local SQLite database, resolves LHD/RHD duplicates by source priority, and automatically builds/deploys a premium, responsive static dashboard to GitHub Pages.

---

## Key Features

1. **High-Performance BeautifulSoup Crawler**:
   * Scrapes concurrently from three sources: the Official site, MyMiniGT, and Fandom Wiki.
   * Utilizes local raw HTML caching in `cache/html/` to enable near-instantaneous incremental scrapes.
   * Saves only valid 1:64 scale diecast models.
   * Excludes accessories, container boxes, and figurines (purging A-prefix item codes).
   * Fully supports scrape resumption via state tracking in `cache/crawler_state.json`.

   * Listing pages, sitemaps and wiki tables are always fetched live, because that is where new releases appear. Only single-product pages come from the cache (refreshed after 30 days).

   Sources per brand, best first:

   | Brand | Sources |
   | --- | --- |
   | MINI GT / Kaido House | Official site, MyMiniGT, Fandom wiki, retailers, kaidohouse.com |
   | Pop Race | Fandom wiki, DiecastSociety, retailers |
   | Tarmac Works | Official shop, Fandom wiki, retailers |
   | INNO64 | Official shop (WooCommerce Store API), Fandom wiki, retailers |
   | Trends Hobby | [Trends Hobby Wiki](https://p-osteen.github.io/trends-hobby/) only, mirrored as-is |

   Retailers (Treasured Models, Downskale, Mobile Garage HK; see `crawler/retailers.py`) only add models that carry the manufacturer's code and never overwrite better sources. Fandom's `/wiki/` pages answer scripts with a bot check, so everything is read through `api.php`.

2. **Automated Duplicate Resolution (Cross-Source Merge)**:
   * Strips trailing LHD/RHD suffix variations (e.g. standardizing `MGT00011R` and `MGT00022L` to their base numbers) to identify duplicate models.
   * Resolves duplicate entries across crawler sources, keeping exactly one record based on source priority:
     1. `https://minigt.tsm-models.com/` (Official)
     2. `https://myminigt.com/` (MyMiniGT)
     3. `https://minigt.fandom.com/wiki/MINI_GT` (Fandom)
   * If priorities are identical (e.g., LHD and RHD versions are both from the Official source), the standard suffix-free item number is preferred.
   * Retains the winner's data exactly as-is, discarding remaining duplicate records without merging image galleries or combining metadata.

3. **Advanced Grouped Series Sorting**:
   * Sorts the entire database systematically into continuous blocks by series prefix:
     1. **`MGT` Series**: Standard releases sorted numerically (`MGT00000` to `MGT64044`).
     2. **`KHMG`/`KH` Series**: Kaido House releases sorted numerically.
     3. **`OEM` Series**: Normalized automatically to `OEM-YY-NN` for display/sorting and sorted numerically.
     4. **Remaining Series**: Sorted alphabetically by prefix (e.g. `BL`, `S`, `XX`) and naturally by number.
     5. **Malformed/Abnormal Items**: Excessively long concatenated strings (e.g. `EUNOSROADSTER...`) are pushed to the very bottom of the catalog, preserving their original names.

4. **Static Catalog Dashboard (`index.html`, `static/app.js`)**:
   * Hosted for free on GitHub Pages, no build step.
   * One tab per brand; opens on MINI GT with the newest releases first.
   * Search ignores accents, hyphens and spaces inside codes (`gtr` finds GT-R, `t64003re` finds T64-003-RE).
   * Filters show live counts and only offer values that still give results. The view is kept in the URL.
   * Detail view with all photos and facts, and a print dialog for everything, the current results or a selection.
   * Missing values are shown as "-".
   * Pre-orders are listed first and can be filtered. A model counts as pre-order when a source says so, unless a shop already sells it normally or its release year has passed.

5. **Automated Git Deployment Pipeline (`deploy.py`)**:
   * Packages the deduplicated data into `database/products.json`.
   * Stages, commits, and pushes updates to your GitHub repository, automatically triggering GitHub Pages builds.

6. **Weekly Update (`.github/workflows/update-catalog.yml`)**:
   * Runs `python app.py --update` every Monday and commits new models. Nothing is published if the tests fail or a brand shrinks by more than 5%.

---

## Project Structure

```
TSM/
│
├── cache/
│   ├── html/                 # Cached raw product HTML pages
│   └── crawler_state.json    # Saved crawler queue for pausing/resuming
│
├── crawler/
│   ├── crawler.py            # Concurrent fetching, caching and merge rules
│   ├── brand_*.py            # Sources and page parsers, one file per brand
│   └── retailers.py          # Shop catalogs shared by all brands
│
├── database/
│   ├── db_manager.py         # SQLite connection manager, custom sorting & deduplication
│   ├── models.py             # SQLAlchemy schema defining the Product table
│   ├── products.db           # Local SQLite database (gitignored, rebuilt from the JSON files if missing)
│   ├── products_<brand>.json # Catalogs the website loads
│   └── products.json         # Copy of the MINI GT catalog
│
├── tests/                    # Offline tests for the parsing rules (python -m pytest)
│
├── logs/
│   └── crawler.log           # Crawling activity and deduplication logging
│
├── static/
│   ├── app.js                # Search, filters, cards, detail view and printing
│   └── styles.css            # Theme and layout
│
├── app.py                    # Interactive CLI Control Panel
├── deploy.py                 # Automated git synchronization script
├── index.html                # Premium static dashboard frontend
├── catalog_print.html        # Print-preview template grid
├── requirements.txt          # Python package requirements
└── README.md                 # Project documentation
```

---

## Getting Started

### 1. Install Dependencies
Ensure you have Python 3.11+ installed. Run:
```bash
pip install -r requirements.txt
```

### 2. Configure Environment
Create a `.env` file in the root folder and add your GitHub Access Token for automated deploys:
```env
GITHUB_TOKEN=your_github_personal_access_token_here
```

### 3. Run the CLI Control Panel
Start the control panel:
```bash
python app.py
```
This launches the interactive menu:
```
======================================
   MINI GT 1:64 Scale Catalog Panel   
======================================
  1. Scrape / Update Catalog
  2. Resume Interrupted Scrape
  3. Deploy to GitHub Pages
  4. Start Preview Server
  5. Clear All Data
  6. Exit
======================================
```
* **Option 1**: Performs a fresh crawl, deduplicates the database, compiles the JSON, and deploys it to GitHub Pages.
* **Option 4**: Boots a local HTTP preview server at `http://127.0.0.1:8000` to test the website locally.
* **Option 5**: Safely wipes the SQLite database, JSON, and logs.
