# QDC Job Scraper Bot 

A Discord bot that automatically finds and posts quantum hardware and related job listings using **OpenAI's web search capabilities** plus Adzuna API as backup. Perfect for quantum computing communities, research groups, and job seekers in the quantum technology space.

**Key Advantage**: Uses OpenAI's **Responses API with web search** to find real, current job postings across the web - no web scraping, no 403 errors, no stale data!

## Features

- **AI Web Search**: Uses OpenAI Responses API with `web_search_preview` tool to find real job listings across the web
- **GPT-4o Powered**: Leverages GPT-4o to intelligently search and structure job data from live web results
- **Quantum-Specialized**: Focuses on quantum computing, hardware, and device roles
- **Adzuna API Backup**: Falls back to Adzuna API if web search returns insufficient results
- **Auto-Posting**: Automatically posts new jobs to a designated Discord channel every 6 hours
- **Targeted Searches**: Specialized search modes for internships, postdocs, and custom queries
- **Supabase Integration**: Stores job data in Supabase to avoid duplicate postings
- **Real URLs**: Returns actual, clickable job application links from web search results
- **Customizable**: Configure search keywords, locations, and posting frequency


## What to Click in the OAuth2 Generator?

For the Discord OAuth2 URL Generator (from your screenshot):

1. **Required Scopes**:
   - **`bot`** - Essential for bot functionality
   
2. **Bot Permissions** (scroll down after checking `bot`):
   - **Send Messages** - To post job listings
   - **Embed Links** - To create rich job embeds
   - **Read Message History** - To process commands

That's it! Once you select these, copy the generated URL at the bottom and use it to invite your bot to your server.

## Commands

### `!jobs [query]`
Search for jobs and post results in the current channel.

**Examples:**
```
!jobs
Default quantum hardware search

!jobs internship
Quantum hardware internships

!jobs postdoc
Quantum hardware postdocs / research fellowships

!jobs internship @Germany
Quantum hardware internships in Germany

!jobs rf engineer @Berlin
ustom search: RF engineers in Berlin
```

### `!internships [extra keywords] [@location]`
Shortcut for searching quantum hardware internships.

**Examples:**
```
!internships
!internships @Canada
!internships cryogenic @Switzerland
```

### `!postdocs [extra keywords] [@location]`
Shortcut for searching quantum hardware postdocs.

**Examples:**
```
!postdocs
!postdocs @UK
!postdocs nanofabrication @California
```

### `!recentjobs [limit]`
Show recent jobs from the database (no new API call). Default limit is 5, max is 20.

**Example:**
```
!recentjobs 10
```

## Setup

### Prerequisites

- Python 3.8+
- Discord Bot Token
- OpenAI API Key
- Supabase account and project

### 1. Clone the Repository

```bash
git clone <your-repo-url>
cd qdc_job_scraper
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

Required dependencies (in `requirements.txt`):
```
discord.py>=2.0.0
python-dotenv>=0.19.0
openai>=1.0.0
supabase>=2.0.0
aiohttp>=3.8.0
```

### 3. Set Up Supabase

1. Create a free account at [supabase.com](https://supabase.com)
2. Create a new project
3. In the SQL Editor, run the contents of `supabase_schema.sql` to create the jobs table
4. Copy your project URL and anon/public API key from Project Settings → API

### 4. Create a Discord Bot

1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Click "New Application" and give it a name
3. Go to the "Bot" tab and click "Add Bot"
4. Under "Token", click "Reset Token" and copy it (keep it secret!)
5. Enable "Message Content Intent" under Privileged Gateway Intents
6. Go to OAuth2 → URL Generator
   - Select `bot` scope
   - Select permissions: Send Messages, Embed Links, Read Message History
7. Copy the generated URL and open it in a browser to invite your bot to your server

### 5. Get OpenAI API Key

1. Go to [platform.openai.com](https://platform.openai.com)
2. Sign up or log in
3. Navigate to API Keys section
4. Create a new API key and copy it (keep it secret!)

**Important**: This bot uses the **OpenAI Responses API** (`/v1/responses`) with the `web_search_preview` tool, which performs real web searches. Make sure your API key has access to:
- GPT-4o model (required for web search)
- Responses API endpoint
- Web search tool

If you have **GPT Enterprise** access, you'll get excellent results!

### 6. Get Adzuna API Credentials (Optional - Backup Source)

1. Go to [developer.adzuna.com](https://developer.adzuna.com)
2. Sign up for a free developer account
3. Your Application ID and API Key will be shown on your dashboard
4. Copy both values (the bot will use these as a backup when web scraping returns few results)

**Note**: Adzuna is optional but recommended as a reliable fallback source.

### 7. Configure Environment Variables

Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```

Edit `.env` and fill in your credentials:
```env
# Discord Bot Configuration
DISCORD_TOKEN=your_discord_bot_token_here
JOBS_CHANNEL_ID=1234567890  # Right-click channel → Copy ID (enable Developer Mode first)

# OpenAI API Configuration
OPENAI_API_KEY=sk-your_openai_api_key_here

# Adzuna API Configuration (Optional - Backup Source)
ADZUNA_APP_ID=your_adzuna_app_id
ADZUNA_APP_KEY=your_adzuna_app_key

# Supabase Configuration
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your_supabase_anon_key

# Job Search Configuration (Optional)
DEFAULT_SEARCH=quantum 'quantum device' 'quantum hardware' superconducting
DEFAULT_LOCATION=
RESULTS_PER_PAGE=10
MAX_JOB_AGE_DAYS=90
```

**Note**: To get a Discord channel ID, enable Developer Mode in Discord (User Settings → Advanced → Developer Mode), then right-click any channel and select "Copy ID".

### 8. Run the Bot

```bash
python qdc_job.py
```

The bot will:
- Connect to Discord
- Initialize the database connection
- Start the auto-posting loop (runs every 6 hours)
- Respond to commands in any channel it can see

## Configuration

### Job Age Filtering

By default, the bot only shows jobs posted within the last **90 days**. You can adjust this in your `.env`:

```env
MAX_JOB_AGE_DAYS=180  # Show jobs from last 6 months
```

### Search Keywords

The bot focuses on quantum hardware jobs by default. Customize the search in your `.env`:

```env
DEFAULT_SEARCH=quantum 'quantum device' 'quantum computing' superconducting cryogenic
```

### Auto-Post Frequency

Edit `qdc_job.py` to change the posting interval (default is 6 hours):

```python
@tasks.loop(hours=6)  # Change this to your desired interval
async def auto_post_jobs():
    ...
```

## Project Structure

```
qdc_job_scraper/
├── qdc_job.py              # Main bot code
├── supabase_schema.sql     # Database schema for Supabase
├── .env.example            # Environment variables template
├── .env                    # Your actual config (not in git)
├── requirements.txt        # Python dependencies
└── README.md               # This file
```

## How It Works

1. **AI Web Search (Primary)**: 
   - Uses OpenAI Responses API with `web_search_preview` tool
   - GPT-4o performs real web searches for quantum job openings
   - Searches across company career pages (IBM Quantum, Google Quantum AI, IonQ, Rigetti, AWS, Microsoft), job boards (quantum.jobs, quantumjobs.us), LinkedIn, and academic institutions
   - Extracts structured job data with real, working URLs
   - Filters results by date (default: 90 days) and validates URLs

2. **Adzuna API (Backup)**:
   - If web search returns insufficient results (< half requested), falls back to Adzuna
   - Provides additional structured job data with verified URLs
   - Complements web search results

3. **Deduplication**: 
   - Jobs are deduplicated by title/company
   - Checked against Supabase database to avoid duplicate postings

4. **Storage**: 
   - New jobs are stored in Supabase with metadata including source
   - Tracks which jobs have been posted to Discord

5. **Rich Embeds**: 
   - Jobs are formatted as beautiful Discord embeds
   - Shows company, location, description, and clickable apply links

## Troubleshooting

### Bot doesn't respond to commands
- Make sure "Message Content Intent" is enabled in Discord Developer Portal
- Verify the bot has read/send message permissions in the channel
- Check the bot is online (should show online in your server's member list)

### No jobs found
- Verify your OpenAI API key is correct and has sufficient credits
- Make sure you have access to the Responses API and web search tool
- Check your search keywords aren't too restrictive
- Review the console logs for specific error messages
- Look for log lines like "🔍 Using OpenAI Responses API with web search..." and "Web search found X jobs"

### Web search returns invalid URLs
- Check logs for "Skipping job 'X' - invalid URL"
- The bot now correctly extracts URLs from the message content in the Responses API output
- If you see this, it may indicate an issue with the API response structure

### Database errors
- Ensure you've run the `supabase_schema.sql` to create the table
- Verify your Supabase URL and key are correct
- Check your Supabase project is active

### Auto-posting not working
- Ensure `JOBS_CHANNEL_ID` is set correctly in `.env`
- Verify the bot has permissions to post in that channel
- Check the logs for any error messages

### API Rate Limits
- OpenAI Responses API with web search may have different rate limits than standard chat completions
- Monitor your OpenAI usage dashboard
- The bot includes 60-second timeout for API calls

## Contributing

Feel free to open issues or submit pull requests for improvements!

## License

MIT License - feel free to use and modify for your needs.

## Credits

- **OpenAI**: AI web search and job data structuring via Responses API
- **Adzuna**: Backup job search API
- **discord.py**: Discord bot framework
- **Supabase**: Database and backend services

---

Built with ❤️ for the quantum computing community
