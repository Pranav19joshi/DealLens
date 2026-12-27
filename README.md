# DealLens

Type a stock ticker or upload a company's PDF and, if you like, add an asking price. DealLens works out what the company is worth, looks for risks, judges the price and writes a short deal memo.

![Results page for Tata Consultancy Services](docs/results.jpg)

It works with companies that report in Indian rupees or US dollars.

## How it works

One fixed pipeline runs seven stages in order:

| Stage | What happens | Uses AI |
|---|---|---|
| Extract | Ticker: gets statements and prices from Yahoo Finance. PDF: AI copies the figures, code finds each one on its page | PDF only |
| Validate | Looks for figures that don't add up. For a PDF, you check and confirm the numbers | No |
| Peers | AI suggests similar companies, code checks each one | Yes |
| Risk | Debt and cash ratios in code; AI reads recent news, or passages of the PDF | Yes |
| Valuation | Peer multiples (70%) and discounted cash flow (30%) | No |
| Verdict | Compares the asking price with the fair value and risk | No |
| Memo | AI writes the text, code fills in the numbers | Yes |

- **Python does all the math and picks the verdict.** The AI never calculates a value.
- **AI answers are checked.** Suggested companies must exist and pass size and growth filters. A risk only counts if its quote is found in the news story or PDF. A figure that isn't in the PDF is never used.
- **The asking price can't influence the valuation.** Only the verdict and the memo see it. If a PDF states a price, it is removed before the AI reads the text.
- **Runs can be resumed.** Every stage is saved, so a retry continues from the one that failed.

## Using a PDF

Upload an annual report, yearly results or a pitch document with yearly figures, in Indian rupees or US dollars. DealLens finds the profit and loss, balance sheet and cash flow pages, then shows every number next to the row and page it came from. Nothing is valued until you confirm.

Parts of the text are sent to the AI provider, so don't use confidential files with a free plan. Scanned PDFs without text don't work.

## Private companies without a PDF

On the Company PDF tab, choose **No PDF? Type the figures**. Only sales are required, but profit, last year's sales, debt and cash make the value much better. With sales alone, the confidence is always Low.

## The website

- Live progress that survives a page refresh
- Value chart with the asking price marked
- Sliders for growth, profit margin, discount rate and long-term growth
- Similar companies you can untick
- Risk cards with quotes and links to the news story or PDF page

Changing sliders or companies recalculates straight away and uses no AI tokens.

## Setup

You need Python 3.12 or newer, Node.js, and one AI: a free API key from [Groq](https://console.groq.com/keys) or [Google AI Studio](https://aistudio.google.com/apikey), or [Claude Code](https://code.claude.com/docs/en/setup) signed in to your own account. The commands are for Windows PowerShell.

```powershell
git clone https://github.com/Pranav19joshi/DealLens.git
cd DealLens
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e . --group dev
copy .env.example .env
```

Put your key in `.env`, or set `LLM_PROVIDER=claude` there, which needs no key. Then build the website:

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
| `deallens/llm/` | Groq, Gemini and Claude, behind one interface |
| `deallens/data/` | Yahoo Finance prices, news, exchange rates and PDF reading |
| `api/` | FastAPI server |
| `frontend/` | Next.js, React, TypeScript and Tailwind |
| `config/` | Valuation settings and market rates |
| `prompts/` | Instructions given to the AI |
| `evals/` | The accuracy test, its results and the script that learns prices from listed companies |
| `tests/` | Tests, including an Excel sheet the engine is checked against |

## How accurate is it?

Expect a typical miss of about 40%. Use the value as a starting point, not as a price.

Tested on Dec 27, 2026 on 30 companies drawn at random (15 Indian, 15 US), none of them used while building DealLens. The rules were fixed first and scored once. The yardstick is the stock market price, which isn't always right either.

| Method | Companies valued | Middle miss | Within 25% of the market |
|---|---|---|---|
| **DealLens** | 27 of 30 | 38% | 9 |
| Only similar companies | 30 of 30 | 42% | 8 |
| Only future cash (DCF) | 26 of 30 | 37% | 9 |
| Only prices learned from 521 companies | 30 of 30 | 32% | 12 |
| Just the industry's usual multiple | 30 of 30 | 42% | 7 |

- **It isn't a proven win over the industry's usual multiple.** DealLens was closer for 13 of 27 companies.
- **The range held the market price for 13 of 27 companies.** That is what it is built to do: half of the time.
- **The confidence rating helps only a little.** In the last two tests together, High was within 25% for 5 of 9 companies, Medium for 9 of 20 and Low for 5 of 24.
- **Learned prices alone did best here, but not in the test before** (39%, against 31% for DealLens), so they stay a second opinion.
- **Earlier tests, on other companies and with older rules:** middle miss 44%, then 31%. The differences are partly luck, because 30 companies is a small sample.
- **PDF reading:** 21 of 24 figures from 4 real reports matched Yahoo within 1%. One of the others was a row the AI had skipped.

Not tested: private companies, which have no market price to compare with, and how many real risks the AI finds.

Show the full results:

```powershell
.venv\Scripts\python.exe -m evals.run --report
```

## Known limits

- Values for US companies, heavy debt and thin profit are often far off. See above.

- Results depend on which similar companies the AI picks, and those can change between runs.
- The cash flow method comes out far below the market price for some Indian companies.
- News risks come from headlines and summaries, not company filings. PDF risks come from passages picked by keywords, not the whole document.
- The AI can miss a row of a PDF or pick a wrong one, so the confirm screen matters.
- Interest rates in `config/market.yaml` are updated by hand.

## Planned

- Better values for companies with heavy debt or little profit
- A better DCF, which misses by the most

DealLens is a learning project, not investment advice.
