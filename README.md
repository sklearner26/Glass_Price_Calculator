# Glass Thickness & Price Calculator

This version is configured for the supplied Lingel Glass Order workbook:
- Worksheet headings are read from Excel row 17 (header=16).
- Columns are detected from Pos., Description, Quantity, Width(mm), and Height(mm).
- Blank rows and the Total footer are ignored.
- Glass thickness is extracted by splitting the description into `+`-separated components.
- PVB, Airgap, Argon/Arg, and AGP components are excluded.
- Supports explicit `mm` values, compact `mmTG` / `mmHS`, common `mmm` typo, `LPG 14 Clear`, and bare standalone glass layers such as `+ 5 +`.
- The extracted thickness total is editable before calculation.
- Area = Width × Height / 1,000,000.
- Row Price = Glass Thickness × Quantity × Area × Rate (default ₹25).
- Exports calculated Excel and PDF.

## Run
```bash
pip install -r requirements.txt
streamlit run app.py
```

Always review extracted glass thicknesses before relying on the total, especially for unfamiliar product abbreviations.
