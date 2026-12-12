# Third-party notices

This project depends on the packages below; it does not vendor or modify their source. Each package is
installed from PyPI and carries its own license file. Versions are those pinned in `requirements.txt` and read
from the package metadata on 2026-12-12.

## Runtime (`requirements.txt` and what it installs)

| Package | Version | License |
|---|---|---|
| PyMuPDF (MuPDF) | 1.28.2 | GNU AGPL-3.0, or a commercial license from Artifex Software |
| streamlit | 1.67.0 | Apache-2.0 |
| openai | 3.59.0 | Apache-2.0 |
| pydantic, pydantic-core | 2.14.4, 2.50.5 | MIT |
| numpy | 2.5.5 | BSD-3-Clause (bundled components: 0BSD, MIT, Zlib, CC0-1.0) |
| pandas | 3.1.1 | BSD-3-Clause |
| altair | 6.3.0 | BSD-3-Clause |
| openpyxl, et-xmlfile | 3.1.5, 2.0.0 | MIT |
| PyYAML | 6.0.4 | MIT |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| pyarrow, requests, watchdog, tzdata, pydeck | | Apache-2.0 |
| protobuf, click, python-dateutil, jinja2 | | BSD-3-Clause |
| pillow | 13.0.0 | MIT-CMU |
| certifi | 2026.11.20 | MPL-2.0 |
| typing-extensions | 4.16.0 | PSF-2.0 |
| jsonschema, anyio, narwhals, rich, toml and other small dependencies | | MIT |

## Development only (`requirements-dev.txt`, `requirements-browser.txt`)

pytest (MIT), python-docx (MIT), pip-audit (Apache-2.0), playwright (Apache-2.0).

## Fonts in the generated sample documents

The synthetic sample PDFs in `data/samples/` and `evaluation/fixtures/` were produced with PyMuPDF. They embed
subsets of **Nimbus Sans** (URW++ base-35 fonts, distributed with MuPDF under the AGPL-3.0 with a font
exception that leaves documents embedding the fonts unaffected) and reference the standard **Helvetica** name.

## AI services

When live AI is enabled, documents and questions are sent to the OpenAI API (Responses and Embeddings), with
response storage turned off. The recorded extractions and committed embeddings in `data/` are outputs of those
services for the synthetic documents only. Use of the API is subject to OpenAI's terms.

## Fictional data

All company, vendor, person, invoice and policy content in `data/` and `evaluation/` was generated for this
project. Any resemblance to real organizations or people is coincidental.
