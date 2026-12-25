# CPG Market Pulse

A daily dashboard of retail and grocery news. It shows the week as a store shelf, so you can see which topics are filling up and which are empty.

### [Open the live dashboard](https://tookhan1.github.io/CPG-Market-Pulse/)

There is nothing to install. It rebuilds itself every day from public news feeds.

[![The dashboard: a headline about the week above a store shelf, with one block per story and a yellow price tag for each theme](docs/images/market-pulse.png)](https://tookhan1.github.io/CPG-Market-Pulse/)

**On this page:** [What it answers](#what-it-answers) · [Try it in two minutes](#try-it-in-two-minutes) · [Read the shelf](#read-the-shelf) · [Tips and tricks](#tips-and-tricks) · [Get the data](#get-the-data) · [How it works](#how-it-works) · [Run it on your computer](#run-it-on-your-computer) · [Make it your own](#make-it-your-own)

## What it answers

- What is the industry talking about this week, and is that more or less than last week?
- Which stories are warnings, such as recalls, layoffs, shortages and tariffs?
- Which retailers are in the news, and what for?

Reading four trade publications every morning takes time, and the same story can appear more than once. This collects them in one place, removes the repeats and sorts what is left.

## Try it in two minutes

1. **[Open the dashboard](https://tookhan1.github.io/CPG-Market-Pulse/)** and read the headline. It names the busiest theme and any theme with no stories.
2. **Point at a block** to see its headline. Select it to jump to the story.
3. **Select a price tag,** such as Supply chain, to see only that theme.
4. **Select "Risk alert"** above the shelf as well. The two filters work together.
5. **Read "Three to watch"** for the stories that score highest.
6. **Select "Clear"** to see everything again.

![The dashboard in dark mode with the Supply chain tag and the Risk alert filter selected. Matching stories stay bright and the rest fade](docs/images/filters.png)

## Read the shelf

| On screen | What it means |
| --- | --- |
| **A block** | One story from the last 7 days |
| **Red, `!`** | Risk alert: words like recall, layoffs, shortage, strike or tariff |
| **Orange, `−`** | More negative words than positive ones |
| **Blue, `+`** | More positive words than negative ones |
| **Gray** | Neutral |
| **A price tag** | The theme, how many stories it has, its share of the week, and last week's count |
| **Spike** | At least 1.5 times last week and 2 or more extra stories. After a week with none, it takes 3 |
| **No theme** | Stories that matched none of the six themes |
| **Three to watch** | The highest scores for how recent a story is, its tone, its themes and the retailers it names |

A story about two themes sits on both shelves, so the tags can add up to more than the total.

## Tips and tricks

- **Scan the bottom row first.** Risk alerts always sit closest to the price tag.
- **Combine filters.** Theme, tone, retailer, source and search all work together.
- **Expect filters to find more than the shelf shows.** The shelf covers 7 days. Filters search every story on file, including older ones.
- **Look at "last week" before you react to a Spike.** Going from 1 story to 3 counts as a spike, but it is still only 3 stories.
- **Open "No theme" now and then.** It is where the keyword rules missed something, and a good source of new keywords.
- **Check "feeds working" when a count looks low.** Select it to see if a feed failed.
- **Save the page for later.** The dashboard is one file, so a saved copy works offline.

![The story list with a tone, a headline, a source and the themes for each story](docs/images/story-list.png)

*This picture uses the made-up sample stories that come with the project.*

## Get the data

These links always hold the latest version:

| File | Use it for |
| --- | --- |
| [signals_latest.csv](https://tookhan1.github.io/CPG-Market-Pulse/signals_latest.csv) | Excel, Power BI or pandas. One row per story |
| [daily_pulse.md](https://tookhan1.github.io/CPG-Market-Pulse/daily_pulse.md) | A text version to paste into notes or a message |

**To keep Excel or Power BI up to date,** choose **Get Data > From Web** and paste the CSV link. Refresh it to load the newest stories.

The CSV has these columns: `published_utc`, `source`, `title`, `link`, `window`, `sentiment`, `themes`, `retailers` and `summary`. When a story has more than one theme or retailer, they are separated by `|`.

## How it works

| Step | What it does |
| --- | --- |
| **1. Collect** | Reads the public feeds of Retail Dive, Grocery Dive, Food Dive and Supply Chain Dive. If one fails, the others still load |
| **2. Remove repeats** | Drops a story if its link or its headline is already stored. Tracking codes in links are ignored |
| **3. Tag** | Matches keywords to six themes and seven retailers, and gives each story a tone |
| **4. Compare** | Counts the last 7 days against the 7 days before |
| **5. Check** | Removes any story from "Three to watch" if its headline and link don't match a stored story |
| **6. Publish** | Builds the dashboard, the CSV and the text version. GitHub Actions does this daily, and only if the tests pass |

It follows fixed rules, so the same stories always give the same result. Google's Gemini can write the "Three to watch" summaries instead, but that is optional and the live site doesn't use it. Gemini's picks go through the same check in step 5.

**What to keep in mind**

- **It matches words, not meaning.** "Grocers target younger shoppers" counts as a story about Target. Any story that mentions a tariff is a risk alert, even a tariff cut.
- **Most stories match no theme.** In the picture above, that is 37 of 56.
- **It covers four publications from one publisher,** mostly about the US. Counts show what they wrote about, not sales or market share.
- **Each feed holds only its newest stories,** so a few days without a run can leave a gap.

Headlines and summaries belong to their publishers. Every story links to the original.

## Run it on your computer

You need [Python](https://www.python.org/downloads/) 3.12 or later. These commands are for Windows PowerShell. On a Mac or Linux, use `.venv/bin/python` in place of `.venv\Scripts\python.exe`.

```powershell
git clone https://github.com/tookhan1/CPG-Market-Pulse.git
cd CPG-Market-Pulse
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Collect the latest stories and build the dashboard:

```powershell
.venv\Scripts\python.exe src\fetch_feeds.py
.venv\Scripts\python.exe src\build_digest.py
```

Then open `outputs\daily_pulse.html`. You don't need an account or an API key. The first run has no earlier week to compare with, so spikes appear once you have more than a week of stories.

**Run the tests:**

```powershell
.venv\Scripts\python.exe -m pytest
```

<details>
<summary><strong>Try it without the internet</strong></summary>

This uses three made-up stories and keeps them apart from your real ones:

```powershell
.venv\Scripts\python.exe src\fetch_feeds.py --offline --db data\sample.db
.venv\Scripts\python.exe src\build_digest.py --db data\sample.db --out-dir sample_output --as-of 2026-12-17T00:00:00Z
```

Then open `sample_output\daily_pulse.html`. The `--as-of` date matters, because the sample stories are from that week.

</details>

<details>
<summary><strong>Update it every morning on Windows</strong></summary>

`run_pulse.bat` collects the stories and rebuilds the dashboard. To run it daily at 7:00 AM, change the path to where you saved the project:

```powershell
schtasks /Create /SC DAILY /TN "CPGMarketPulse" /TR "C:\path\to\CPG-Market-Pulse\run_pulse.bat" /ST 07:00
```

To stop it:

```powershell
schtasks /Delete /TN "CPGMarketPulse" /F
```

</details>

## Make it your own

Most changes are in `configs/feeds.json`, with no code to write.

| To change | Edit |
| --- | --- |
| The news sources | `feeds`: copy an entry, then change its name and address to any RSS feed |
| The retailers or brands to track | `retailer_entities`: a name and the words that refer to it |
| The themes | `keyword_buckets`: a theme and its keywords. New themes get their own shelf |
| The words behind each tone | The keyword lists at the top of `src/analyze_signals.py` |
| When a theme counts as a spike | `spike_status` in `src/analyze_signals.py` |
| The look of the page | `PAGE_CSS` in `src/build_digest.py` |

For example, this tracks one more retailer:

```json
"Albertsons": ["albertsons", "safeway"]
```

Use whole words or phrases. `port` matches "port" but not "report". Run the tests and `build_digest.py` again to see the change.

<details>
<summary><strong>Put your own copy online</strong></summary>

1. Fork this repository.
2. In your fork, open **Settings > Pages** and set the source to **GitHub Actions**.
3. Open the **Actions** tab and turn workflows on.
4. Choose **Daily CPG Market Pulse**, then **Run workflow**.

It is set to run at 12:00 UTC each day, and GitHub often starts it later than that. GitHub also pauses daily runs on public repositories after 60 days with no activity. If that happens, turn the workflow back on in the Actions tab.

</details>

<details>
<summary><strong>Add Gemini summaries</strong></summary>

1. Get an API key from [Google AI Studio](https://aistudio.google.com/).
2. In your repository, open **Settings > Secrets and variables > Actions** and add a secret named `GEMINI_API_KEY`.
3. Run the workflow again.

This sends up to 25 headlines, links and short summaries to Google. If Gemini fails or none of its picks pass the check, the dashboard uses its own rules instead.

</details>

<details>
<summary><strong>Project layout</strong></summary>

```text
configs/feeds.json                  Feeds, retailers, themes and keywords
src/fetch_feeds.py                  Collects stories and removes repeats
src/analyze_signals.py              Themes, tone, spikes, ranking and the link check
src/build_digest.py                 Builds the dashboard, the CSV and the text version
tests/                              Tests and the sample stories
.github/workflows/daily_pulse.yml   The daily run
run_pulse.bat                       Runs it on Windows
outputs/                            An example of the finished files
```

</details>

**Built with** Python, SQLite, feedparser, Requests, pytest and GitHub Actions.

## Related projects

- [Retail QBR Builder](https://github.com/tookhan1/Retail-QBR-Builder): turns three retail CSVs into a checked business review
- [CPG Promo Lift & Margin Simulator](https://github.com/tookhan1/Promo-Lift-Simulator): what a promotion does to units, margin and profit
- [All projects](https://tookhan1.github.io/AnalyticsPortfolio/): my analytics portfolio

## License

[MIT](LICENSE). You are welcome to use the code, change it and share it. The license covers this project only, not the news stories it links to.
