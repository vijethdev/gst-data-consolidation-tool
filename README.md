# GST Data Consolidation Tool

A Streamlit app to merge monthly sales CSVs from multiple platforms (Myntra, Ajio, Nykaa, Amazon, Flipkart, etc.), normalize to a standard schema, detect cross‑month returns (credit notes), compute GST splits (IGST/CGST/SGST), and export **GSTR‑1 portal‑ready CSV**, **summary**, and **error report**.

## Features
- Multi‑CSV upload (multi‑platform)
- Auto‑mapping via `mapping_config.json`
- Cross‑month return detection → credit notes
- IGST / CGST+SGST split by POS vs seller state
- Portal‑ready CSV + summary + error report

## Quick Start

```bash
# 1) Install
pip install -r requirements.txt

# 2) Run the app
streamlit run gst_tool.py

# Or, if streamlit is not on PATH:
python -m streamlit run gst_tool.py
```

## Configuration

Edit **mapping_config.json** to match your platform column names to the app's standard columns.

Example (excerpt):
```json
{
  "myntra": {
    "Order ID": "invoice_no",
    "Order Date": "invoice_date",
    "State": "pos",
    "GST Rate": "gst_rate",
    "GST Amount": "gst_amount"
  }
}
```

## Deployment options
- **Streamlit Community Cloud**: Connect this GitHub repo and deploy.
- **Hugging Face Spaces (Gradio/Streamlit)**: Create a Space, select Streamlit, and point to `gst_tool.py`.

## License
MIT
