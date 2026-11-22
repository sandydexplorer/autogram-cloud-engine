"""
src/gemini_client.py

Robust, Auto-Discovering Gemini API Client with Bulletproof JSON Parsing & Failover.
- Dynamically queries Gemini Models API for active generateContent-capable Flash models.
- Strictly filters out specialty models (-tts, -image, embedding, imagen, aqa, learnlm).
- Prioritizes newest active flash/flash-lite models (e.g. gemini-3.5-flash-lite, gemini-3.8-flash, and future >3.8).
- Merges dynamically discovered models with an updated static fallback chain.
- Sets maxOutputTokens=4096 by default to prevent mid-string truncation (Unterminated string).
- Validates and parses JSON INSIDE the model retry loop: if a model returns truncated/unparseable JSON
  or missing required keys, automatically catches the error and retries with the next candidate model.
- Automatically catches HTTP 404 (model deprecated/not found), 429 (rate-limited), and 5xx errors,
  seamlessly skipping to the next candidate model.
- Bulletproof JSON extraction & parsing: enforces responseMimeType="application/json", strips markdown fences,
  sanitizes control characters, and loads with strict=False to tolerate raw newlines in string literals.
"""

import os
import re
import json
import time
import logging
from typing import List, Dict, Any, Optional, Tuple, Union

import requests

logger = logging.getLogger("autogram.gemini_client")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

# Static fallback chain (preferred models in priority order)
STATIC_FALLBACK_MODELS: List[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
]

DEFAULT_MAX_OUTPUT_TOKENS: int = 4096

# In-memory cache for discovered models to prevent redundant API queries in a single run
_DISCOVERED_MODELS_CACHE: Optional[List[str]] = None
_CACHE_TIMESTAMP: float = 0.0
_CACHE_TTL_SECONDS: float = 300.0  # 5 minutes


def _parse_model_version(model_name: str) -> float:
    """Extracts major.minor version number as a float (e.g. 'gemini-3.8-flash' -> 3.8)."""
    match = re.search(r'(\d+(?:\.\d+)?)', model_name)
    return float(match.group(1)) if match else 0.0


def clean_and_parse_json(raw_text: str) -> Union[Dict[str, Any], List[Any]]:
    """
    Bulletproof JSON parsing for LLM outputs:
    - Strips markdown code fences (```json ... ``` or ``` ... ```)
    - Isolates outer JSON object/array if conversational text wraps the payload
    - Sanitizes null bytes
    - Parses with json.loads(cleaned_text, strict=False) to allow raw unescaped newlines and tabs
    - Fallback repairs unescaped backslashes if standard parsing fails
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("Cannot parse JSON from empty or whitespace-only response.")

    cleaned = raw_text.strip()

    # 1. Strip markdown fences if present
    fence_pattern = r"```(?:json)?\s*([\s\S]*?)\s*```"
    match = re.search(fence_pattern, cleaned, flags=re.IGNORECASE)
    if match:
        cleaned = match.group(1).strip()
    else:
        # Strip leading and trailing fences if unmatched
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    # 2. Extract outermost JSON object {...} or array [...]
    start_brace = cleaned.find("{")
    end_brace = cleaned.rfind("}")
    start_bracket = cleaned.find("[")
    end_bracket = cleaned.rfind("]")

    if start_brace != -1 and (start_bracket == -1 or start_brace < start_bracket):
        if end_brace != -1 and end_brace > start_brace:
            cleaned = cleaned[start_brace : end_brace + 1]
    elif start_bracket != -1:
        if end_bracket != -1 and end_bracket > start_bracket:
            cleaned = cleaned[start_bracket : end_bracket + 1]

    # 3. Sanitize null bytes
    cleaned = cleaned.replace("\x00", "")

    # 4. Attempt strict=False parsing (allows literal control characters \n, \r, \t inside strings)
    try:
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError as primary_err:
        logger.debug(f"Initial strict=False JSON parse failed ({primary_err}). Attempting backslash repair...")
        # 5. Fallback repair: escape invalid backslashes (e.g., C:\path or \a or lone backslashes)
        # Valid JSON escapes: ", \, /, b, f, n, r, t, uXXXX
        repaired = re.sub(r'\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4})', r'\\\\', cleaned)
        try:
            return json.loads(repaired, strict=False)
        except json.JSONDecodeError:
            logger.debug(f"Failed to parse cleaned JSON snippet:\n{cleaned[:300]}...")
            raise primary_err


def discover_flash_models(api_key: Optional[str] = None, force_refresh: bool = False) -> List[str]:
    """
    Dynamically queries the Gemini Models API to discover available generateContent-capable
    flash models. Filters out specialty/non-text models (-tts, -image, embedding, imagen, aqa, learnlm).
    Prioritizes models by version (preferring latest flash-lite and flash), merged with STATIC_FALLBACK_MODELS.

    Falls back seamlessly to STATIC_FALLBACK_MODELS if discovery fails for any reason.
    """
    global _DISCOVERED_MODELS_CACHE, _CACHE_TIMESTAMP

    now = time.time()
    if not force_refresh and _DISCOVERED_MODELS_CACHE and (now - _CACHE_TIMESTAMP < _CACHE_TTL_SECONDS):
        return list(_DISCOVERED_MODELS_CACHE)

    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        logger.warning("GEMINI_API_KEY is not set; using static fallback model list.")
        return list(STATIC_FALLBACK_MODELS)

    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
    discovered_flash: List[str] = []

    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            models_list = data.get("models", [])
            for item in models_list:
                name = item.get("name", "").replace("models/", "").strip()
                display_name = item.get("displayName", "")
                methods = item.get("supportedGenerationMethods", [])

                if "generateContent" not in methods:
                    continue

                combined_text = f"{name} {display_name}".lower()
                if "flash" not in combined_text:
                    continue

                # Strictly filter out non-text generation, TTS, image-generation, and embedding models
                unwanted_substrings = [
                    "embedding", "imagen", "aqa", "learnlm",
                    "-tts", "tts", "-image", "image"
                ]
                if any(unwanted in combined_text for unwanted in unwanted_substrings):
                    continue

                if name and name not in discovered_flash:
                    discovered_flash.append(name)

            logger.info(f"Dynamically discovered {len(discovered_flash)} valid Flash text model(s) from Gemini API.")
        else:
            logger.warning(
                f"Gemini models.list returned HTTP {resp.status_code}: {resp.text[:200]}. "
                f"Falling back to static models."
            )
    except Exception as e:
        logger.warning(f"Error querying Gemini Models API ({e}). Falling back to static models.")

    # Sort and rank discovered models:
    # 1. Models newer than 3.8 (future active versions, e.g. 4.0)
    ultra_new = [m for m in discovered_flash if _parse_model_version(m) > 3.8]
    ultra_new.sort(key=lambda m: (_parse_model_version(m), 1 if "flash-lite" in m else 0), reverse=True)

    # 2. Remaining active models (version <= 3.8 and not in STATIC_FALLBACK_MODELS)
    remaining = [
        m for m in discovered_flash
        if m not in ultra_new and m not in STATIC_FALLBACK_MODELS
    ]
    remaining.sort(key=lambda m: (_parse_model_version(m), 1 if "flash-lite" in m else 0), reverse=True)

    # Merge chain: ultra-new -> STATIC_FALLBACK_MODELS (priority list) -> remaining discovered models
    final_chain: List[str] = []
    for m in ultra_new:
        if m not in final_chain:
            final_chain.append(m)

    for m in STATIC_FALLBACK_MODELS:
        if m not in final_chain:
            final_chain.append(m)

    for m in remaining:
        if m not in final_chain:
            final_chain.append(m)

    _DISCOVERED_MODELS_CACHE = final_chain
    _CACHE_TIMESTAMP = now
    return list(final_chain)


# Backward-compatible alias
discover_models = discover_flash_models


def generate_json(
    prompt: str,
    api_key: Optional[str] = None,
    generation_config: Optional[Dict[str, Any]] = None,
    required_keys: Optional[List[str]] = None,
    timeout: int = 30
) -> Union[Dict[str, Any], List[Any]]:
    """
    Executes a structured JSON generation prompt against Gemini with safe failover:
    - Parses & validates JSON INSIDE the retry loop. If a model returns truncated
      JSON (JSONDecodeError), empty parts (ValueError), or missing required keys,
      logs a warning and automatically falls back to the next model.
    - Sets maxOutputTokens=4096 by default to prevent mid-string cutoffs.
    - Skips HTTP 404 (deprecated), 429 (rate-limited), and 5xx (server error).

    Returns:
        Parsed JSON dictionary or list.
    Raises:
        RuntimeError: if all models in the fallback chain fail or return unparseable output.
    """
    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    config = dict(generation_config or {})
    config["responseMimeType"] = "application/json"
    if "maxOutputTokens" not in config:
        config["maxOutputTokens"] = DEFAULT_MAX_OUTPUT_TOKENS

    payload: Dict[str, Any] = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": config
    }

    models_to_try = discover_flash_models(api_key=key)
    logger.info(f"Gemini JSON generation fallback chain: {models_to_try}")

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={key}"
        try:
            logger.info(f"Querying Gemini JSON model: '{model_name}'...")
            resp = requests.post(url, json=payload, timeout=timeout)

            if resp.status_code == 200:
                data = resp.json()
                try:
                    candidates = data.get("candidates", [])
                    if not candidates:
                        raise ValueError("No candidates returned in Gemini response.")
                    parts = candidates[0].get("content", {}).get("parts", [])
                    raw_text = "".join(p.get("text", "") for p in parts if "text" in p)
                    if not raw_text.strip():
                        raise ValueError("Candidate part text is empty.")

                    # Parse JSON inside the model loop
                    parsed = clean_and_parse_json(raw_text)

                    # Validate required keys if requested
                    if required_keys and isinstance(parsed, dict):
                        missing = [k for k in required_keys if k not in parsed]
                        if missing:
                            raise ValueError(f"Missing required JSON keys: {missing}")

                    logger.info(f"Gemini JSON generation & parsing succeeded using model '{model_name}'.")
                    return parsed
                except (json.JSONDecodeError, ValueError, KeyError, IndexError) as parse_err:
                    logger.warning(
                        f"Model '{model_name}' returned truncated or unparseable JSON ({parse_err}). "
                        f"Retrying with next model in fallback chain..."
                    )
                    continue

            elif resp.status_code == 404:
                logger.warning(f"Model '{model_name}' returned HTTP 404 (Not Found / Deprecated). Skipping to next model...")
                continue
            elif resp.status_code == 429:
                logger.warning(f"Model '{model_name}' returned HTTP 429 (Rate Limited / Quota). Skipping to next model...")
                time.sleep(1)
                continue
            elif resp.status_code in (500, 502, 503, 504):
                logger.warning(f"Model '{model_name}' returned HTTP {resp.status_code} (Server Error). Skipping to next model...")
                time.sleep(1)
                continue
            else:
                logger.warning(
                    f"Model '{model_name}' returned HTTP {resp.status_code}: {resp.text[:200]}. Skipping to next model..."
                )
                continue

        except requests.exceptions.RequestException as req_err:
            logger.warning(f"Network error querying '{model_name}': {req_err}. Skipping to next model...")
            continue
        except Exception as e:
            logger.warning(f"Unexpected error querying '{model_name}': {e}. Skipping to next model...")
            continue

    raise RuntimeError(
        f"All Gemini model endpoints failed, timed out, or returned invalid JSON. Attempted: {models_to_try}"
    )


def generate_text(
    prompt: str,
    api_key: Optional[str] = None,
    generation_config: Optional[Dict[str, Any]] = None,
    timeout: int = 30
) -> str:
    """
    Executes a text generation prompt against Gemini using the dynamic model chain.
    Validates output inside the model retry loop and enforces maxOutputTokens=4096 by default.
    """
    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    config = dict(generation_config or {})
    if "maxOutputTokens" not in config:
        config["maxOutputTokens"] = DEFAULT_MAX_OUTPUT_TOKENS

    payload: Dict[str, Any] = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": config
    }

    models_to_try = discover_flash_models(api_key=key)
    logger.info(f"Gemini text generation fallback chain: {models_to_try}")

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={key}"
        try:
            logger.info(f"Querying Gemini text model: '{model_name}'...")
            resp = requests.post(url, json=payload, timeout=timeout)

            if resp.status_code == 200:
                data = resp.json()
                try:
                    candidates = data.get("candidates", [])
                    if not candidates:
                        raise ValueError("No candidates returned in Gemini response.")
                    parts = candidates[0].get("content", {}).get("parts", [])
                    text_parts = [p.get("text", "") for p in parts if "text" in p]
                    full_text = "".join(text_parts).strip()
                    if not full_text:
                        raise ValueError("Candidate text is empty.")
                    logger.info(f"Gemini text query succeeded using model: '{model_name}'.")
                    return full_text
                except (KeyError, IndexError, ValueError) as err:
                    logger.warning(
                        f"Model '{model_name}' returned empty or invalid response ({err}). "
                        f"Skipping to next model..."
                    )
                    continue
            elif resp.status_code == 404:
                logger.warning(f"Model '{model_name}' returned HTTP 404 (Not Found / Deprecated). Skipping to next model...")
                continue
            elif resp.status_code == 429:
                logger.warning(f"Model '{model_name}' returned HTTP 429 (Rate Limited / Quota). Skipping to next model...")
                time.sleep(1)
                continue
            elif resp.status_code in (500, 502, 503, 504):
                logger.warning(f"Model '{model_name}' returned HTTP {resp.status_code} (Server Error). Skipping to next model...")
                time.sleep(1)
                continue
            else:
                logger.warning(
                    f"Model '{model_name}' returned HTTP {resp.status_code}: {resp.text[:200]}. Skipping to next model..."
                )
                continue
        except requests.exceptions.RequestException as req_err:
            logger.warning(f"Network error querying '{model_name}': {req_err}. Skipping to next model...")
            continue
        except Exception as e:
            logger.warning(f"Unexpected error querying '{model_name}': {e}. Skipping to next model...")
            continue

    raise RuntimeError(f"All Gemini model endpoints failed or were rate limited. Attempted: {models_to_try}")


def query_gemini(
    payload: Dict[str, Any],
    api_key: Optional[str] = None,
    timeout: int = 30
) -> Tuple[Dict[str, Any], str]:
    """
    Low-level executor against the Gemini API using dynamic fallback chain.
    Maintained for backward compatibility.
    """
    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    models_to_try = discover_flash_models(api_key=key)

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={key}"
        try:
            resp = requests.post(url, json=payload, timeout=timeout)
            if resp.status_code == 200:
                return resp.json(), model_name
            elif resp.status_code in (404, 429, 500, 502, 503, 504):
                continue
        except Exception:
            continue

    raise RuntimeError(f"All Gemini model endpoints failed. Attempted: {models_to_try}")
