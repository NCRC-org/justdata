#!/usr/bin/env python3
"""
AI analysis utilities for data analysis using Claude.
Shared across BranchSight, BizSight, and LendSight.
"""

import sys
import os
import json
import time
import threading
import numpy as np
from typing import List, Tuple, Dict, Any, Optional
from datetime import datetime

from justdata.shared.utils.env_utils import ai_disabled, refuse_if_ai_disabled


def _narrative_section() -> str:
    """The analyzer method that asked for this call (generate_key_findings
    gives "key_findings"), found by walking up the stack past generate_text."""
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_name
        if name.startswith("generate_") and name != "generate_text":
            return name[len("generate_"):]
        frame = frame.f_back
    return "unnamed"


def _failure_reason(exc: BaseException, stop_reason) -> str:
    """A short category for the narrative log; never the exception text."""
    if stop_reason == "max_tokens":
        return "max_tokens"
    kind = type(exc).__name__
    return {"RateLimitError": "rate_limit", "APITimeoutError": "timeout",
            "APIConnectionError": "connection", "InternalServerError": "server_error",
            "OverloadedError": "overloaded"}.get(kind, "no_text" if "no text" in str(exc) else kind)


def _log_narrative_call(section: str, model: str, max_tokens: int, started: float,
                        response=None, exc: BaseException = None) -> None:
    """One record per narrative call, keyed to the job (Workflow 13277127143):
    section, duration, stop reason, token counts and the failure reason. It
    goes to stdout (Cloud Run logs) and into the run's perf list, which the
    cache keeps and /report-data returns."""
    try:
        _record_narrative_call(section, model, max_tokens, started, response, exc)
    except Exception as log_error:  # logging must never break a narrative
        print(f"[narrative] log failed: {type(log_error).__name__}", flush=True)


def _record_narrative_call(section, model, max_tokens, started, response, exc):
    from justdata.shared.utils.perf import record_stage
    from justdata.shared.utils.query_context import current_app, current_job

    def plain(value, kind):
        return value if isinstance(value, kind) else None
    usage = getattr(response, "usage", None)
    stop = plain(getattr(response, "stop_reason", None), str)
    entry = {
        "stage": f"ai:{section}",
        "ms": round((time.perf_counter() - started) * 1000),
        "job": current_job(),
        "app": current_app(),
        "model": model,
        "max_tokens": max_tokens,
        "stop_reason": stop,
        "input_tokens": plain(getattr(usage, "input_tokens", None), int),
        "output_tokens": plain(getattr(usage, "output_tokens", None), int),
        "ok": exc is None,
        "failure": None if exc is None else _failure_reason(exc, stop),
    }
    # A reply that ends within 10% of its ceiling is the next one to be cut
    # off (Jad, 2026-10-13): flag it so the squeeze shows before a section
    # goes missing.
    out, cap = entry["output_tokens"], entry["max_tokens"]
    entry["near_limit"] = bool(exc is None and out is not None and isinstance(cap, int) and cap > 0
                               and out >= NEAR_LIMIT_SHARE * cap)
    record_stage(entry)
    print("[narrative] " + json.dumps(entry), flush=True)
    if entry["near_limit"]:
        print(f"[narrative] WARNING {entry['stage']} used {out} of {cap} output tokens "
              f"(job {entry['job']}); raise its max_tokens before it is cut off", flush=True)

# =============================================================================
# AI USAGE TRACKING
# =============================================================================
# Pricing per 1M tokens (as of Jan 2026)
AI_PRICING = {
    'claude-sonnet-5': {'input': 3.00, 'output': 15.00},
    # List price, early November 2026. Opus 5.5 and Haiku 5.5 verified 2026-12-12:
    # they match Anthropic's cost report to the cent.
    'claude-opus-5-5': {'input': 4.00, 'output': 20.00},
    'claude-haiku-5-5': {'input': 0.10, 'output': 0.50},
    'claude-sonnet-5-5': {'input': 2.00, 'output': 10.00},
    'claude-3-5-sonnet-20241022': {'input': 3.00, 'output': 15.00},
    'claude-3-opus-20240229': {'input': 15.00, 'output': 75.00},
    'claude-3-haiku-20240307': {'input': 0.25, 'output': 1.25},
}

# In-memory usage accumulator (flushed to BigQuery periodically). The lock
# guards the swap in _flush_ai_usage_to_bigquery: narrative calls run on several
# threads, and two flushes that copied the same buffer wrote every call twice
# (617 rows for 436 calls, 2026-12-11).
_ai_usage_buffer = []
_ai_usage_lock = threading.Lock()
_last_flush_time = None


# The narrative prompts and their max_tokens were written for replies without
# thinking. With thinking on (the model's default for harder prompts) a
# thinking block used part of max_tokens and table narratives were cut off
# mid-sentence.
NO_THINKING = {"type": "disabled"}

# Share of a call's max_tokens at or above which the narrative log warns.
NEAR_LIMIT_SHARE = 0.9


def response_text(response) -> str:
    """The reply's text. Joins the text blocks rather than reading content[0],
    which failed when a reply opened with a thinking block. A reply with no
    text, or one cut off at max_tokens, raises, so the caller treats it as a
    failed narrative and the page never shows half a sentence."""
    stop = getattr(response, "stop_reason", None)
    if stop == "max_tokens":
        raise Exception("reply was cut off at max_tokens")
    text = "".join(getattr(b, "text", "") for b in (response.content or [])
                   if getattr(b, "type", None) == "text")
    if not text.strip():
        raise Exception(f"reply had no text (stop_reason={stop})")
    return text


def log_ai_usage(
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    app_name: str = None,
    report_type: str = None
) -> dict:
    """
    Log AI API usage for cost tracking.
    
    Args:
        provider: 'claude'
        model: Model name used
        input_tokens: Number of input/prompt tokens
        output_tokens: Number of output/completion tokens
        app_name: Application that made the call (e.g., 'lendsight', 'bizsight')
        report_type: Type of report being generated

    Returns:
        dict with usage details and estimated cost
    """
    # Calculate cost
    pricing = AI_PRICING.get(model, AI_PRICING['claude-sonnet-5'])  # Default to Claude Sonnet pricing
    input_cost = (input_tokens / 1_000_000) * pricing['input']
    output_cost = (output_tokens / 1_000_000) * pricing['output']
    total_cost = input_cost + output_cost
    
    usage_record = {
        'timestamp': datetime.utcnow().isoformat(),
        'provider': provider,
        'model': model,
        'input_tokens': input_tokens,
        'output_tokens': output_tokens,
        'total_tokens': input_tokens + output_tokens,
        'input_cost_usd': round(input_cost, 6),
        'output_cost_usd': round(output_cost, 6),
        'total_cost_usd': round(total_cost, 6),
        'app_name': app_name or 'unknown',
        'report_type': report_type or 'unknown'
    }
    
    # Credit the run this call belongs to (a no-op outside an analysis).
    try:
        from justdata.shared.utils.query_context import add_ai_cost, current_app
        add_ai_cost(total_cost, input_tokens, output_tokens)
        # A call that names no app takes the app of the run it belongs to.
        if not usage_record['app_name'] or usage_record['app_name'] == 'unknown':
            usage_record['app_name'] = (current_app() or 'unknown').lower()
    except Exception:
        pass

    # Add to buffer
    with _ai_usage_lock:
        _ai_usage_buffer.append(usage_record)
    
    # Log to console for debugging
    print(f"[AI Usage] {provider}/{model}: {input_tokens}+{output_tokens} tokens = ${total_cost:.4f}")
    
    # Flush to BigQuery immediately (was 10, but data was lost on app restart)
    _flush_ai_usage_to_bigquery()
    
    return usage_record


def _flush_ai_usage_to_bigquery():
    """Flush accumulated AI usage to BigQuery, writing each call once.

    The buffer is swapped out under a lock before the insert, so a flush that
    runs at the same time takes only rows nobody else has. If the insert fails
    the rows are put back (ahead of newer ones) for the next flush."""
    global _ai_usage_buffer, _last_flush_time

    if ai_disabled():
        return
    with _ai_usage_lock:
        if not _ai_usage_buffer:
            return
        rows_to_insert, _ai_usage_buffer = _ai_usage_buffer, []

    unwritten = rows_to_insert
    try:
        from google.cloud import bigquery
        from google.oauth2 import service_account

        # Get credentials
        creds_json = os.environ.get('GOOGLE_APPLICATION_CREDENTIALS_JSON')
        if creds_json:
            creds_dict = json.loads(creds_json)
            credentials = service_account.Credentials.from_service_account_info(creds_dict)
            client = bigquery.Client(project='justdata-ncrc', credentials=credentials)
        else:
            client = bigquery.Client(project='justdata-ncrc')

        # Create table if it doesn't exist
        table_id = 'justdata-ncrc.firebase_analytics.ai_usage'

        try:
            client.get_table(table_id)
        except Exception:
            # Table doesn't exist, create it
            schema = [
                bigquery.SchemaField("timestamp", "STRING"),
                bigquery.SchemaField("provider", "STRING"),
                bigquery.SchemaField("model", "STRING"),
                bigquery.SchemaField("input_tokens", "INTEGER"),
                bigquery.SchemaField("output_tokens", "INTEGER"),
                bigquery.SchemaField("total_tokens", "INTEGER"),
                bigquery.SchemaField("input_cost_usd", "FLOAT"),
                bigquery.SchemaField("output_cost_usd", "FLOAT"),
                bigquery.SchemaField("total_cost_usd", "FLOAT"),
                bigquery.SchemaField("app_name", "STRING"),
                bigquery.SchemaField("report_type", "STRING"),
            ]
            table = bigquery.Table(table_id, schema=schema)
            client.create_table(table)
            print(f"[AI Usage] Created table {table_id}")

        # Insert rows
        print(f"[AI Usage] Attempting to insert {len(rows_to_insert)} rows to {table_id}")
        errors = client.insert_rows_json(table_id, rows_to_insert)

        if errors:
            # insert_rows_json reports failures per row; keep only those rows.
            bad = {e.get('index') for e in errors if isinstance(e, dict)}
            unwritten = [r for i, r in enumerate(rows_to_insert) if i in bad] or rows_to_insert
            print(f"[AI Usage] BigQuery insert errors: {errors}")
        else:
            unwritten = []
            _last_flush_time = datetime.utcnow()
            print(f"[AI Usage] SUCCESS: Flushed {len(rows_to_insert)} records to BigQuery")

    except Exception as e:
        # Don't fail the main operation if logging fails
        print(f"[AI Usage] Failed to flush to BigQuery: {e}")
    finally:
        if unwritten:
            with _ai_usage_lock:
                _ai_usage_buffer = unwritten + _ai_usage_buffer


def get_ai_usage_summary(days: int = 30) -> dict:
    """Get AI usage summary from BigQuery - tries ai_usage table first, falls back to usage_log estimates."""
    try:
        from google.cloud import bigquery
        from google.oauth2 import service_account
        
        creds_json = os.environ.get('GOOGLE_APPLICATION_CREDENTIALS_JSON')
        if creds_json:
            creds_dict = json.loads(creds_json)
            credentials = service_account.Credentials.from_service_account_info(creds_dict)
            client = bigquery.Client(project='justdata-ncrc', credentials=credentials)
        else:
            client = bigquery.Client(project='justdata-ncrc')
        
        # First try the detailed ai_usage table
        results = []
        source = 'ai_usage'
        try:
            query = f"""
            SELECT
                app_name,
                model,
                provider,
                COUNT(*) as request_count,
                SUM(input_tokens) as total_input_tokens,
                SUM(output_tokens) as total_output_tokens,
                SUM(total_tokens) as total_tokens,
                SUM(total_cost_usd) as total_cost_usd
            FROM `justdata-ncrc.firebase_analytics.ai_usage`
            WHERE TIMESTAMP(timestamp) >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {days} DAY)
            GROUP BY app_name, model, provider
            ORDER BY total_cost_usd DESC
            """
            results = list(client.query(query).result())
        except Exception:
            pass
        
        # If ai_usage is empty, fall back to estimated costs from usage_log
        if not results:
            source = 'usage_log_estimates'
            try:
                from justdata.shared.core.environment import cache_dataset
                fallback_query = f"""
                SELECT
                    app_name,
                    COUNT(*) as request_count,
                    SUM(ai_cost_usd) as total_cost_usd
                FROM `justdata-ncrc.{cache_dataset()}.usage_log`
                WHERE timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {days} DAY)
                    AND ai_cost_usd IS NOT NULL
                    AND ai_cost_usd > 0
                GROUP BY app_name
                ORDER BY total_cost_usd DESC
                """
                fallback_results = list(client.query(fallback_query).result())
                
                # Convert to expected format
                total_cost = sum(r.total_cost_usd or 0 for r in fallback_results)
                total_requests = sum(r.request_count or 0 for r in fallback_results)
                
                by_app = {}
                for r in fallback_results:
                    app = r.app_name or 'unknown'
                    by_app[app] = {
                        'requests': r.request_count or 0,
                        'tokens': 0,  # Not tracked in usage_log
                        'cost_usd': r.total_cost_usd or 0
                    }
                
                return {
                    'period_days': days,
                    'total_requests': total_requests,
                    'total_tokens': 0,
                    'total_cost_usd': round(total_cost, 4),
                    'by_app': by_app,
                    'by_model': [],  # Not tracked in usage_log
                    '_source': source
                }
            except Exception as fe:
                # Both queries failed
                return {
                    'period_days': days,
                    'total_requests': 0,
                    'total_tokens': 0,
                    'total_cost_usd': 0,
                    'by_app': {},
                    'by_model': [],
                    'error': str(fe)
                }
        
        # Process ai_usage results
        total_cost = sum(r.total_cost_usd or 0 for r in results)
        total_requests = sum(r.request_count or 0 for r in results)
        total_tokens = sum(r.total_tokens or 0 for r in results)
        
        by_app = {}
        by_model = {}
        for r in results:
            app = r.app_name or 'unknown'
            model = r.model or 'unknown'
            
            if app not in by_app:
                by_app[app] = {'requests': 0, 'tokens': 0, 'cost_usd': 0}
            by_app[app]['requests'] += r.request_count or 0
            by_app[app]['tokens'] += r.total_tokens or 0
            by_app[app]['cost_usd'] += r.total_cost_usd or 0
            
            if model not in by_model:
                by_model[model] = {'requests': 0, 'tokens': 0, 'cost_usd': 0, 'provider': r.provider}
            by_model[model]['requests'] += r.request_count or 0
            by_model[model]['tokens'] += r.total_tokens or 0
            by_model[model]['cost_usd'] += r.total_cost_usd or 0
        
        by_model_list = [{'model': k, **v} for k, v in by_model.items()]
        
        return {
            'period_days': days,
            'total_requests': total_requests,
            'total_tokens': total_tokens,
            'total_cost_usd': round(total_cost, 4),
            'by_app': by_app,
            'by_model': by_model_list,
            '_source': source
        }
    except Exception as e:
        return {
            'period_days': days,
            'total_requests': 0,
            'total_tokens': 0,
            'total_cost_usd': 0,
            'by_app': {},
            'by_model': [],
            'error': str(e)
        }

def convert_numpy_types(obj):
    """Convert numpy types to native Python types for JSON serialization."""
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    elif isinstance(obj, np.integer):
        return int(obj)
    elif isinstance(obj, np.floating):
        return float(obj)
    elif isinstance(obj, np.ndarray):
        return obj.tolist()
    elif isinstance(obj, dict):
        # Convert dictionary, ensuring keys are strings (JSON requirement)
        # and values are properly converted
        # CRITICAL: JSON requires ALL keys to be strings to avoid comparison errors
        result = {}
        for key, value in obj.items():
            # Convert key to string if it's not already a string (JSON requires string keys)
            if isinstance(key, str):
                key_str = key
            elif isinstance(key, (int, np.integer)):
                key_str = str(int(key))
            elif isinstance(key, (float, np.floating)):
                key_str = str(float(key))
            elif isinstance(key, bool):
                key_str = str(key)
            else:
                # For any other type, convert to string
                key_str = str(key)
            result[key_str] = convert_numpy_types(value)
        return result
    elif isinstance(obj, list):
        return [convert_numpy_types(item) for item in obj]
    elif isinstance(obj, (int, float, str, bool, type(None))):
        # Already a native Python type
        return obj
    else:
        # For any other type, try to convert to string as fallback
        try:
            # If it's a numeric type, try to convert
            if hasattr(obj, '__int__'):
                return int(obj)
            elif hasattr(obj, '__float__'):
                return float(obj)
        except:
            pass
        return obj

def ask_ai(
    prompt: str,
    ai_provider: str = "claude",
    model: str = None,
    api_key: str = None,
    app_name: str = None,
    report_type: str = None,
    max_tokens: int = 4000,
    temperature: float = None,
) -> str:
    """
    Send a prompt to Claude and return the response.

    Args:
        prompt: The prompt to send
        ai_provider: 'claude' (the only supported provider)
        model: Specific model to use (optional)
        api_key: API key (optional, defaults to env var)
        app_name: Application name for usage tracking
        report_type: Report type for usage tracking
        max_tokens: Maximum tokens to generate (default 4000)
        temperature: Accepted for caller compatibility but not sent to the
            API -- current Claude models reject a temperature parameter
            ("temperature is deprecated for this model").

    Returns:
        The AI response text
    """
    refuse_if_ai_disabled()
    if ai_provider != "claude":
        raise Exception(f"Unsupported AI provider: {ai_provider}")

    if not api_key:
        # Check both CLAUDE_API_KEY and ANTHROPIC_API_KEY for compatibility
        api_key = os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")

    # Strip any whitespace/newlines from API key (prevents "Illegal header value" errors)
    if api_key:
        api_key = api_key.strip()

    if not api_key:
        raise Exception(f"No API key found for provider: {ai_provider}")

    try:
        try:
            import anthropic
        except ImportError:
            raise Exception("anthropic module not installed. Install it with: pip install anthropic")
        client = anthropic.Anthropic(api_key=api_key)
        if not model:
            model = "claude-sonnet-5"
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
            thinking=NO_THINKING,
        )

        # Log usage
        if hasattr(response, 'usage') and response.usage:
            log_ai_usage(
                provider='claude',
                model=model,
                input_tokens=response.usage.input_tokens or 0,
                output_tokens=response.usage.output_tokens or 0,
                app_name=app_name,
                report_type=report_type
            )

        return response_text(response)
    except Exception as e:
        raise Exception(f"Error calling {ai_provider.upper()} API: {e}")


NCRC_STYLE_GUIDE = """
        NCRC STYLE GUIDE (apply to all narrative output):
        - Keep sentences short and direct. Maximum one subordinate clause per sentence.
        - If a sentence exceeds 30 words, break it into two sentences.
        - State the finding first, then the explanation. Do not front-load qualifiers.
        - Do not hedge excessively. Use "suggest," "appear to," or "may indicate" no more than once per paragraph. After that, state findings directly.
        - Prefer periods over semicolons. Use semicolons only to separate items in a complex list.
        - Do not use the Oxford comma (no comma before "and" or "or" in a series).
        - Do not insert commas before dependent clauses that complete the main thought. When in doubt, omit the comma.
        - One sentence maximum for table or chart introductions. Lead with what the data shows, not what the visual element is.
        - Do not separately describe a chart and its underlying table when they show the same data.
        - Professional, objective, measured tone. No promotional language.
        - Avoid adjectives that editorialize: "dramatic," "alarming," "impressive," "significant" (unless statistically significant). Let the data speak.
        - Do not use em-dashes. Use commas, periods or colons instead.
        - Do not use emoticons or emoji.
        """


class AIAnalyzer:
    """Base AI analyzer class for all applications."""

    def __init__(self, ai_provider: str = "claude", model: str = None, api_key: str = None,
                 style_guide: str = None, app_name: str = None):
        self.provider = ai_provider
        self.model = model
        # Prepended to every prompt this analyzer sends. All four report apps pass
        # NCRC_STYLE_GUIDE; leave it unset for prompts that should go through as written.
        self.style_guide = style_guide
        self.app_name = app_name
        refuse_if_ai_disabled()
        if ai_provider != "claude":
            raise Exception(f"Unsupported AI provider: {ai_provider}")
        # Check both CLAUDE_API_KEY and ANTHROPIC_API_KEY for compatibility
        self.api_key = api_key or os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")

        # Strip any whitespace/newlines from API key (prevents "Illegal header value" errors)
        if self.api_key:
            self.api_key = self.api_key.strip()

        if not self.api_key:
            raise Exception(f"No API key found for provider: {ai_provider}")

        # Set default models
        if not self.model:
            self.model = "claude-sonnet-5"

    def _call_ai(self, prompt: str, max_tokens: int = 1000, temperature: float = 0.3,
                  app_name: str = None, report_type: str = None, model: str = None,
                  effort: str = None) -> str:
        """Make a call to Claude with usage tracking.

        Prepends this analyzer's style guide when it has one, so every narrative
        path gets it regardless of whether the caller went through generate_text.

        temperature is accepted for caller compatibility but not sent to the
        API -- current Claude models reject a temperature parameter
        ("temperature is deprecated for this model").
        """
        if self.style_guide:
            prompt = self.style_guide + "\n" + prompt
        call_model = model or self.model
        refuse_if_ai_disabled()
        section = _narrative_section()
        started = time.perf_counter()
        response = None
        try:
            try:
                import anthropic
            except ImportError:
                raise Exception("anthropic module not installed. Install it with: pip install anthropic")
            client = anthropic.Anthropic(api_key=self.api_key)
            # effort: for models whose thinking cannot be turned off (Claude
            # Opus 5.5, the woven narrative, 2026-12-07); effort sets its depth
            # and the thinking parameter is left out.
            depth = {"output_config": {"effort": effort}} if effort else {"thinking": NO_THINKING}
            response = client.messages.create(
                model=call_model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": prompt}],
                **depth,
            )

            # Log usage
            if hasattr(response, 'usage') and response.usage:
                log_ai_usage(
                    provider='claude',
                    model=call_model,
                    input_tokens=response.usage.input_tokens or 0,
                    output_tokens=response.usage.output_tokens or 0,
                    app_name=app_name or getattr(self, 'app_name', None),
                    # The narrative section that asked (key_findings, ...) when the
                    # caller named no report type, so Analytics can split AI cost
                    # by section.
                    report_type=report_type or section
                )

            text = response_text(response).strip()
            _log_narrative_call(section, call_model, max_tokens, started, response)
            return text
        except Exception as e:
            _log_narrative_call(section, call_model, max_tokens, started, response, e)
            error_msg = f"Error calling {self.provider} API: {e}"
            print(error_msg)
            import traceback
            traceback.print_exc()
            # Re-raise the exception so calling code can handle it
            raise Exception(error_msg) from e
        
    def generate_text(self, prompt: str, max_tokens: int = 1000, temperature: float = 0.3,
                      app_name: str = None, report_type: str = None) -> str:
        """Generate narrative text. The style guide is applied in _call_ai."""
        return self._call_ai(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            app_name=app_name or self.app_name,
            report_type=report_type,
        )

    def generate_executive_summary(self, data: Dict[str, Any]) -> str:
        """Generate an executive summary of the analysis."""
        raise NotImplementedError("Subclasses must implement generate_executive_summary")
        
    def generate_key_findings(self, data: Dict[str, Any]) -> str:
        """Generate key findings from the analysis."""
        raise NotImplementedError("Subclasses must implement generate_key_findings")
        
    def generate_trends_analysis(self, data: Dict[str, Any]) -> str:
        """Generate trends analysis."""
        raise NotImplementedError("Subclasses must implement generate_trends_analysis")

