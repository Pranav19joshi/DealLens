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
| Risk | Debt and cash ratios in code; AI reads recent news and a US company's newest report, or the PDF | Yes |
| Valuation | Peer multiples (42%), discounted cash flow (18%) and prices learned from 768 listed companies (40%) | No |
| Verdict | Compares the asking price with the fair value and risk | No |
| Memo | AI writes the text, code fills in the numbers | Yes |

- **Python does all the math and picks the verdict.** The AI never calculates a value.
- **AI answers are checked.** Suggested companies must exist and pass size and growth filters. A risk only counts if its quote is found in the news story, report or PDF. A figure that isn't in the PDF is never used.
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
| `deallens/data/` | Yahoo Finance prices, news, company reports, exchange rates and PDF reading |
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
| **DealLens** | 29 of 30 | 39% | 9 |
| DealLens before learned prices were mixed in | 28 of 30 | 43% | 11 |
| Only similar companies | 30 of 30 | 57% | 11 |
| Only future cash (DCF) | 26 of 30 | 50% | 8 |
| Only learned prices | 28 of 30 | 43% | 8 |
| Just the industry's usual multiple | 28 of 30 | 69% | 8 |

- **It beat the industry's usual multiple** by more than chance would explain, and was closer for 17 of 27 companies. In the test before this one, with older rules, it didn't.
- **Mixing in learned prices helped a little, but that isn't proven.** Fewer values were within 25%, while the very large misses shrank.
- **US companies did much better than Indian ones:** a middle miss of 23% against 66%. Some of the Indian companies cost over 100 times their yearly profit, which no method here can explain. In the test before, India did better than the US.
- **The range held the market price for 13 of 29 companies.** It is built to do that half of the time.
- **Confidence only warns about bad values.** Over the last three tests, High and Medium were both within 25% for 43% of companies, and Low for 25%.
- **Earlier tests, on other companies and with older rules:** middle miss 44%, 31% and 38%. Thirty companies is a small sample, so expect the number to move.

**Finding risks:** an AI wrote 16 serious problems and 8 harmless sentences, which were hidden in 4 real reports. With Claude, DealLens found 13 of the 16 and never called a harmless one a risk. The first version found 2, because it read too little of each report. Groq's free plan still reads only a few passages, so it misses far more.

**PDF reading:** 21 of 24 figures from 4 real reports matched Yahoo within 1%. One of the others was a row the AI had skipped.

Not tested: private companies, which have no market price to compare with.

Show the full results:

```powershell
.venv\Scripts\python.exe -m evals.run --report
```

Repeat the risk test, with your own reports in `pdf/`:

```powershell
.venv\Scripts\python.exe -m evals.risks
```

## Known limits

- Values for heavy debt, thin profit and very expensive stocks are often far off. See above.
- Results depend on which similar companies the AI picks, and those can change between runs.
- Company reports are read only for US-listed companies, and only when Yahoo has them. For Indian companies, upload the annual report as a PDF.
- A long report is read in part: the passages most likely to describe a problem, chosen by code.
- Reading a long report with Claude uses about 50,000 extra tokens.
- The AI can miss a row of a PDF or pick a wrong one, so the confirm screen matters.
- Interest rates in `config/market.yaml` are updated by hand.

DealLens is a learning project, not investment advice.
