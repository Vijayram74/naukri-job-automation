"""
Save external/redirect jobs as CSV and HTML reports.

When the pipeline encounters jobs that require applying on an external
company website (not directly on Naukri), those jobs are collected and
saved as both CSV and HTML for the user to apply to manually.
"""

import os
from datetime import datetime

import pandas as pd

from utils import init_utf8, log

init_utf8()


def save_external_jobs(jobs: list, role_name: str, batch_num: int = 0,
                       output_dir: str = "data/external_jobs",
                       log_file: str = None) -> str:
    """
    Save external-redirect jobs as CSV and a readable HTML report.

    Parameters
    ----------
    jobs : list[dict]
        Each dict has: title, company, url, location, external_url, status.
    role_name : str
        The role these jobs came from (e.g. "Data Analyst").
    batch_num : int
        Batch number within the role (for filename).
    output_dir : str
        Directory to save reports.
    log_file : str, optional
        Path to log file.

    Returns
    -------
    str
        Path to the saved CSV file.
    """
    if not jobs:
        log(f"  ℹ️  No external jobs to save for '{role_name}'", log_file)
        return ""

    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_role = role_name.lower().replace(" ", "_")

    # ── Save CSV ──
    csv_path = os.path.join(output_dir, f"{safe_role}_batch{batch_num}_{ts}.csv")
    df = pd.DataFrame(jobs)
    cols = ["title", "company", "location", "url", "external_url"]
    # Keep only columns that exist
    cols = [c for c in cols if c in df.columns]
    df[cols].to_csv(csv_path, index=False, encoding="utf-8")

    # ── Save HTML ──
    html_path = csv_path.replace(".csv", ".html")
    _write_html_report(df, cols, role_name, batch_num, html_path)

    log(f"  📄 External jobs saved: {csv_path} ({len(jobs)} jobs)", log_file)
    log(f"  📄 HTML report saved:   {html_path}", log_file)

    return csv_path


def save_role_external_summary(all_external_jobs: list, role_name: str,
                               output_dir: str = "data/external_jobs",
                               log_file: str = None) -> str:
    """
    Save a combined summary of ALL external jobs across all batches for one role.

    Parameters
    ----------
    all_external_jobs : list[dict]
        Combined external jobs from all batches.
    role_name : str
    output_dir : str
    log_file : str, optional

    Returns
    -------
    str
        Path to the summary CSV.
    """
    if not all_external_jobs:
        return ""

    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_role = role_name.lower().replace(" ", "_")

    csv_path = os.path.join(output_dir, f"{safe_role}_ALL_external_{ts}.csv")
    html_path = csv_path.replace(".csv", ".html")

    df = pd.DataFrame(all_external_jobs)
    cols = ["title", "company", "location", "url", "external_url"]
    cols = [c for c in cols if c in df.columns]

    # Deduplicate
    before = len(df)
    df = df.drop_duplicates(subset=["url"], keep="first")
    if len(df) < before:
        log(f"  ♻️  Deduped external jobs: {before} → {len(df)}", log_file)

    df[cols].to_csv(csv_path, index=False, encoding="utf-8")
    _write_html_report(df, cols, role_name, "ALL", html_path)

    log(f"\n  📋 Role summary — {len(df)} external jobs for '{role_name}'",
        log_file)
    log(f"     CSV:  {csv_path}", log_file)
    log(f"     HTML: {html_path}", log_file)

    return csv_path


def _write_html_report(df, cols, role_name, batch_label, html_path):
    """Write a styled HTML table report."""
    rows_html = ""
    for _, row in df.iterrows():
        naukri_link = str(row.get("url", ""))
        ext_link = str(row.get("external_url", ""))
        rows_html += f"""
        <tr>
          <td>{row.get('title', '')}</td>
          <td>{row.get('company', '')}</td>
          <td>{row.get('location', '')}</td>
          <td><a href="{naukri_link}" target="_blank">Naukri Link</a></td>
          <td>{'<a href="' + ext_link + '" target="_blank">Apply Here</a>' if ext_link else 'N/A'}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>External Jobs — {role_name} (Batch {batch_label})</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; margin: 20px; background: #f8f9fa; }}
  h1 {{ color: #2c3e50; border-bottom: 2px solid #3498db; padding-bottom: 10px; }}
  .summary {{ background: #fff; padding: 15px; border-radius: 8px; margin-bottom: 20px;
              box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
  table {{ border-collapse: collapse; width: 100%; background: white;
           border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
  th {{ background: #3498db; color: white; padding: 12px 15px; text-align: left; }}
  td {{ padding: 10px 15px; border-bottom: 1px solid #eee; }}
  tr:hover {{ background: #f0f7ff; }}
  a {{ color: #3498db; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .generated {{ color: #999; font-size: 12px; margin-top: 20px; }}
</style>
</head>
<body>
<h1>🔗 External Jobs — {role_name}</h1>
<div class="summary">
  <strong>Batch:</strong> {batch_label} &nbsp;|&nbsp;
  <strong>Total:</strong> {len(df)} jobs &nbsp;|&nbsp;
  <strong>Generated:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
</div>
<table>
<thead>
  <tr><th>Title</th><th>Company</th><th>Location</th><th>Naukri Listing</th><th>External Apply</th></tr>
</thead>
<tbody>
{rows_html}
</tbody>
</table>
<p class="generated">Generated by Naukri Automation Pipeline</p>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
