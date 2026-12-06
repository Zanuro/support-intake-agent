"""Vercel Python function: the web demo API (PRD 002). Settings come from the project's
environment variables (INTAKE_*); the page itself is served from `public/` by Vercel's CDN."""

from intake_agent.web.composition import app_from_environment

app = app_from_environment()
