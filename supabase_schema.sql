-- Supabase table schema for QDC Job Scraper Bot
-- Run this in your Supabase SQL Editor to create the jobs table

CREATE TABLE IF NOT EXISTS jobs (
    id BIGSERIAL PRIMARY KEY,
    adzuna_id TEXT NOT NULL UNIQUE,
    title TEXT,
    company TEXT,
    location TEXT,
    description TEXT,
    redirect_url TEXT,
    created_at TIMESTAMPTZ,
    category TEXT,
    salary_min REAL,
    salary_max REAL,
    source TEXT DEFAULT 'adzuna',
    search_query TEXT,
    posted_to_discord BOOLEAN DEFAULT FALSE,
    posted_channel_id BIGINT,
    posted_at TIMESTAMPTZ,
    inserted_at TIMESTAMPTZ DEFAULT NOW()
);

-- Create index on adzuna_id for faster lookups
CREATE INDEX IF NOT EXISTS idx_jobs_adzuna_id ON jobs(adzuna_id);

-- Create index on posted_to_discord for filtering
CREATE INDEX IF NOT EXISTS idx_jobs_posted ON jobs(posted_to_discord);

-- Create index on created_at for sorting recent jobs
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at DESC);
