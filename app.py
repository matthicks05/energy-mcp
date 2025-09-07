#!/usr/bin/env python3
"""
Energy MCP Server with Gradio Interface

Provides both:
1. MCP server endpoints for AI agents to consume
2. Gradio web interface for manual testing and exploration

This app exposes Smart Meter Texas energy data through MCP protocol
and provides a user-friendly interface for testing the MCP tools.
"""

import asyncio
import json
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import gradio as gr
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

# Import PDF extraction module
from pdf_extraction import process_energy_pdf

# Load environment variables
load_dotenv()

# Database connection configuration
DB_CONFIG = {
    'host': os.getenv('SUPABASE_DB_HOST'),
    'port': os.getenv('SUPABASE_DB_PORT', '5432'),
    'database': os.getenv('SUPABASE_DB_NAME'),
    'user': os.getenv('SUPABASE_DB_USER'),
    'password': os.getenv('SUPABASE_DB_PASSWORD')
}

def get_db_connection():
    """Create and return a database connection."""
    return psycopg2.connect(**DB_CONFIG)

def execute_query(query: str, params: tuple = None) -> List[Dict[str, Any]]:
    """Execute a database query and return results as list of dictionaries."""
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

# MCP Tool Functions (same as before)
async def query_energy_data(
    aggregation: str = "daily",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    metrics: List[str] = ["sum", "avg", "count"],
    limit: int = 100
) -> str:
    """Query energy usage data with flexible filters and aggregations."""
    try:
        # Build WHERE clause
        where_conditions = []
        params = []
        
        if start_date:
            where_conditions.append("usage_datetime >= %s")
            params.append(start_date)
        
        if end_date:
            where_conditions.append("usage_datetime <= %s")
            params.append(end_date + " 23:59:59")
        
        where_clause = "WHERE " + " AND ".join(where_conditions) if where_conditions else ""
        
        # Build query based on aggregation
        if aggregation == "raw":
            query = f"""
            SELECT 
                usage_datetime, 
                usage_kwh, 
                estimated_actual,
                email_type,
                source_filename
            FROM energy_usage
            {where_clause}
            ORDER BY usage_datetime DESC
            LIMIT %s
            """
            params.append(limit)
        else:
            # Define aggregation periods
            agg_map = {
                "hourly": "DATE_TRUNC('hour', usage_datetime)",
                "daily": "DATE_TRUNC('day', usage_datetime)", 
                "monthly": "DATE_TRUNC('month', usage_datetime)"
            }
            
            group_by = agg_map.get(aggregation, "DATE_TRUNC('day', usage_datetime)")
            
            # Build metrics
            metric_map = {
                "sum": "SUM(usage_kwh) as total_kwh",
                "avg": "AVG(usage_kwh) as avg_kwh", 
                "min": "MIN(usage_kwh) as min_kwh",
                "max": "MAX(usage_kwh) as max_kwh",
                "count": "COUNT(*) as interval_count"
            }
            
            selected_metrics = [metric_map[m] for m in metrics if m in metric_map]
            metrics_clause = ", ".join(selected_metrics) if selected_metrics else "COUNT(*) as interval_count"
            
            query = f"""
            SELECT 
                {group_by} as period,
                {metrics_clause}
            FROM energy_usage
            {where_clause}
            GROUP BY {group_by}
            ORDER BY period DESC
            LIMIT %s
            """
            params.append(limit)
        
        results = execute_query(query, tuple(params))
        
        return json.dumps({
            "query_parameters": {
                "aggregation": aggregation,
                "start_date": start_date,
                "end_date": end_date,
                "metrics": metrics,
                "limit": limit
            },
            "result_count": len(results),
            "data": results
        }, default=str, indent=2)
        
    except Exception as e:
        return json.dumps({"error": f"Query failed: {str(e)}"}, indent=2)

async def get_usage_summary(
    period: str = "all",
    date: Optional[str] = None
) -> str:
    """Get quick overview of energy usage data."""
    try:
        if period == "all":
            query = """
            SELECT 
                COUNT(*) as total_records,
                MIN(usage_datetime) as earliest_date,
                MAX(usage_datetime) as latest_date,
                COUNT(DISTINCT DATE(usage_datetime)) as unique_days,
                COUNT(DISTINCT DATE_TRUNC('month', usage_datetime)) as unique_months,
                SUM(usage_kwh) as total_kwh,
                AVG(usage_kwh) as avg_interval_kwh,
                MAX(usage_kwh) as peak_interval_kwh,
                MIN(usage_kwh) as min_interval_kwh,
                STDDEV(usage_kwh) as stddev_kwh
            FROM energy_usage
            """
            params = ()
        
        elif period == "month" and date:
            query = """
            SELECT 
                DATE_TRUNC('month', usage_datetime) as month,
                COUNT(*) as total_records,
                COUNT(DISTINCT DATE(usage_datetime)) as days_with_data,
                SUM(usage_kwh) as total_kwh,
                AVG(usage_kwh) as avg_interval_kwh,
                MAX(usage_kwh) as peak_interval_kwh,
                MIN(usage_kwh) as min_interval_kwh,
                SUM(usage_kwh) / COUNT(DISTINCT DATE(usage_datetime)) as avg_daily_kwh
            FROM energy_usage
            WHERE DATE_TRUNC('month', usage_datetime) = DATE_TRUNC('month', %s::date)
            GROUP BY DATE_TRUNC('month', usage_datetime)
            """
            params = (date,)
        
        elif period == "day" and date:
            query = """
            SELECT 
                DATE(usage_datetime) as day,
                COUNT(*) as total_records,
                SUM(usage_kwh) as total_kwh,
                AVG(usage_kwh) as avg_interval_kwh,
                MAX(usage_kwh) as peak_interval_kwh,
                MIN(usage_kwh) as min_interval_kwh,
                (ARRAY_AGG(usage_start_time ORDER BY usage_kwh DESC))[1] as peak_usage_time
            FROM energy_usage
            WHERE DATE(usage_datetime) = %s::date
            GROUP BY DATE(usage_datetime)
            """
            params = (date,)
        
        else:
            return json.dumps({"error": "Invalid period or missing date parameter"}, indent=2)
        
        results = execute_query(query, params)
        
        return json.dumps({
            "summary_type": period,
            "date_filter": date,
            "data": results[0] if results else None
        }, default=str, indent=2)
        
    except Exception as e:
        return json.dumps({"error": f"Summary failed: {str(e)}"}, indent=2)

async def find_peak_usage(
    period: str = "day",
    limit: int = 10,
    metric: str = "total"
) -> str:
    """Find periods of peak energy usage."""
    try:
        # Define order by clause based on metric
        order_map = {
            "total": "total_kwh DESC",
            "average": "avg_kwh DESC",
            "peak_interval": "peak_kwh DESC"
        }
        order_by = order_map.get(metric, "total_kwh DESC")

        if period == "day":
            query = f"""
            SELECT
                DATE(usage_datetime) as period,
                SUM(usage_kwh) as total_kwh,
                AVG(usage_kwh) as avg_kwh,
                MAX(usage_kwh) as peak_kwh,
                MIN(usage_kwh) as min_kwh,
                COUNT(*) as intervals,
                (ARRAY_AGG(usage_start_time ORDER BY usage_kwh DESC))[1] as peak_time
            FROM energy_usage
            GROUP BY DATE(usage_datetime)
            ORDER BY {order_by}
            LIMIT %s
            """
        elif period == "month":
            query = f"""
            SELECT
                DATE_TRUNC('month', usage_datetime) as period,
                SUM(usage_kwh) as total_kwh,
                AVG(usage_kwh) as avg_kwh,
                MAX(usage_kwh) as peak_kwh,
                MIN(usage_kwh) as min_kwh,
                COUNT(*) as intervals,
                COUNT(DISTINCT DATE(usage_datetime)) as days_in_period
            FROM energy_usage
            GROUP BY DATE_TRUNC('month', usage_datetime)
            ORDER BY {order_by}
            LIMIT %s
            """
        else:
            return json.dumps({"error": f"Unsupported period: {period}"}, indent=2)

        results = execute_query(query, (limit,))

        return json.dumps({
            "period_type": period,
            "metric": metric,
            "limit": limit,
            "peaks": results
        }, default=str, indent=2)

    except Exception as e:
        return json.dumps({"error": f"Peak analysis failed: {str(e)}"}, indent=2)

async def get_usage_patterns(
    pattern_type: str = "hourly",
    date_range: str = "last_30_days",
    start_date: str = "",
    end_date: str = ""
) -> str:
    """Analyze energy usage patterns by time."""
    try:
        # Build date filter
        where_conditions = []
        params = []

        if date_range == "last_30_days":
            where_conditions.append("usage_datetime >= NOW() - INTERVAL '30 days'")
        elif date_range == "last_7_days":
            where_conditions.append("usage_datetime >= NOW() - INTERVAL '7 days'")
        elif date_range == "custom" and start_date and end_date:
            where_conditions.append("usage_datetime >= %s AND usage_datetime <= %s")
            params.extend([start_date, end_date + " 23:59:59"])

        where_clause = "WHERE " + " AND ".join(where_conditions) if where_conditions else ""

        if pattern_type == "hourly":
            query = f"""
            SELECT
                EXTRACT(hour FROM usage_datetime) as hour_of_day,
                COUNT(*) as total_intervals,
                AVG(usage_kwh) as avg_kwh,
                MIN(usage_kwh) as min_kwh,
                MAX(usage_kwh) as max_kwh,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY usage_kwh) as median_kwh
            FROM energy_usage
            {where_clause}
            GROUP BY EXTRACT(hour FROM usage_datetime)
            ORDER BY hour_of_day
            """
        elif pattern_type == "daily":
            query = f"""
            SELECT
                EXTRACT(dow FROM usage_datetime) as day_of_week,
                CASE EXTRACT(dow FROM usage_datetime)
                    WHEN 0 THEN 'Sunday'
                    WHEN 1 THEN 'Monday'
                    WHEN 2 THEN 'Tuesday'
                    WHEN 3 THEN 'Wednesday'
                    WHEN 4 THEN 'Thursday'
                    WHEN 5 THEN 'Friday'
                    WHEN 6 THEN 'Saturday'
                END as day_name,
                COUNT(*) as total_intervals,
                AVG(usage_kwh) as avg_kwh,
                MIN(usage_kwh) as min_kwh,
                MAX(usage_kwh) as max_kwh
            FROM energy_usage
            {where_clause}
            GROUP BY EXTRACT(dow FROM usage_datetime)
            ORDER BY day_of_week
            """
        else:
            return json.dumps({"error": f"Unsupported pattern type: {pattern_type}"}, indent=2)

        results = execute_query(query, tuple(params))

        return json.dumps({
            "pattern_type": pattern_type,
            "date_range": date_range,
            "start_date": start_date if date_range == "custom" else None,
            "end_date": end_date if date_range == "custom" else None,
            "patterns": results
        }, default=str, indent=2)

    except Exception as e:
        return json.dumps({"error": f"Pattern analysis failed: {str(e)}"}, indent=2)

async def compare_periods(
    period1_start: str,
    period1_end: str,
    period2_start: str,
    period2_end: str
) -> str:
    """Compare energy usage between two time periods."""
    try:
        # Query for period comparison
        query = """
        SELECT
            COUNT(*) as intervals,
            SUM(usage_kwh) as total_kwh,
            AVG(usage_kwh) as avg_kwh,
            MIN(usage_kwh) as min_kwh,
            MAX(usage_kwh) as max_kwh,
            COUNT(DISTINCT DATE(usage_datetime)) as days_with_data
        FROM energy_usage
        WHERE usage_datetime >= %s AND usage_datetime <= %s
        """

        period1_end_full = period1_end + " 23:59:59"
        period2_end_full = period2_end + " 23:59:59"

        results1 = execute_query(query, (period1_start, period1_end_full))
        results2 = execute_query(query, (period2_start, period2_end_full))

        if not results1 or not results2:
            return json.dumps({"error": "No data found for one or both periods"}, indent=2)

        p1, p2 = results1[0], results2[0]

        # Calculate percentage changes safely
        def safe_pct_change(new_val, old_val):
            if old_val and old_val > 0:
                return ((new_val - old_val) / old_val * 100)
            return 0

        total_diff = float(p2['total_kwh']) - float(p1['total_kwh'])
        total_pct = safe_pct_change(float(p2['total_kwh']), float(p1['total_kwh']))
        avg_diff = float(p2['avg_kwh']) - float(p1['avg_kwh'])
        avg_pct = safe_pct_change(float(p2['avg_kwh']), float(p1['avg_kwh']))

        return json.dumps({
            "period1": {
                "start": period1_start,
                "end": period1_end,
                "data": dict(p1)
            },
            "period2": {
                "start": period2_start,
                "end": period2_end,
                "data": dict(p2)
            },
            "comparison": {
                "total_kwh_diff": total_diff,
                "total_kwh_pct_change": total_pct,
                "avg_kwh_diff": avg_diff,
                "avg_kwh_pct_change": avg_pct
            }
        }, default=str, indent=2)

    except Exception as e:
        return json.dumps({"error": f"Comparison failed: {str(e)}"}, indent=2)

async def process_energy_document(
    file_path: str,
    document_type: str = "auto"
) -> str:
    """Process an uploaded energy document (PDF) and extract structured information."""
    try:
        # Validate file exists
        if not Path(file_path).exists():
            return json.dumps({"error": f"File not found: {file_path}"}, indent=2)

        # Validate file type
        if not file_path.lower().endswith('.pdf'):
            return json.dumps({"error": "Only PDF files are supported"}, indent=2)

        # Check file size (limit to 10MB)
        file_size = Path(file_path).stat().st_size
        if file_size > 10 * 1024 * 1024:  # 10MB
            return json.dumps({"error": "File too large. Maximum size is 10MB."}, indent=2)

        # Validate document type parameter
        valid_types = ["auto", "electric_bill", "facts_sheet"]
        if document_type not in valid_types:
            return json.dumps({"error": f"Invalid document_type. Must be one of: {valid_types}"}, indent=2)

        # Process the PDF
        result = process_energy_pdf(file_path)

        # Add document type classification and validation if successful
        if result.get("success") and result.get("extraction_result"):
            extraction = result["extraction_result"]

            # Use the document type from extraction or override if specified
            extracted_type = extraction.get("document_type", "unknown")
            if document_type == "auto":
                document_type = extracted_type

            result["document_type"] = document_type
            result["classification_confidence"] = extraction.get("confidence_scores", {}).get("overall", 0.0)

            # Add validation warnings and insights
            warnings = []
            insights = []

            # Document-specific validation
            if document_type == "facts_sheet":
                if not extraction.get("base_rate") and not extraction.get("rate_tiers"):
                    warnings.append("No rate information found - this may not be an Electricity Facts Label")
                else:
                    insights.append("Facts sheet processed - rate structure extracted for pricing calculations")

                if extraction.get("total_kwh_used"):
                    insights.append("Note: kWh values in facts sheets are usage examples, not actual consumption")

            elif document_type == "electric_bill":
                if not extraction.get("total_kwh_used"):
                    warnings.append("No usage data found - this may not be a complete energy bill")
                if not extraction.get("total_charges"):
                    warnings.append("No charge information found")
                if extraction.get("base_rate"):
                    insights.append("Bill processed - actual usage and rate information extracted")
                else:
                    warnings.append("No rate information found on bill")

            # General validation
            overall_confidence = extraction.get("confidence_scores", {}).get("overall", 0)
            if overall_confidence < 0.5:
                warnings.append("Low confidence extraction - document may be scanned or have poor quality")
            if not extraction.get("esiid"):
                warnings.append("ESIID not found - may not be a Texas energy document")
            if document_type == "unknown":
                warnings.append("Could not classify document type automatically")

            # Add rate structure insights
            if extraction.get("rate_tiers"):
                insights.append(f"Tiered pricing structure found with {len(extraction['rate_tiers'])} tiers")
            elif extraction.get("base_rate"):
                insights.append(f"Flat rate structure: {extraction['base_rate']}¢/kWh")

            if warnings:
                result["warnings"] = warnings
            if insights:
                result["insights"] = insights

        return json.dumps(result, indent=2)

    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"Document processing failed: {str(e)}",
            "file_path": file_path,
            "processed_at": datetime.now().isoformat()
        }, indent=2)

# MCP tools are now exposed automatically by Gradio when mcp_server=True

# Gradio Interface Functions (simplified versions for testing)
def gradio_query_data(aggregation, start_date, end_date, metrics, limit):
    """Gradio wrapper for query_energy_data."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(
            query_energy_data(aggregation, start_date, end_date, metrics, limit)
        )
        return result
    finally:
        loop.close()

def gradio_get_summary(period, date):
    """Gradio wrapper for get_usage_summary."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(get_usage_summary(period, date))
        return result
    finally:
        loop.close()

def gradio_find_peaks(period, limit, metric):
    """Gradio wrapper for find_peak_usage."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(find_peak_usage(period, limit, metric))
        return result
    finally:
        loop.close()

def gradio_get_patterns(pattern_type, date_range, start_date, end_date):
    """Gradio wrapper for get_usage_patterns."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(
            get_usage_patterns(pattern_type, date_range, start_date, end_date)
        )
        return result
    finally:
        loop.close()

def gradio_compare_periods(period1_start, period1_end, period2_start, period2_end):
    """Gradio wrapper for compare_periods."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        result = loop.run_until_complete(
            compare_periods(period1_start, period1_end, period2_start, period2_end)
        )
        return result
    finally:
        loop.close()

def gradio_process_pdf(file_obj, document_type):
    """Gradio wrapper for process_energy_document."""
    if file_obj is None:
        return json.dumps({"error": "No file uploaded"}, indent=2)

    file_path = None
    try:
        # Validate file object
        if not hasattr(file_obj, 'name') or not file_obj.name:
            return json.dumps({"error": "Invalid file object"}, indent=2)

        # Check file extension
        if not file_obj.name.lower().endswith('.pdf'):
            return json.dumps({"error": "Please upload a PDF file"}, indent=2)

        # Create uploads directory if it doesn't exist
        uploads_dir = Path("uploads")
        uploads_dir.mkdir(exist_ok=True)

        # Generate safe filename
        original_name = Path(file_obj.name).name
        safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{original_name}"
        file_path = uploads_dir / safe_name

        # Copy uploaded file to uploads directory
        shutil.copy2(file_obj.name, file_path)

        # Validate copied file
        if not file_path.exists() or file_path.stat().st_size == 0:
            return json.dumps({"error": "Failed to upload file or file is empty"}, indent=2)

        # Process the document
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result = loop.run_until_complete(
                process_energy_document(str(file_path), document_type)
            )
            return result
        finally:
            loop.close()

    except Exception as e:
        return json.dumps({
            "error": f"File processing failed: {str(e)}",
            "timestamp": datetime.now().isoformat()
        }, indent=2)
    finally:
        # Always clean up uploaded file
        if file_path and file_path.exists():
            try:
                file_path.unlink()
            except Exception as cleanup_error:
                print(f"Warning: Failed to cleanup file {file_path}: {cleanup_error}")

# Create Gradio Interface
def create_gradio_interface():
    """Create the Gradio interface for testing MCP tools."""
    
    with gr.Blocks(title="Energy MCP Server", theme=gr.themes.Soft()) as interface:
        gr.Markdown("# ⚡ Energy Data MCP Server")
        gr.Markdown("**Test the MCP tools that power the AI energy analyst**")

        with gr.Tabs():
            # Tab 1: Usage Summary
            with gr.Tab("📊 Usage Summary"):
                gr.Markdown("### Test the get_usage_summary MCP tool")

                with gr.Row():
                    summary_period = gr.Dropdown(
                        choices=["all", "month", "day"],
                        value="all",
                        label="Period"
                    )
                    summary_date = gr.Textbox(
                        label="Date (YYYY-MM-DD)",
                        placeholder="Required for month/day periods",
                        value=""
                    )

                summary_btn = gr.Button("Call MCP Tool", variant="primary")
                summary_output = gr.Code(language="json", label="MCP Tool Response")
                
                summary_btn.click(
                    gradio_get_summary,
                    inputs=[summary_period, summary_date],
                    outputs=summary_output
                )
            
            # Tab 2: Query Data
            with gr.Tab("🔍 Query Data"):
                gr.Markdown("### Test the query_energy_data MCP tool")

                with gr.Row():
                    query_agg = gr.Dropdown(
                        choices=["daily", "hourly", "monthly", "raw"],
                        value="daily",
                        label="Aggregation"
                    )
                    query_limit = gr.Slider(
                        minimum=1,
                        maximum=100,
                        value=10,
                        step=1,
                        label="Limit"
                    )

                with gr.Row():
                    query_start = gr.Textbox(
                        label="Start Date (YYYY-MM-DD)",
                        placeholder="e.g., 2025-07-01"
                    )
                    query_end = gr.Textbox(
                        label="End Date (YYYY-MM-DD)",
                        placeholder="e.g., 2025-07-31"
                    )

                query_metrics = gr.CheckboxGroup(
                    choices=["sum", "avg", "min", "max", "count"],
                    value=["sum", "avg"],
                    label="Metrics"
                )

                query_btn = gr.Button("Call MCP Tool", variant="primary")
                query_output = gr.Code(language="json", label="MCP Tool Response")
                
                query_btn.click(
                    gradio_query_data,
                    inputs=[query_agg, query_start, query_end, query_metrics, query_limit],
                    outputs=query_output
                )

            # Tab 3: Peak Usage
            with gr.Tab("⚡ Peak Usage"):
                gr.Markdown("### Test the find_peak_usage MCP tool")

                with gr.Row():
                    peak_period = gr.Dropdown(
                        choices=["day", "month"],
                        value="day",
                        label="Period"
                    )
                    peak_limit = gr.Slider(
                        minimum=1,
                        maximum=20,
                        value=5,
                        step=1,
                        label="Limit"
                    )
                    peak_metric = gr.Dropdown(
                        choices=["total", "average", "peak_interval"],
                        value="total",
                        label="Metric"
                    )

                peak_btn = gr.Button("Call MCP Tool", variant="primary")
                peak_output = gr.Code(language="json", label="MCP Tool Response")

                peak_btn.click(
                    gradio_find_peaks,
                    inputs=[peak_period, peak_limit, peak_metric],
                    outputs=peak_output
                )

            # Tab 4: Usage Patterns
            with gr.Tab("🕐 Usage Patterns"):
                gr.Markdown("### Test the get_usage_patterns MCP tool")

                with gr.Row():
                    pattern_type = gr.Dropdown(
                        choices=["hourly", "daily"],
                        value="hourly",
                        label="Pattern Type"
                    )
                    pattern_range = gr.Dropdown(
                        choices=["last_7_days", "last_30_days", "custom"],
                        value="last_30_days",
                        label="Date Range"
                    )

                with gr.Row():
                    pattern_start = gr.Textbox(
                        label="Start Date (for custom range)",
                        placeholder="e.g., 2025-07-01"
                    )
                    pattern_end = gr.Textbox(
                        label="End Date (for custom range)",
                        placeholder="e.g., 2025-07-31"
                    )

                pattern_btn = gr.Button("Call MCP Tool", variant="primary")
                pattern_output = gr.Code(language="json", label="MCP Tool Response")

                pattern_btn.click(
                    gradio_get_patterns,
                    inputs=[pattern_type, pattern_range, pattern_start, pattern_end],
                    outputs=pattern_output
                )

            # Tab 5: Compare Periods
            with gr.Tab("📈 Compare Periods"):
                gr.Markdown("### Test the compare_periods MCP tool")

                gr.Markdown("**Period 1:**")
                with gr.Row():
                    p1_start = gr.Textbox(
                        label="Start Date",
                        placeholder="e.g., 2025-07-01",
                        value="2025-07-01"
                    )
                    p1_end = gr.Textbox(
                        label="End Date",
                        placeholder="e.g., 2025-07-31",
                        value="2025-07-31"
                    )

                gr.Markdown("**Period 2:**")
                with gr.Row():
                    p2_start = gr.Textbox(
                        label="Start Date",
                        placeholder="e.g., 2025-08-01",
                        value="2025-08-01"
                    )
                    p2_end = gr.Textbox(
                        label="End Date",
                        placeholder="e.g., 2025-08-31",
                        value="2025-08-31"
                    )

                compare_btn = gr.Button("Call MCP Tool", variant="primary")
                compare_output = gr.Code(language="json", label="MCP Tool Response")

                compare_btn.click(
                    gradio_compare_periods,
                    inputs=[p1_start, p1_end, p2_start, p2_end],
                    outputs=compare_output
                )

            # Tab 6: PDF Upload
            with gr.Tab("📄 PDF Upload"):
                gr.Markdown("### Test the process_energy_document MCP tool")
                gr.Markdown("Upload your electric bill or Electricity Facts Label (EFL) to extract structured information.")

                with gr.Row():
                    pdf_file = gr.File(
                        label="Upload Energy Document (PDF)",
                        file_types=[".pdf"],
                        file_count="single"
                    )
                    doc_type = gr.Dropdown(
                        choices=["auto", "electric_bill", "facts_sheet"],
                        value="auto",
                        label="Document Type",
                        info="Auto-detect or specify document type"
                    )

                pdf_btn = gr.Button("Process PDF", variant="primary")
                pdf_output = gr.Code(language="json", label="MCP Tool Response")

                # Add examples and help
                gr.Markdown("""
                **Expected Information to Extract:**
                - **Electric Bill**: ESIID, kWh usage, total charges, billing period, utility company
                - **Facts Sheet (EFL)**: Rate structure, average prices, plan details, fees

                **Supported Formats:**
                - Text-based PDFs (preferred)
                - Scanned PDFs (using OCR)
                - Common Texas utility providers (Oncor, CenterPoint, AEP, TNMP)
                """)

                pdf_btn.click(
                    gradio_process_pdf,
                    inputs=[pdf_file, doc_type],
                    outputs=pdf_output
                )

        # API Information
        gr.Markdown("---")
        gr.Markdown("""
        ### 🔗 MCP Server Information

        **MCP Server:** Built-in Gradio MCP server enabled

        **Available MCP Tools:**
        - `query_energy_data` - Flexible data querying with filters
        - `get_usage_summary` - Quick usage overviews
        - `find_peak_usage` - Peak consumption analysis
        - `get_usage_patterns` - Time-based pattern analysis
        - `compare_periods` - Period-to-period comparisons
        - `process_energy_document` - Extract data from PDF energy documents

        **For AI Agents:** Connect via MCP protocol (SSE or stdio) to access these tools.
        """)
    
    return interface

if __name__ == "__main__":
    print("🚀 Starting Energy MCP Server with Gradio...")
    print("🌐 Gradio UI with MCP server: http://localhost:7860")

    # Create and launch Gradio interface with built-in MCP server
    gradio_interface = create_gradio_interface()
    gradio_interface.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=False,
        show_error=True,
        mcp_server=True  # Enable built-in MCP server
    )
