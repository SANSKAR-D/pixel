# ADR-002: Use Gemini Developer API Key for Model Access

- **Status:** Accepted
- **Date:** 2026-12-13

## Context

Pixel runs on a single owner's laptop (`127.0.0.1`) with Gemini as the cloud reasoning backend. We need a low-friction authentication method that works with `google-adk` and `google-genai` locally without requiring full GCP IAM/project provisioning.

## Decision

Use a **Gemini Developer API key** via `GEMINI_API_KEY` (with `GOOGLE_GENAI_USE_VERTEXAI=FALSE`) stored in a gitignored `.env` file (templated by `.env.example`) or the local environment/keyring.

## Alternatives Considered

- **Vertex AI (`GOOGLE_GENAI_USE_VERTEXAI=TRUE`):** Enterprise IAM, VPC controls, and GCP billing, but adds setup overhead (GCP project, region, `gcloud` auth/service accounts) unnecessary for a single-user local assistant.

## Consequences

- Local setup requires only a single `GEMINI_API_KEY` in `.env` (never committed).
- Both `google-genai` and `adk run` / `adk web` automatically discover the key from the root `.env`.

## Revisit When

Pixel needs Vertex AI-specific features (enterprise quotas, regional data residency, GCP IAM, or Vertex RAG/Agent Engine).
