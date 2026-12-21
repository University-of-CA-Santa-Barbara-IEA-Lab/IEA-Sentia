# Analytics Agent

Ask questions about semiconductor test data in plain English. Analytics Agent selects tables from a [catalog of 18 demo datasets](analytic_ready_tables/README.md), runs Python in Docker, and returns tables and interactive Plotly charts. You can ask follow-up questions in the same chat or export your results.

**[Download for Apple silicon Macs](https://github.com/seoyeonkim010/Analytics_Agent/releases/download/v0.1.0/Analytics-Agent-0.1.0-arm64-r2.dmg)** · [Release notes](https://github.com/seoyeonkim010/Analytics_Agent/releases/tag/v0.1.0) · [Run from source](#run-from-source) · [Citation](#citation)

## Install on macOS

1. Start [Docker Desktop](https://www.docker.com/products/docker-desktop/) and wait for the engine to start. You also need an OpenAI API key. API usage may incur charges.
2. Download **Analytics-Agent-0.1.0-arm64-r2.dmg** (148 MiB) from the release above. Sign in to GitHub with repository access if prompted.
3. Open the disk image, drag **Analytics Agent** to **Applications**, then open it from there.
4. Enter your own API key when prompted. The first analysis may take several minutes while Docker builds the analysis environment.

This preview uses an ad hoc signature. If macOS blocks it, use the [source instructions](#run-from-source) below. The r2 build includes Docker startup fixes. Download updates manually from the release page.

## Try the demo

No upload is needed. Start a chat with this question.

> Plot daily FT1 yield by test program for April 6–10, 2026. Calculate yield as 100 × total pass_count / total tested_count.

Then ask a follow-up.

> Which program had the largest one-day drop? Give the date and the change in percentage points.

The [catalog](analytic_ready_tables/README.md) also covers retest rates, lot test times, loadboard counts and softbin distributions for returned and non-returned lots.

## Run from source

Use Python 3.11, Node.js 22.12 or later, npm, Git and a running Docker engine. The commands below use a macOS or Linux shell.

```bash
git clone https://github.com/seoyeonkim010/Analytics_Agent.git
cd Analytics_Agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn analytics_app:app --host 127.0.0.1 --port 8000
```

Open [localhost on port 8000](http://127.0.0.1:8000) and enter your API key. To configure the key before starting the server, copy [.env.example](.env.example) to `.env` and edit it locally. On Windows use `py -3.11 -m venv .venv` and activate with `.\.venv\Scripts\Activate.ps1` in PowerShell.

## Data and privacy

The app saves your API key in a local `.env` file. Chats, uploads and generated files are stored locally. Prompts, analysis outputs and relevant data may be sent to OpenAI. Use only data you have permission to share. To disable SDK tracing, set `SENTIA_AGENTS_TRACING_DISABLED=1` before startup. Keep the local server bound to localhost.

## Project guide

| Location | Purpose |
| --- | --- |
| [analytics_app.py](analytics_app.py) | FastAPI server, chat streaming, sessions and file exports |
| [sentia_agents](sentia_agents/README.md) | Manager, analysis and visualization agents, Docker sandbox and session memory |
| [frontend](frontend/) | React interface and Electron desktop shell |
| [analytic_ready_tables](analytic_ready_tables/README.md) | CSV files and the catalog used to select them |
| [Development guide](docs/development.md) | Local development, API routes, tests and installer builds |

## Citation

If you use Analytics Agent in your research, please cite the [project paper on IEEE Xplore, document 11779461](https://ieeexplore.ieee.org/abstract/document/11779461). Use **Cite This** on the paper page to export the reference in your preferred format.

## License

This project is licensed under the [MIT License](LICENSE).
