"""
GST Data Consolidation Tool
--------------------------

This Streamlit application allows users to upload monthly sales CSV files from
multiple e‑commerce platforms (e.g. Myntra, Ajio, Nykaa, Amazon, etc.) and
generates a consolidated GST report. The tool normalizes disparate CSV
formats into a standard schema, detects cross‑month returns to create
appropriate credit notes, calculates GST splits by state (IGST/CGST/SGST),
produces a portal‑ready CSV for GSTR‑1 filing, a summary of net GST payable,
and an error report highlighting missing or inconsistent data.

To customise the column mappings for each platform, edit the
``mapping_config.json`` file that accompanies this script. Each key in the
configuration should correspond to a platform name (lowercase), and its
value should be a dictionary mapping the platform's column names to the
standard column names expected by this tool. See the bundled
``mapping_config.json`` for examples.

Usage:
  1. Install the required packages (see README or instructions).
  2. Run the Streamlit app: ``streamlit run gst_tool.py``.
  3. Upload your monthly CSV files and follow the on‑screen instructions.
  4. Download the generated GST portal CSV, summary report, and error
     report.
"""

import io
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

# Attempt to import streamlit. If not available, assign None so that
# functions outside of the Streamlit interface remain usable for testing.
try:
    import streamlit as st  # type: ignore
except ModuleNotFoundError:
    st = None

# -----------------------------------------------------------------------------
# Configuration loading
def load_mapping_config(config_path: str = "mapping_config.json") -> dict:
    """Load column mapping configuration from a JSON file.

    The mapping configuration should be a dictionary where each key is a
    platform name (lowercase) and the value is another dictionary that maps
    platform‑specific column names to the standard column names used by this
    tool.

    If the file cannot be read or parsed, an empty dictionary is returned.

    Args:
        config_path: Path to the JSON configuration file.

    Returns:
        A dictionary containing the mapping configuration.
    """
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        config = {}
    return config


# -----------------------------------------------------------------------------
# Data processing functions
STANDARD_COLUMNS = [
    "invoice_no",
    "invoice_date",
    "pos",  # place of supply (buyer state)
    "taxable_value",
    "gst_rate",
    "gst_amount",
    "hsn_code",
    "return_date",
    "gstin",  # buyer GSTIN/UIN, optional
    "product_name",  # optional descriptive field
    "transaction_type",  # sale/return indicator if provided
]


def map_columns(df: pd.DataFrame, platform: str, mapping_config: dict) -> pd.DataFrame:
    """Rename columns in the DataFrame according to the mapping configuration.

    Any columns that are mapped to a standard name will be renamed; unmapped
    columns remain unchanged. Missing standard columns are added with NA
    values.

    Args:
        df: The original DataFrame.
        platform: Name of the platform (lowercase) used to select the mapping.
        mapping_config: The platform‑specific column mapping configuration.

    Returns:
        A DataFrame with columns renamed to standard names.
    """
    platform_mapping = mapping_config.get(platform.lower(), {})
    # Create a reverse mapping for renaming: original -> standard
    rename_dict = {orig: std for orig, std in platform_mapping.items() if orig in df.columns}
    df = df.rename(columns=rename_dict)
    # Ensure all standard columns exist
    for col in STANDARD_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    return df


def normalize_types(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize data types and formats.

    - Convert date strings to datetime.
    - Convert GST rates and amounts to numeric.
    - Standardize state codes to uppercase (assuming POS column contains
      state abbreviations or full names).

    Args:
        df: DataFrame with raw (but mapped) columns.

    Returns:
        A DataFrame with normalized types.
    """
    # Convert invoice_date and return_date to datetime
    for date_col in ["invoice_date", "return_date"]:
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    # Convert gst_rate and gst_amount to numeric
    for num_col in ["gst_rate", "gst_amount", "taxable_value"]:
        df[num_col] = pd.to_numeric(df[num_col], errors="coerce")
    # Standardize place of supply (POS) to uppercase string (state code or name)
    df["pos"] = df["pos"].astype(str).str.strip().str.upper()
    # GSTIN column as string (if present)
    if "gstin" in df.columns:
        df["gstin"] = df["gstin"].astype(str).str.strip()
    return df


def detect_cross_month_returns(df: pd.DataFrame, selected_period: pd.Period) -> pd.DataFrame:
    """Identify cross‑month returns and create credit note entries.

    A cross‑month return occurs when the return_date falls in the selected
    filing period and the original sale occurred in a different period.
    For such entries, a credit note row is created with negative taxable
    value and GST amount. Same‑month returns within the selected period are
    excluded entirely (both sale and return are removed).

    Args:
        df: Normalized DataFrame with invoice_date and optional return_date.
        selected_period: The filing period (e.g. 2025-07) represented as
            pandas.Period (monthly frequency).

    Returns:
        A DataFrame containing transactions (sales and credit notes) that
        belong to the selected filing period.
    """
    # Compute invoice and return periods (monthly)
    df["invoice_period"] = df["invoice_date"].dt.to_period("M")
    df["return_period"] = df["return_date"].dt.to_period("M")
    result_rows = []

    for _, row in df.iterrows():
        invoice_period = row.get("invoice_period")
        return_period = row.get("return_period")
        # If return_date exists (not NA)
        if pd.notna(return_period):
            # Same‑month return within selected period → exclude both sale and return
            if (return_period == invoice_period) and (return_period == selected_period):
                continue
            # Cross‑month return: original sale not in selected period, return in selected period
            if (return_period == selected_period) and (invoice_period != selected_period):
                credit_note = row.copy()
                credit_note["invoice_no"] = f"{row['invoice_no']}-CR"
                credit_note["invoice_date"] = row["return_date"]
                credit_note["taxable_value"] = -abs(row["taxable_value"])
                credit_note["gst_amount"] = -abs(row["gst_amount"] if pd.notna(row["gst_amount"]) else 0)
                credit_note["gst_rate"] = row["gst_rate"]
                credit_note["is_credit_note"] = True
                result_rows.append(credit_note)
            # If invoice is in selected period and return is after selected period, keep sale row
            elif (invoice_period == selected_period) and (return_period != selected_period):
                result_rows.append(row)
            # If both invoice and return are outside selected period, ignore
            else:
                # Neither sale nor return belongs to selected period
                continue
        else:
            # No return; include sale if invoice is in selected period
            if invoice_period == selected_period:
                result_rows.append(row)
    if not result_rows:
        return pd.DataFrame(columns=df.columns)
    return pd.DataFrame(result_rows)


def calculate_gst_split(df: pd.DataFrame, seller_state: str) -> pd.DataFrame:
    """Calculate IGST, CGST, and SGST amounts for each transaction.

    Determines whether the sale is inter‑state or intra‑state based on the
    place of supply (POS) and the seller_state. Splits GST amount accordingly.
    If gst_amount is missing, it is calculated as taxable_value * gst_rate / 100.

    Args:
        df: DataFrame with normalized and filtered transactions.
        seller_state: Seller's state code used to decide GST split.

    Returns:
        DataFrame with added columns igst, cgst, sgst.
    """
    seller_state = seller_state.strip().upper()
    # Ensure gst_amount is present
    df = df.copy()
    # Compute gst_amount if missing
    missing_amount_mask = df["gst_amount"].isna() | (df["gst_amount"] == 0)
    df.loc[missing_amount_mask, "gst_amount"] = (
        df.loc[missing_amount_mask, "taxable_value"] * df.loc[missing_amount_mask, "gst_rate"] / 100
    )
    # Initialize columns
    df["igst"] = 0.0
    df["cgst"] = 0.0
    df["sgst"] = 0.0
    # Determine inter‑state vs intra‑state
    inter_state_mask = df["pos"].str.upper() != seller_state
    # Inter‑state: entire GST goes to IGST
    df.loc[inter_state_mask, "igst"] = df.loc[inter_state_mask, "gst_amount"]
    df.loc[inter_state_mask, "cgst"] = 0.0
    df.loc[inter_state_mask, "sgst"] = 0.0
    # Intra‑state: split GST equally between CGST and SGST
    intra_state_mask = ~inter_state_mask
    df.loc[intra_state_mask, "cgst"] = df.loc[intra_state_mask, "gst_amount"] / 2
    df.loc[intra_state_mask, "sgst"] = df.loc[intra_state_mask, "gst_amount"] / 2
    df.loc[intra_state_mask, "igst"] = 0.0
    return df


def generate_output_tables(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Generate GST portal CSV, summary, and error report tables.

    Args:
        df: DataFrame with GST splits calculated.

    Returns:
        A tuple of three DataFrames: (portal_df, summary_df, error_df).
    """
    # Portal CSV with required columns. Additional optional columns retained.
    portal_columns = [
        "invoice_no",
        "invoice_date",
        "gstin",
        "pos",
        "taxable_value",
        "igst",
        "cgst",
        "sgst",
        "hsn_code",
    ]
    portal_df = df[portal_columns].copy()
    portal_df = portal_df.rename(
        columns={
            "invoice_no": "Invoice No",
            "invoice_date": "Invoice Date",
            "gstin": "GSTIN/UIN",
            "pos": "POS",
            "taxable_value": "Taxable Value",
            "igst": "IGST",
            "cgst": "CGST",
            "sgst": "SGST",
            "hsn_code": "HSN Code",
        }
    )
    # Summary report: aggregate totals
    summary_data = {
        "IGST Total": [df["igst"].sum()],
        "CGST Total": [df["cgst"].sum()],
        "SGST Total": [df["sgst"].sum()],
    }
    summary_df = pd.DataFrame(summary_data)
    summary_df["Net GST Payable"] = summary_df["IGST Total"] + summary_df["CGST Total"] + summary_df["SGST Total"]
    # Error report: identify rows with missing critical information
    error_mask = (
        df["hsn_code"].isna()
        | df["hsn_code"].astype(str).str.strip().eq("")
        | df["pos"].isna()
        | df["pos"].astype(str).str.strip().eq("")
        | df["invoice_no"].isna()
        | df["invoice_date"].isna()
    )
    error_df = df.loc[error_mask, [
        "invoice_no",
        "invoice_date",
        "pos",
        "hsn_code",
        "taxable_value",
        "gst_amount",
    ]].copy()
    return portal_df, summary_df, error_df


# -----------------------------------------------------------------------------
# Streamlit user interface
def main() -> None:
    st.set_page_config(page_title="GST Data Consolidation Tool", layout="wide")
    st.title("GST Data Consolidation Tool")
    st.write(
        "Upload your monthly sales CSV files from multiple platforms, and this tool "
        "will consolidate the data, handle cross‑month returns, calculate GST splits, "
        "and generate files for filing GSTR‑1."
    )

    # Sidebar configuration
    st.sidebar.header("Configuration")
    seller_state = st.sidebar.text_input(
        "Seller's State Code (e.g. KA for Karnataka)", value="KA"
    )
    filing_year = st.sidebar.number_input("Filing Year", min_value=2000, max_value=2100, value=datetime.now().year)
    filing_month = st.sidebar.slider("Filing Month", 1, 12, datetime.now().month)
    selected_period = pd.Period(f"{int(filing_year)}-{int(filing_month):02d}", freq="M")

    st.sidebar.markdown(
        """
        **How to prepare your data**
        
        * Ensure each CSV contains columns for invoice number, date, place of supply (state), taxable value, GST rate and/or GST amount, HSN code, and optional return date.
        * Use the `mapping_config.json` file to map your platform‑specific column names to the standard names used here.
        * For cross‑month returns, include a `return_date` column indicating when the product was returned.
        """
    )

    # File upload
    uploaded_files = st.file_uploader(
        "Upload CSV files (you can select multiple)", type=["csv"], accept_multiple_files=True
    )

    if uploaded_files:
        st.write(f"You have uploaded {len(uploaded_files)} file(s).")
        # Load mapping configuration
        mapping_config = load_mapping_config()
        # Process each uploaded file
        dfs = []
        for uploaded_file in uploaded_files:
            try:
                df = pd.read_csv(uploaded_file)
            except Exception as e:
                st.error(f"Error reading {uploaded_file.name}: {e}")
                continue
            # Determine platform name from filename (before first underscore or dot)
            platform_name = uploaded_file.name.split("_")[0].split(".")[0].lower()
            df = map_columns(df, platform_name, mapping_config)
            df = normalize_types(df)
            df["source_platform"] = platform_name
            dfs.append(df)
        if not dfs:
            st.warning("No valid data frames were loaded.")
            return
        # Combine all data
        combined_df = pd.concat(dfs, ignore_index=True)
        st.subheader("Preview of Combined Data (First 10 Rows)")
        st.dataframe(combined_df.head(10))
        # Detect cross‑month returns and filter by filing period
        period_df = detect_cross_month_returns(combined_df, selected_period)
        if period_df.empty:
            st.warning("No transactions found for the selected period after processing returns.")
            return
        # Calculate GST splits
        processed_df = calculate_gst_split(period_df, seller_state)
        # Generate outputs
        portal_df, summary_df, error_df = generate_output_tables(processed_df)
        # Display summary
        st.subheader("GST Payable Summary")
        st.write(summary_df)
        # Provide downloads
        # Convert DataFrames to CSV for download
        portal_csv = portal_df.to_csv(index=False).encode("utf-8")
        summary_csv = summary_df.to_csv(index=False).encode("utf-8")
        error_csv = error_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="Download GST Portal CSV",
            data=portal_csv,
            file_name=f"GST_Filing_{selected_period}.csv",
            mime="text/csv",
        )
        st.download_button(
            label="Download Summary CSV",
            data=summary_csv,
            file_name=f"GST_Summary_{selected_period}.csv",
            mime="text/csv",
        )
        st.download_button(
            label="Download Error Report CSV",
            data=error_csv,
            file_name=f"GST_Errors_{selected_period}.csv",
            mime="text/csv",
        )
        st.subheader("Processed Data Preview (First 10 Rows)")
        st.dataframe(processed_df.head(10))


if __name__ == "__main__":
    main()