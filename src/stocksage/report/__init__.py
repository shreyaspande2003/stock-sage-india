"""Local static HTML reports and outbound-only Telegram notifications."""

from stocksage.report.html import ReportContext, render_html_report, write_html_report
from stocksage.report.telegram import format_daily_telegram_summary, send_telegram_alert

__all__ = [
    "ReportContext",
    "format_daily_telegram_summary",
    "render_html_report",
    "send_telegram_alert",
    "write_html_report",
]
