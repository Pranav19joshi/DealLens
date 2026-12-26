# DealLens

Type a stock ticker and, if you like, an asking price. DealLens works out what the company is worth, looks for risks, judges the price and writes a short deal memo.

![Results page for Tata Consultancy Services](docs/results.jpg)

It works with companies that report in Indian rupees or US dollars.

## How it works

One fixed pipeline runs seven stages in order:

| Stage | What happens | Uses AI |
|---|---|---|
| Extract | Gets statements and prices from Yahoo Finance | No |
| Validate | Looks for figures that don't add up | No |
| Peers | AI suggests similar companies, code checks each one | Yes |
| Risk | Debt and cash ratios in code; AI reads recent news | Yes |
| Valuation | Peer multiples (60%) and discounted cash flow (40%) | No |
| Verdict | Compares the asking price with the fair value and risk | No |
| Memo | AI writes the text, code fills in the numbers | Yes |

- **Python does all the math and picks the verdict.** The AI never calculates a value.
- **AI answers are checked.** Suggested companies must exist and pass size and growth filters. A news risk only counts if its quote is found in the story.
- **The asking price can't influence the valuation.** Only the verdict and the memo see it.
- **Runs can be resumed.** Every stage is saved, so a retry continues from the one that failed.

## The website

- Live progress that survives a page refresh
- Value chart with the asking price marked
- Sliders for growth, profit margin, discount rate and long-term growth
- Similar companies you can untick
- Risk cards with quotes and links to the news

Changing sliders or companies recalculates straight away and uses no AI tokens.

## Setup

You need Python 3.12 or newer, Node.js, and a free API key from [Groq](https://console.groq.com/keys) or [Google AI Studio](https://aistudio.google.com/apikey). The commands are for Windows PowerShell.

```powershell
git clone https://github.com/Pranav19joshi/DealLens.git
cd DealLens
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e . --group dev
copy .env.example .env
```

Put your key in `.env`, then build the website:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

## Run

Start the website, then open http://127.0.0.1:8000:

```powershell
.venv\Scripts\python.exe -m api
```

Or use the command line. The price is for all the shares, in INR crore or USD million, matching the currency the company reports in:

```powershell
.venv\Scripts\python.exe -m deallens TCS.NS --price 900000
```

Each run is saved in `runs/`, including the memo as `deal_memo.md`.

Run the tests, which need no internet or API key:

```powershell
.venv\Scripts\python.exe -m pytest
```

## Project layout

| Folder | Contents |
|---|---|
| `deallens/engine/` | The valuation math; no AI, network or web code |
| `deallens/stages/` | Extract, peers, risk and memo |
| `deallens/llm/` | Groq and Gemini, behind one interface |
| `deallens/data/` | Yahoo Finance prices, news and exchange rates |
| `api/` | FastAPI server |
| `frontend/` | Next.js, React, TypeScript and Tailwind |
| `config/` | Valuation settings and market rates |
| `prompts/` | Instructions given to the AI |
| `tests/` | Tests, including an Excel sheet the engine is checked against |

## Known limits

- Results depend on which similar companies the AI picks, and those can change between runs.
- The cash flow method comes out far below the market price for some Indian companies.
- News risks come from headlines and summaries, not company filings.
- Interest rates in `config/market.yaml` are updated by hand.

## Planned

- Reading a company's PDF, with a screen to confirm the numbers
- Measuring how good the results are
- A machine learning model for valuation multiples

DealLens is a learning project, not investment advice.
