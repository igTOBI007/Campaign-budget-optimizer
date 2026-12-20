import csv
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

ROOT = Path(__file__).resolve().parent.parent
DATASET = Path(os.environ.get("CAMPAIGN_DATA_DIR", ROOT / "examples" / "data")).expanduser().resolve()


def set_dataset_dir(directory: Union[str, Path]) -> None:
    """Set the directory containing request, brief, and SQLite input files."""
    global DATASET
    DATASET = Path(directory).expanduser().resolve()


def get_dataset_dir() -> Path:
    """Return the active input directory."""
    return DATASET

def load_requests(path: Optional[Union[str, Path]] = None) -> List[Dict[str, str]]:
    path = path or (DATASET / "marketing_requests.csv")
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "case_id" not in reader.fieldnames:
            raise ValueError(f"Request CSV must contain a case_id column: {path}")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError(f"Request CSV contains duplicate column names: {path}")
        rows = list(reader)
    ids = [row.get("case_id", "").strip() for row in rows]
    if not rows or any(not case_id for case_id in ids) or any(None in row for row in rows):
        raise ValueError(f"Request CSV is empty or contains a blank case_id: {path}")
    if len(ids) != len(set(ids)):
        raise ValueError(f"Request CSV contains duplicate case_id values: {path}")
    return rows

def load_brief(campaign_id: str) -> str:
    """Load the exact campaign brief using its campaign ID."""
    folder = get_dataset_dir() / "campaign_briefs"
    if not folder.is_dir():
        return f"ERROR: Campaign brief directory is missing: {folder}"
    matches = []
    for p in folder.glob("*.md"):
        text = p.read_text(encoding="utf-8-sig")
        if f"`{campaign_id}`" in text or f"**Campaign ID** `{campaign_id}`" in text:
            matches.append(f"# file: {p.name}\n\n{text}")
    if len(matches) > 1:
        raise ValueError(f"Multiple campaign briefs match campaign_id {campaign_id!r}")
    if matches:
        return matches[0]
    return f"ERROR: No campaign brief found for {campaign_id}"

def query(db_name: str, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    dataset_dir = get_dataset_dir().resolve()
    database_path = (dataset_dir / db_name).resolve()
    if database_path.parent != dataset_dir:
        raise ValueError("Database names must refer to files directly inside the configured data directory")
    if not database_path.is_file():
        raise FileNotFoundError(f"Required campaign database not found: {database_path}")
    con = sqlite3.connect(database_path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()

def tables(db_name: str) -> List[Dict[str, Any]]:
    return query(db_name, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")
