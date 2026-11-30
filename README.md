# Job Radar

Every morning at 7:00 (Lagos time) a GitHub Action:

1. **Collects** new jobs from Remotive, RemoteOK, Himalayas, We Work Remotely and Jobicy. Optionally it
   also pulls from JSearch (Google Jobs: Glassdoor, LinkedIn and Indeed listings, including Lagos) and
   from your **Glassdoor / Jobberman / LinkedIn alert emails** in Gmail.
2. **Filters** them cheaply: drops postings older than 72h, titles outside backend / fullstack / AI-ML,
   and remote roles restricted to places you can't apply from (US-only and similar).
3. **Scores** each remaining job with Gemini against `profile.md` (taken from your CV). Each job gets a
   fit score out of 100, a reason it fits, and red flags such as "US work authorisation required".
4. **Files** every job scoring 55 or more into your Notion **Job Radar** database. Use the
   *Best new matches* view to read them, then move each one through the *Pipeline* board
   (New → Shortlisted → Applied → Interviewing → Offer).

It never applies to anything for you.

## One-time setup (about 15 minutes)

Add each secret in the GitHub repo under **Settings → Secrets and variables → Actions → New repository secret**.

| Secret | Required? | Where to get it |
|---|---|---|
| `GEMINI_API_KEY` | Yes | aistudio.google.com → Get API key (free tier, no card needed) |
| `NOTION_TOKEN` | Yes | see "Notion" below |
| `RAPIDAPI_KEY` | Recommended (needed for Lagos jobs) | rapidapi.com → subscribe to **JSearch** (free tier) → copy your key |
| `GMAIL_USER` | Optional (for Glassdoor alerts) | your Gmail address |
| `GMAIL_APP_PASSWORD` | Optional (for Glassdoor alerts) | see "Glassdoor alerts" below |

### Notion
1. Go to notion.so/profile/integrations → **New integration**. Make it an internal integration in your
   workspace, named "Job Radar". Copy the secret it shows; that is `NOTION_TOKEN`.
2. Open the **Job Radar** database in Notion → `•••` (top right) → **Connections** → add "Job Radar".
   Without this step the integration can't write to the database.

### Glassdoor alerts
1. On glassdoor.com, search for roles such as "Backend Engineer", "AI Engineer" and "Full Stack Developer",
   once with location **Remote** and once with **Lagos**. Click **Create job alert** on each search,
   set to daily.
2. In your Google account turn on 2-Step Verification, then create an **App password** at
   myaccount.google.com/apppasswords. Use that 16-character password as `GMAIL_APP_PASSWORD`, not your
   normal password.
   The run opens your inbox **read-only** and only looks at mail from the senders listed in `config.toml`.

### First run
Repo → **Actions** → **Job Radar** → **Run workflow**. For a cheap first test, set the limit to `5`.
The run summary lists the top matches, and they appear in Notion.

## Tuning
Everything is in `config.toml`: title keywords, location rules, how old a job may be, the minimum score
for Notion, the number of jobs scored per run, and the Claude model. Your background is in `profile.md`.
Update it when your CV changes; the scorer reads it fresh on every run.

**Cost:** scoring uses Gemini (`gemini-3.5-flash-lite`) on Google's free API tier, so it costs nothing.
On the free tier Google may use what you send (job postings and your profile) to improve its products;
a paid API plan turns that off. Calls are spaced out to `requests_per_minute`; if a run hits the daily
limit, the jobs it didn't score are picked up the next day. To use Claude instead, set
`provider = "claude"` and add an `ANTHROPIC_API_KEY` secret.

## Run it on your own computer
```powershell
pip install -r requirements.txt
python -m jobradar --dry-run      # collect and filter only, free
python -m jobradar --no-notion    # also score with AI, print results (needs GEMINI_API_KEY)
```

Sources and terms: Remotive, Jobicy and the other boards ask you to credit them and link to the original
posting. Every Notion entry keeps the source and the original link. Glassdoor is never scraped; it is
read only through the alert emails Glassdoor sends you.
