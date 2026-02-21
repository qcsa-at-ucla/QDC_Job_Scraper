import os
import logging
import json
import asyncio
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import aiohttp
import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv
from supabase import create_client, Client
from openai import AsyncOpenAI

# -------------------------
# Config / env
# -------------------------

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
# Model choice: gpt-4-turbo-preview, gpt-4, gpt-4o, gpt-4o-mini
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4-turbo-preview")

# Adzuna API (backup source)
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

JOBS_CHANNEL_ID = int(os.getenv("JOBS_CHANNEL_ID", "0"))

# Quantum / hardware‑oriented default keywords
QUANTUM_DEVICE_KEYWORDS_DEFAULT = (
    "quantum 'quantum device' 'quantum devices' "
    "'quantum hardware' superconducting 'superconducting qubit' "
    "cryogenic 'dilution refrigerator' 'josephson junction' "
    "'quantum engineer' 'microwave engineer' 'rf engineer' "
    "nanofabrication 'nano-fabrication'"
)

# Extra keyword bundles for specific levels
INTERNSHIP_KEYWORDS = (
    "intern internship 'summer intern' 'summer student' 'co-op' trainee"
)
POSTDOC_KEYWORDS = (
    "postdoc postdocs postdoctoral 'post-doctoral' "
    "'postdoctoral fellow' 'research fellow'"
)

# If DEFAULT_SEARCH isn't set in .env, fall back to our quantum‑device keywords
DEFAULT_SEARCH = os.getenv("DEFAULT_SEARCH", QUANTUM_DEVICE_KEYWORDS_DEFAULT)
DEFAULT_LOCATION = os.getenv("DEFAULT_LOCATION", "")

RESULTS_PER_PAGE = int(os.getenv("RESULTS_PER_PAGE", "10"))

# Maximum age of jobs to include (in days). Quantum job boards update less frequently.
MAX_JOB_AGE_DAYS = int(os.getenv("MAX_JOB_AGE_DAYS", "90"))

# Supabase client (initialized after config validation)
supabase: Optional[Client] = None

# OpenAI client (initialized after config validation)
openai_client: Optional[AsyncOpenAI] = None

# -------------------------
# Logging
# -------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("qdc-jobs-bot")

# -------------------------
# Supabase helpers
# -------------------------


def init_db() -> None:

    logger.info("Using Supabase - ensure table exists via supabase_schema.sql")


def save_or_update_job(
    job: Dict[str, Any],
    mark_posted: bool = False,
    channel_id: Optional[int] = None,
) -> None:
    """
    Insert or update a job row in Supabase.
    If mark_posted=True, set posted_to_discord=True and posted_at/channel_id.
    """
    posted_flag = mark_posted
    posted_at = datetime.utcnow().isoformat() if mark_posted else None

    # Check if job already exists
    result = supabase.table("jobs").select("*").eq("adzuna_id", job["adzuna_id"]).execute()

    job_data = {
        "adzuna_id": job["adzuna_id"],
        "title": job.get("title"),
        "company": job.get("company"),
        "location": job.get("location"),
        "description": job.get("description"),
        "redirect_url": job.get("redirect_url"),
        "created_at": job.get("created_at"),
        "category": job.get("category"),
        "salary_min": job.get("salary_min"),
        "salary_max": job.get("salary_max"),
        "source": "adzuna",
        "search_query": job.get("search_query"),
    }

    if not result.data:
        # Insert new row
        job_data.update({
            "posted_to_discord": posted_flag,
            "posted_channel_id": channel_id,
            "posted_at": posted_at,
        })
        supabase.table("jobs").insert(job_data).execute()
    else:
        # Update existing row
        existing = result.data[0]
        current_posted_flag = existing.get("posted_to_discord", False)
        new_posted_flag = current_posted_flag or posted_flag

        update_data = job_data.copy()
        update_data["posted_to_discord"] = new_posted_flag
        
        if mark_posted:
            update_data["posted_channel_id"] = channel_id
            update_data["posted_at"] = posted_at or datetime.utcnow().isoformat()
        
        supabase.table("jobs").update(update_data).eq("adzuna_id", job["adzuna_id"]).execute()


def is_job_posted(job_id: str) -> bool:
    """Check if a job has already been posted to Discord."""
    result = supabase.table("jobs").select("posted_to_discord").eq("adzuna_id", job_id).execute()
    return bool(result.data and result.data[0].get("posted_to_discord"))


def get_recent_jobs(limit: int = 5) -> List[Dict[str, Any]]:
    """Get recent jobs from Supabase, ordered by creation date."""
    result = supabase.table("jobs").select(
        "adzuna_id, title, company, location, redirect_url, created_at, salary_min, salary_max, category"
    ).order("created_at", desc=True).limit(limit).execute()
    
    return result.data if result.data else []


# -------------------------
# Job scraping with OpenAI
# -------------------------

# Rotate through different User-Agents to avoid detection
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
]

def get_random_headers() -> dict:
    """Generate randomized browser headers to avoid detection."""
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
    }


# =============================================================================
# Job Site Scrapers
# =============================================================================
# Strategy: Focus on specialized quantum computing job boards that have:
#   1. High relevance - dedicated to quantum/hardware/device roles
#   2. Less aggressive anti-scraping (compared to Indeed/Glassdoor/ZipRecruiter)
#
# Active scrapers (used in fetch_jobs):
#   - Quantum.jobs (quantum-specific)
#   - QuantumJobs.us (quantum-specific)
#   - QuantumCareers.com (quantum-specific)
#   - Quantum Consortium / QED-C (quantum-specific)
#   - Monster (general backup)
#   - LinkedIn (general backup)
#
# Disabled scrapers (kept for reference, removed due to 403 blocking):
#   - Indeed, Glassdoor, ZipRecruiter
# =============================================================================


async def scrape_indeed_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape Indeed job listings HTML.
    NOTE: Currently not used in fetch_jobs() due to 403 blocking.
    """
    base_url = "https://www.indeed.com/jobs"
    params = {
        "q": keywords,
        "l": location,
        "sort": "date",
    }
    
    try:
        # Add small random delay to appear more human-like
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, params=params, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("Indeed: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("Indeed returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping Indeed: %s", e)
        return ""


async def scrape_linkedin_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape LinkedIn job listings HTML.
    """
    base_url = "https://www.linkedin.com/jobs/search"
    params = {
        "keywords": keywords,
        "location": location,
        "sortBy": "DD",  # Sort by date
    }
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, params=params, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("LinkedIn: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("LinkedIn returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping LinkedIn: %s", e)
        return ""


async def scrape_glassdoor_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape Glassdoor job listings HTML.
    NOTE: Currently not used in fetch_jobs() due to 403 blocking.
    """
    base_url = "https://www.glassdoor.com/Job/jobs.htm"
    params = {
        "sc.keyword": keywords,
        "locT": "C",
        "locId": location if location else "",
    }
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, params=params, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("Glassdoor: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("Glassdoor returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping Glassdoor: %s", e)
        return ""


async def scrape_ziprecruiter_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape ZipRecruiter job listings HTML.
    NOTE: Currently not used in fetch_jobs() due to 403 blocking.
    """
    base_url = "https://www.ziprecruiter.com/jobs-search"
    params = {
        "search": keywords,
        "location": location,
    }
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, params=params, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info(" ZipRecruiter: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("ZipRecruiter returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping ZipRecruiter: %s", e)
        return ""


async def scrape_monster_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape Monster job listings HTML.
    """
    base_url = "https://www.monster.com/jobs/search"
    params = {
        "q": keywords,
        "where": location,
        "stpage": "1",
        "page": "1",
    }
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, params=params, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("✓ Monster: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("Monster returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping Monster: %s", e)
        return ""


async def scrape_quantum_consortium_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape Quantum Consortium (QED-C) job listings HTML.
    This is a specialized quantum computing job board.
    """
    base_url = "https://quantumconsortium.org/quantum-jobs/"
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("⚛️  Quantum Consortium: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("Quantum Consortium returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping Quantum Consortium: %s", e)
        return ""


async def scrape_quantum_jobs_site(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape Quantum.jobs - global aggregator of quantum computing jobs.
    https://quantum.jobs
    """
    base_url = "https://quantum.jobs"
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("Quantum.jobs: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("Quantum.jobs returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping Quantum.jobs: %s", e)
        return ""


async def scrape_quantumjobs_us(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape QuantumJobs.us - U.S. quantum job listings.
    """
    base_url = "https://quantumjobs.us"
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("⚛️  QuantumJobs.us: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("QuantumJobs.us returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping QuantumJobs.us: %s", e)
        return ""


async def scrape_quantum_careers(session: aiohttp.ClientSession, keywords: str, location: str = "") -> str:
    """
    Scrape quantumcareers.com - curated quantum roles from startups to big tech.
    """
    base_url = "https://quantumcareers.com"
    
    try:
        await asyncio.sleep(random.uniform(0.5, 2.0))
        
        async with session.get(base_url, headers=get_random_headers(), timeout=20) as resp:
            if resp.status == 200:
                html = await resp.text()
                logger.info("⚛️  QuantumCareers: Retrieved HTML (%d chars)", len(html))
                return html
            else:
                logger.warning("QuantumCareers returned status %s", resp.status)
                return ""
    except Exception as e:
        logger.error("Error scraping QuantumCareers: %s", e)
        return ""


async def fetch_adzuna_jobs(session: aiohttp.ClientSession, keywords: str, location: str = "", results_per_page: int = 10) -> List[Dict[str, Any]]:
    """
    Fetch jobs from Adzuna API as backup source.
    """
    if not ADZUNA_APP_ID or not ADZUNA_APP_KEY:
        logger.warning("Adzuna credentials not configured, skipping Adzuna backup")
        return []
    
    # Default to US, can be configured
    country = "us"
    base_url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"
    
    params = {
        "app_id": ADZUNA_APP_ID,
        "app_key": ADZUNA_APP_KEY,
        "results_per_page": min(results_per_page, 50),
        "what": keywords,
        "where": location,
        "sort_by": "date",
        "content-type": "application/json",
    }
    
    try:
        async with session.get(base_url, params=params, timeout=15) as resp:
            if resp.status == 200:
                data = await resp.json()
                results = data.get("results", [])
                logger.info("✓ Adzuna: Retrieved %d jobs", len(results))
                
                # Normalize Adzuna data to our format
                normalized_jobs = []
                for idx, job in enumerate(results):
                    job_id = f"adzuna_{job.get('id', datetime.now().timestamp())}_{idx}"
                    
                    # Parse created date
                    created_str = job.get("created")
                    created_at = created_str if created_str else datetime.now().isoformat()
                    
                    # Calculate age
                    try:
                        date_obj = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                        days_old = (datetime.now() - date_obj).days
                        if days_old > MAX_JOB_AGE_DAYS:
                            logger.info("Skipping Adzuna job '%s' - posted %d days ago (>%d days)", job.get("title", "Unknown"), days_old, MAX_JOB_AGE_DAYS)
                            continue
                    except:
                        pass  # If we can't parse date, include it anyway
                    
                    normalized_job = {
                        "adzuna_id": job_id,
                        "title": job.get("title") or "Unknown Position",
                        "company": job.get("company", {}).get("display_name") if isinstance(job.get("company"), dict) else None,
                        "location": job.get("location", {}).get("display_name") if isinstance(job.get("location"), dict) else None,
                        "description": job.get("description", "")[:200],
                        "redirect_url": job.get("redirect_url"),
                        "created_at": created_at,
                        "category": job.get("category", {}).get("label") if isinstance(job.get("category"), dict) else "Quantum Computing",
                        "salary_min": job.get("salary_min"),
                        "salary_max": job.get("salary_max"),
                        "search_query": keywords,
                        "source": "Adzuna",
                    }
                    normalized_jobs.append(normalized_job)
                
                logger.info("Parsed %d jobs from Adzuna (after date filtering)", len(normalized_jobs))
                return normalized_jobs
            elif resp.status == 401:
                logger.error("Adzuna API returned 401 Unauthorized - Check your credentials!")
                logger.error("  ADZUNA_APP_ID starts with: %s...", ADZUNA_APP_ID[:6] if len(ADZUNA_APP_ID) > 6 else "???")
                logger.error("  ADZUNA_APP_KEY starts with: %s...", ADZUNA_APP_KEY[:6] if len(ADZUNA_APP_KEY) > 6 else "???")
                logger.error("  Verify credentials at: https://developer.adzuna.com/")
                return []
            elif resp.status == 429:
                logger.warning("Adzuna API rate limit exceeded - try again later")
                return []
            else:
                logger.warning("Adzuna API returned status %s", resp.status)
                return []
    except Exception as e:
        logger.error("Error fetching from Adzuna: %s", e)
        return []


async def search_jobs_with_ai(keywords: str, location: str = "", max_jobs: int = 10) -> List[Dict[str, Any]]:
    """
    Use OpenAI Responses API with web search to find recent quantum job postings.
    This uses the same approach as your quantum news bot - REAL web search!
    """
    current_date = datetime.now().strftime('%Y-%m-%d')
    location_query = f" in {location}" if location else ""
    
    prompt = f"""Search the web for the {max_jobs} most recent quantum computing and quantum hardware job openings{location_query} (as of {current_date}).

Search for jobs related to: {keywords}

Focus areas:
- Quantum hardware engineering (superconducting qubits, ion traps, photonics)
- Quantum device fabrication and nanofabrication  
- Cryogenic engineering and dilution refrigerators
- RF/microwave engineering for quantum systems
- Quantum software and algorithm development
- Research positions in quantum physics and quantum information

For each job you find on the web, provide:
1. Exact job title
2. Company/organization name
3. Location (city, state/country)
4. Brief 2-3 sentence description
5. The ACTUAL application URL you found (must be complete, start with http/https)
6. Posting date (YYYY-MM-DD format)

Return ONLY valid JSON array:
[
  {{
    "title": "Quantum Hardware Engineer",
    "company": "IBM Quantum",
    "location": "Yorktown Heights, NY",
    "description": "Develop superconducting quantum processors and cryogenic control systems.",
    "url": "https://www.ibm.com/careers/job/12345",
    "posted_date": "2026-02-15"
  }}
]

IMPORTANT:
- Use web search to find REAL job postings with ACTUAL URLs
- Only include jobs posted within last {MAX_JOB_AGE_DAYS} days
- Return ONLY the JSON array, no markdown or extra text
- Each job MUST have a valid, real URL you found on the web"""

    try:
        logger.info("🔍 Using OpenAI Responses API with web search...")
        
        # Use the Responses API endpoint (same as your quantum news code)
        async with aiohttp.ClientSession() as session:
            async with session.post(
                'https://api.openai.com/v1/responses',
                headers={
                    'Authorization': f'Bearer {OPENAI_API_KEY}',
                    'Content-Type': 'application/json',
                },
                json={
                    'model': 'gpt-4o',
                    'tools': [{'type': 'web_search_preview'}],
                    'input': prompt,
                },
                timeout=aiohttp.ClientTimeout(total=60)
            ) as response:
                if not response.ok:
                    error_text = await response.text()
                    logger.error("OpenAI Responses API error: %s", error_text)
                    return []
                
                result = await response.json()
                
                # Debug: log response structure
                logger.info("API Response keys: %s", list(result.keys()) if isinstance(result, dict) else type(result))
                
                # Extract content from Responses API result
                # The Responses API returns output as a list with web_search_call and message items
                content = None
                if 'output' in result and isinstance(result['output'], list):
                    # Find the message item in the output list
                    for item in result['output']:
                        if item.get('type') == 'message' and item.get('status') == 'completed':
                            # Extract text from content array
                            content_list = item.get('content', [])
                            if content_list and len(content_list) > 0:
                                content = content_list[0].get('text', '')
                                break
                elif 'text' in result:
                    content = result['text']
                elif 'choices' in result and result['choices']:
                    content = result['choices'][0].get('message', {}).get('content', '')
                
                if not content:
                    logger.error("No content in response. Output structure: %s", str(result.get('output', []))[:1000])
                    return []
                
                logger.info("Extracted content length: %d chars", len(content))
                
                # Content should now be a JSON string, parse it
                # Extract JSON from markdown if present
                if "```json" in content:
                    content = content.split("```json")[1].split("```")[0].strip()
                elif "```" in content:
                    content = content.split("```")[1].split("```")[0].strip()
                
                jobs_data = json.loads(content)
                
                # Handle both array and object with jobs key
                if isinstance(jobs_data, dict):
                    jobs_data = jobs_data.get('jobs', jobs_data.get('results', []))
                
                logger.info("Web search found %d jobs", len(jobs_data) if jobs_data else 0)
                
                # Debug: log first job structure
                if jobs_data and len(jobs_data) > 0:
                    logger.info("Sample job data structure: %s", json.dumps(jobs_data[0], indent=2))
                
                # Normalize to our format
                normalized_jobs = []
                for idx, job in enumerate(jobs_data[:max_jobs]):
                    # Debug log each job
                    logger.debug("Processing job %d: %s", idx, json.dumps(job, indent=2)[:500])
                    
                    # Validate URL
                    job_url = job.get("url")
                    if not job_url or not job_url.startswith("http"):
                        logger.warning("Skipping job '%s' - invalid URL: %s. Full job data: %s", 
                                      job.get("title", "Unknown"), job_url, json.dumps(job)[:300])
                        continue
                    
                    # Parse and validate date
                    posted_date = job.get("posted_date")
                    try:
                        if posted_date and "-" in str(posted_date):
                            date_obj = datetime.fromisoformat(str(posted_date))
                            days_old = (datetime.now() - date_obj).days
                            if days_old > MAX_JOB_AGE_DAYS:
                                logger.debug("Skipping job '%s' - too old (%d days)", job.get("title", "Unknown"), days_old)
                                continue
                            valid_date = date_obj.isoformat()
                        else:
                            valid_date = datetime.now().isoformat()
                    except:
                        valid_date = datetime.now().isoformat()
                    
                    job_id = f"ai_search_{datetime.now().timestamp()}_{idx}"
                    
                    normalized_job = {
                        "adzuna_id": job_id,
                        "title": job.get("title") or "Unknown Position",
                        "company": job.get("company"),
                        "location": job.get("location"),
                        "description": job.get("description", "")[:200],
                        "redirect_url": job_url,
                        "created_at": valid_date,
                        "category": "Quantum Computing",
                        "salary_min": None,
                        "salary_max": None,
                        "search_query": keywords,
                        "source": "Web Search",
                    }
                    normalized_jobs.append(normalized_job)
                
                logger.info("✅ Normalized %d jobs from web search", len(normalized_jobs))
                return normalized_jobs
        
    except json.JSONDecodeError as e:
        logger.error("Failed to parse web search response as JSON: %s", e)
        if 'content' in locals():
            logger.error("Response: %s...", content[:500])
        return []
    except aiohttp.ClientError as e:
        logger.error("HTTP error in web search: %s", e)
        return []
    except Exception as e:
        logger.error("Error in web search: %s", e)
        import traceback
        logger.error("Traceback: %s", traceback.format_exc())
        return []


async def fetch_jobs(
    what: str,
    where: str = "",
    results_per_page: int = 10,
) -> List[Dict[str, Any]]:
    """
    Fetch job listings using two strategies:
    1. AI search (primary) - uses GPT-4o to find recent quantum jobs
    2. Adzuna API (backup) - structured job data from Adzuna
    
    Returns combined, deduplicated results.
    """
    all_jobs = []
    seen = set()
    
    # Strategy 1: AI search (primary)
    try:
        ai_jobs = await search_jobs_with_ai(what, where, results_per_page)
        
        for job in ai_jobs:
            key = (job.get("title", "").lower(), job.get("company", "").lower())
            if key not in seen and key != ("", ""):
                seen.add(key)
                all_jobs.append(job)
        
        logger.info("✅ AI search returned %d jobs", len(all_jobs))
        
        # If we got enough results, we're done
        if len(all_jobs) >= results_per_page // 2:
            logger.info("✨ Got sufficient results from AI search")
            return all_jobs[:results_per_page]
    except Exception as e:
        logger.warning("AI search failed: %s, trying Adzuna backup", e)
    
    # Strategy 2: Adzuna API backup
    async with aiohttp.ClientSession() as session:
        if len(all_jobs) < results_per_page // 2:
            logger.info("🔄 Got only %d jobs, trying Adzuna API backup...", len(all_jobs))
            adzuna_jobs = await fetch_adzuna_jobs(session, what, where, results_per_page)
            
            for adzuna_job in adzuna_jobs:
                key = (adzuna_job.get("title", "").lower(), adzuna_job.get("company", "").lower())
                if key not in seen and key != ("", ""):
                    seen.add(key)
                    all_jobs.append(adzuna_job)
            
            logger.info("After Adzuna backup: %d total jobs", len(all_jobs))
        
        return all_jobs[:results_per_page]


# -------------------------
# Discord bot setup
# -------------------------

intents = discord.Intents.default()
# Needed for !commands to work with message content
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


def make_job_embed(job: Dict[str, Any]) -> discord.Embed:
    title = job.get("title") or "Untitled job"
    url = job.get("redirect_url")
    description = job.get("description") or ""
    if len(description) > 400:
        description = description[:397] + "..."

    # Create embed with quantum-themed color (purple/blue)
    embed = discord.Embed(
        title=f"🔬 {title}",
        url=url if url else None,
        description=description,
        color=0x7B68EE,  # Medium purple for quantum theme
    )

    company = job.get("company")
    location = job.get("location")
    created_at = job.get("created_at")
    category = job.get("category")
    salary_min = job.get("salary_min")
    salary_max = job.get("salary_max")
    source = job.get("source", "Job Board")

    if company:
        embed.add_field(name="🏢 Company", value=company, inline=True)
    if location:
        embed.add_field(name="📍 Location", value=location, inline=True)

    if salary_min or salary_max:
        salary_str = ""
        if salary_min and salary_max:
            salary_str = f"${salary_min:,.0f} – ${salary_max:,.0f}"
        elif salary_min:
            salary_str = f"from ${salary_min:,.0f}"
        elif salary_max:
            salary_str = f"up to ${salary_max:,.0f}"
        if salary_str:
            embed.add_field(name="💰 Salary", value=salary_str, inline=True)

    if category:
        embed.add_field(name="📂 Category", value=category, inline=True)

    # Add prominent apply link
    if url:
        embed.add_field(name="🔗 Apply", value=f"[**Click here to apply →**]({url})", inline=False)

    # Footer with source and date
    footer_text = f"Source: {source}"
    if created_at:
        try:
            # Try to format the date nicely
            if isinstance(created_at, str):
                date_obj = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                formatted_date = date_obj.strftime("%B %d, %Y")
                footer_text = f"{footer_text} | Posted: {formatted_date}"
            else:
                footer_text = f"{footer_text} | Posted: {created_at}"
        except:
            footer_text = f"{footer_text} | Posted: {created_at}"
    
    footer_text += " | Powered by QDC Jobs Bot"
    embed.set_footer(text=footer_text)

    return embed


@bot.event
async def on_ready():
    logger.info("Logged in as %s (ID: %s)", bot.user, bot.user.id)
    init_db()
    if not auto_post_jobs.is_running():
        auto_post_jobs.start()


# -------------------------
# Background task: auto‑post jobs
# -------------------------


@tasks.loop(hours=6)
async def auto_post_jobs():
    """
    Periodically fetch DEFAULT_SEARCH jobs and post new ones into JOBS_CHANNEL_ID.
    """
    await bot.wait_until_ready()

    if not JOBS_CHANNEL_ID:
        logger.warning("JOBS_CHANNEL_ID is not set; auto_post_jobs disabled.")
        return

    channel = bot.get_channel(JOBS_CHANNEL_ID)
    if channel is None:
        logger.warning("Jobs channel with ID %s not found.", JOBS_CHANNEL_ID)
        return

    logger.info(
        "Auto-posting jobs for search '%s' (location '%s')",
        DEFAULT_SEARCH,
        DEFAULT_LOCATION,
    )

    jobs = await fetch_jobs(
        what=DEFAULT_SEARCH,
        where=DEFAULT_LOCATION,
        results_per_page=RESULTS_PER_PAGE,
    )

    if not jobs:
        logger.info("No jobs returned by Adzuna auto-post search.")
        return

    # Process oldest - newest so feed reads chronologically
    for job in reversed(jobs):
        if not job.get("adzuna_id"):
            continue

        if is_job_posted(job["adzuna_id"]):
            continue

        # Save and mark as posted
        save_or_update_job(job, mark_posted=True, channel_id=channel.id)

        embed = make_job_embed(job)
        try:
            await channel.send(embed=embed)
        except Exception as e:
            logger.error("Failed to send job to Discord: %s", e)


# -------------------------
# Command parsing helpers
# -------------------------


def parse_jobs_query(raw_query: str):
    """
    Parse the argument string to !jobs into:
      - mode: None | "internship" | "postdoc"
      - what: search keywords to send to Adzuna
      - where: location string to send to Adzuna

    Patterns:
      - "" (empty)             -> default quantum hardware search
      - "internship"           -> quantum hardware internships
      - "postdoc"              -> quantum hardware postdocs
      - "internship control"   -> internships + extra keyword "control"
      - "postdoc @Germany"     -> postdocs in Germany
      - "rf engineer @Berlin"  -> generic custom search
    """
    raw_query = raw_query.strip()

    if not raw_query:
        # No args: just use default search and default location
        return None, DEFAULT_SEARCH, DEFAULT_LOCATION

    # Split off any "@ location" suffix
    if "@" in raw_query:
        left, right = raw_query.split("@", 1)
        left = left.strip()
        where = right.strip()
    else:
        left = raw_query
        where = ""

    tokens = left.split()
    if not tokens:
        # Shouldn't really happen, but be robust
        return None, DEFAULT_SEARCH, where or DEFAULT_LOCATION

    first = tokens[0].lower()
    rest = " ".join(tokens[1:]).strip()

    mode: Optional[str] = None

    if first in ("intern", "internship", "internships"):
        mode = "internship"
    elif first in ("postdoc", "postdocs", "post-doc", "post-doctoral", "postdoctoral"):
        mode = "postdoc"

    if mode is None:
        # Generic custom search: left side becomes "what"
        what = left
        return None, what, where

    # For special modes, base the search on quantum device keywords
    base = QUANTUM_DEVICE_KEYWORDS_DEFAULT

    if mode == "internship":
        what = f"{base} {INTERNSHIP_KEYWORDS}"
    elif mode == "postdoc":
        what = f"{base} {POSTDOC_KEYWORDS}"
    else:
        what = base  # fallback

    if rest:
        what = f"{what} {rest}"

    return mode, what, where


# -------------------------
# Commands
# -------------------------


@bot.command(name="help")
async def help_command(ctx: commands.Context):
    """
    Display help information about available commands.
    """
    embed = discord.Embed(
        title="QDC Job Bot - Commands",
        description="Find quantum computing and hardware job opportunities!",
        color=0x7B68EE,  # Medium purple
    )
    
    embed.add_field(
        name="!jobs [query]",
        value=(
            "Search for quantum hardware jobs. Defaults to quantum/hardware focus.\n"
            "**Examples:**\n"
            "• `!jobs` - Default quantum hardware search\n"
            "• `!jobs internship` - Quantum hardware internships\n"
            "• `!jobs postdoc` - Postdocs/research positions\n"
            "• `!jobs internship @Germany` - Internships in Germany\n"
            "• `!jobs rf engineer @Berlin` - Custom search"
        ),
        inline=False
    )
    
    embed.add_field(
        name="!internships [keywords] [@location]",
        value=(
            "Shortcut for quantum hardware internships.\n"
            "**Examples:**\n"
            "• `!internships` - All quantum internships\n"
            "• `!internships @Canada` - Internships in Canada\n"
            "• `!internships cryogenic @Switzerland` - Specific focus"
        ),
        inline=False
    )
    
    embed.add_field(
        name="!postdocs [keywords] [@location]",
        value=(
            "Shortcut for quantum hardware postdocs.\n"
            "**Examples:**\n"
            "• `!postdocs` - All quantum postdocs\n"
            "• `!postdocs @UK` - Postdocs in UK\n"
            "• `!postdocs nanofabrication @California` - Specific focus"
        ),
        inline=False
    )
    
    embed.add_field(
        name="!recentjobs [limit]",
        value=(
            "Show recent jobs from database (no new search).\n"
            "**Example:** `!recentjobs 10` (default: 5, max: 20)"
        ),
        inline=False
    )
    
    embed.add_field(
        name="!help",
        value="Show this help message",
        inline=False
    )
    
    embed.set_footer(text="Focus: Quantum Computing Jobs")
    
    await ctx.send(embed=embed)


@bot.command(name="jobs")
async def jobs_command(ctx: commands.Context, *, query: str = ""):
    """
    Search Adzuna for jobs and post them in the current channel.

    Usage examples:
      !jobs
          -> quantum / superconducting hardware roles
      !jobs internship
          -> quantum hardware internships
      !jobs postdoc
          -> quantum hardware postdocs / research fellows
      !jobs internship @Germany
          -> quantum hardware internships in Germany
      !jobs rf engineer @Berlin
          -> generic 'rf engineer' in Berlin
    """
    async with ctx.typing():
        mode, what, where = parse_jobs_query(query)

        jobs = await fetch_jobs(
            what=what,
            where=where,
            results_per_page=RESULTS_PER_PAGE,
        )

        if not jobs:
            await ctx.send("No jobs found for that query.")
            return

        # Save all jobs we just fetched (and mark as posted in this channel)
        for job in jobs:
            if not job.get("adzuna_id"):
                continue
            save_or_update_job(job, mark_posted=True, channel_id=ctx.channel.id)

        label = f"Mode: {mode}" if mode else f"Search: {what}"
        await ctx.send(f"Found {len(jobs)} jobs. {label}")

        # Show top N results (same as RESULTS_PER_PAGE)
        for job in jobs:
            embed = make_job_embed(job)
            await ctx.send(embed=embed)


@bot.command(name="recentjobs")
async def recent_jobs_command(ctx: commands.Context, limit: int = 5):
    """
    Show recent jobs from the Supabase database (no new API call).
    """
    async with ctx.typing():
        if limit <= 0:
            limit = 5
        if limit > 20:
            limit = 20  # just to avoid too much spam

        jobs = get_recent_jobs(limit)
        if not jobs:
            await ctx.send("No jobs stored yet.")
            return

        for job in jobs:
            embed = make_job_embed(job)
            await ctx.send(embed=embed)


# Convenience aliases so you can call `!internships` or `!postdocs` directly
@bot.command(name="internships")
async def internships_command(ctx: commands.Context, *, rest: str = ""):
    """
    Shortcut for `!jobs internship [rest]`.
    """
    await jobs_command(ctx, query=("internship " + rest).strip())


@bot.command(name="postdocs")
async def postdocs_command(ctx: commands.Context, *, rest: str = ""):
    """
    Shortcut for `!jobs postdoc [rest]`.
    """
    await jobs_command(ctx, query=("postdoc " + rest).strip())


# -------------------------
# Entrypoint
# -------------------------

def validate_config():
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set.")
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY must be set.")
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set.")


if __name__ == "__main__":
    validate_config()
    
    # Initialize clients after config validation
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    openai_client = AsyncOpenAI(api_key=OPENAI_API_KEY)
    
    init_db()
    bot.run(DISCORD_TOKEN)