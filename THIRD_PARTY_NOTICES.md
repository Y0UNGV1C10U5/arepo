# Third-party components

Every outside component Arepo uses, what it's for, and its licence. Rule: only MIT, Apache, BSD, MPL and public-domain components go inside the product. GPL and AGPL tools may only run beside it as separate programs.

| Component | What it's for | Licence | Where |
|---|---|---|---|
| Python standard library | Everything basic | PSF | Inside |
| SQLite, with FTS5 | The case database and its search | Public domain | Inside |
| MCP Python SDK (`mcp`) | The plug that AIs connect to | MIT | Inside |
| Pillow | Page pictures at intake, close-ups, and measuring marks (the third source) | MIT-CMU (HPND) | Inside |
| pytest | Running the tests | MIT | Tests only |
| ReportLab | Making sample PDFs in the tests | BSD | Tests only |
| Poppler utilities (`pdfinfo`, `pdftotext`, `pdftoppm`) | Reading PDFs when confirming documents by content | GPL | Beside: run as separate programs, not built in |
| Tesseract OCR | Machine-reading scans and photos when confirming documents by content | Apache 2.0 | Beside: run as a separate program |
| LibreOffice, or Chrome / Chromium, or wkhtmltopdf | Making an arrival that isn't a PDF (an email, a web page, a text or data file, a transcript) into one for intake; whichever the computer has | MPL 2.0 / BSD and others / LGPL 3 | Beside: run as separate programs, not built in |
